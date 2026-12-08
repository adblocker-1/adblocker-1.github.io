#!/usr/bin/env python3
"""Holt die Dokumentation aller Repositories und baut daraus die Seiten.

Aufruf:   python scripts/sync_docs.py

Das Skript
  1. liest repos.yml (Gruppen, Reihenfolge, Kurzbeschreibungen),
  2. sucht per GitHub-API nach weiteren öffentlichen Repositories des Accounts,
  3. klont jedes Repository (flach) nach .cache/repos/,
  4. kopiert alle Markdown-Dateien samt Bildern nach docs/projekte/<Repo>/,
  5. schreibt die Navigation (docs/projekte/nav.json) und die Kacheln
     für die Startseite (includes/projekte.md).

Es dient zugleich als MkDocs-Hook (siehe mkdocs.yml): Beim Build wird die
Navigation eingesetzt, und Überschriften bekommen dieselben Anker wie auf GitHub.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urljoin

import yaml

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "repos.yml"
CACHE = ROOT / ".cache" / "repos"
OUT = ROOT / "docs" / "projekte"
NAV_FILE = OUT / "nav.json"
CARDS_FILE = ROOT / "includes" / "projekte.md"

ASSET_EXT = {".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".avif", ".mp4", ".webm"}
SKIP_DIRS = {".git", ".github", "node_modules", "vendor", "target", "dist", "build"}
KNOWN_TITLES = {
    "changelog": "Changelog",
    "security": "Sicherheit",
    "contributing": "Mitwirken",
    "code_of_conduct": "Verhaltenskodex",
    "license": "Lizenz",
    "readme": "Übersicht",
}
ALERTS = {"NOTE": "note", "TIP": "tip", "IMPORTANT": "info", "WARNING": "warning", "CAUTION": "danger"}


# --------------------------------------------------------------------------- #
# Repositories ermitteln
# --------------------------------------------------------------------------- #
def load_config() -> dict:
    return yaml.safe_load(CONFIG.read_text(encoding="utf-8"))


def discover(owner: str) -> list[dict]:
    """Öffentliche Repositories des Accounts über die GitHub-API (ohne Forks/Archive)."""
    found, page = [], 1
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "sync-docs"}
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    try:
        while True:
            url = f"https://api.github.com/users/{owner}/repos?per_page=100&type=owner&page={page}"
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=20) as r:
                data = json.load(r)
            found += [
                {"name": d["name"], "description": d.get("description") or ""}
                for d in data
                if not d.get("fork") and not d.get("archived") and not d.get("private")
            ]
            if len(data) < 100:
                break
            page += 1
    except Exception as exc:  # API nicht erreichbar: nur repos.yml verwenden
        print(f"  Hinweis: automatische Suche übersprungen ({exc})")
        return []
    return found


def clone(owner: str, name: str) -> Path | None:
    dest = CACHE / name
    if dest.exists():
        shutil.rmtree(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    url = f"https://github.com/{owner}/{name}.git"
    res = subprocess.run(["git", "clone", "--quiet", "--depth", "1", url, str(dest)],
                         capture_output=True, text=True)
    if res.returncode != 0:
        print(f"  FEHLER beim Klonen von {name}: {res.stderr.strip()}")
        return None
    return dest


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True).stdout.strip()


# --------------------------------------------------------------------------- #
# Markdown aufbereiten
# --------------------------------------------------------------------------- #
def convert_alerts(text: str) -> str:
    """GitHub-Hinweise (> [!NOTE]) in Admonitions (!!! note) umwandeln."""
    out, lines, i = [], text.split("\n"), 0
    while i < len(lines):
        m = re.match(r"^> ?\[!(\w+)\]\s*$", lines[i])
        if m and m.group(1).upper() in ALERTS:
            out.append(f"!!! {ALERTS[m.group(1).upper()]}")
            out.append("")
            i += 1
            while i < len(lines) and lines[i].startswith(">"):
                out.append("    " + lines[i][1:].lstrip(" ") if lines[i][1:].strip() else "")
                i += 1
            out.append("")
            continue
        out.append(lines[i])
        i += 1
    return "\n".join(out)


def normalize(text: str) -> str:
    """GitHub-Markdown so umformen, dass MkDocs Listen und Codeblöcke gleich darstellt."""
    try:
        import mdformat
        return mdformat.text(text, extensions={"mkdocs", "gfm"}, options={"wrap": "keep", "number": True})
    except Exception as exc:
        print(f"    Hinweis: Normalisierung übersprungen ({exc})")
        return text


def single_h1(text: str) -> str:
    """Hat ein README mehrere Hauptüberschriften, rücken alle nach der ersten eine Ebene tiefer.

    MkDocs erwartet genau einen Seitentitel; sonst fehlt der Rest im Inhaltsverzeichnis.
    """
    lines, fence, h1 = text.split("\n"), False, []
    for i, line in enumerate(lines):
        if re.match(r"^\s*(```|~~~)", line):
            fence = not fence
        elif not fence and line.startswith("# "):
            h1.append(i)
    if len(h1) < 2:
        return text
    fence = False
    for i in range(h1[0] + 1, len(lines)):
        if re.match(r"^\s*(```|~~~)", lines[i]):
            fence = not fence
        elif not fence and re.match(r"^#{1,5} ", lines[i]):
            lines[i] = "#" + lines[i]
    return "\n".join(lines)


class Page:
    """Eine Markdown-Datei eines Repositories auf dem Weg in die Doku."""

    def __init__(self, repo: Path, src: PurePosixPath, owner: str, name: str, branch: str):
        self.repo, self.src, self.owner, self.name, self.branch = repo, src, owner, name, branch
        self.dest = target_path(src)
        self.assets: set[PurePosixPath] = set()

    # -- Links ------------------------------------------------------------- #
    def fix_url(self, url: str) -> str:
        if url.startswith("#"):  # Sprungmarke: Umlaute lesbar lassen
            return "#" + unquote(url[1:])
        if not url or url.startswith(("//", "{", "<")) or re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", url):
            return url
        path, sep, tail = re.match(r"^([^?#]*)([?#]?)(.*)$", url).groups()
        if not path:
            return url
        base_dir = PurePosixPath("") if path.startswith("/") else self.src.parent
        norm = os.path.normpath(str(base_dir / path.lstrip("/"))).replace("\\", "/")
        gh_base = f"https://github.com/{self.owner}/{self.name}/blob/{self.branch}/"
        if norm.startswith(".."):  # z. B. ../../issues/new -> Repository-Seite auf GitHub
            return urljoin(gh_base + ("" if str(self.src.parent) == "." else f"{self.src.parent}/"), url)
        target = self.repo / norm
        rel = PurePosixPath(norm)
        if target.is_file() and rel.suffix.lower() in ASSET_EXT:
            self.assets.add(rel)
            return relative(self.dest, rel) + sep + tail
        if target.is_file() and rel.suffix.lower() == ".md" and not (set(rel.parts[:-1]) & SKIP_DIRS):
            return relative(self.dest, target_path(rel)) + sep + tail
        kind = "tree" if target.is_dir() else "blob"
        return f"https://github.com/{self.owner}/{self.name}/{kind}/{self.branch}/{norm}{sep}{tail}"

    def rewrite_links(self, text: str) -> str:
        def md_link(m):   # [Text](ziel)  und  ![Alt](bild)
            return m.group(1) + self.fix_url(m.group(2))

        def ref_link(m):  # [name]: ziel
            return m.group(1) + self.fix_url(m.group(2))

        def html_attr(m):  # src="..." href="..." srcset="..."
            return f'{m.group(1)}="{self.fix_url(m.group(2))}"'

        out, fence = [], None
        for line in text.split("\n"):
            f = re.match(r"^\s*(```+|~~~+)", line)
            if f:
                if fence is None:
                    fence = f.group(1)[:3]
                elif f.group(1).startswith(fence):
                    fence = None
                out.append(line)
                continue
            if fence is None:
                line = re.sub(r"(\]\()([^)\s]+)", md_link, line)
                line = re.sub(r"^(\s*\[[^\]]+\]:\s*)(\S+)", ref_link, line)
                line = re.sub(r'\b(src|href|srcset)="([^"\s]+)"', html_attr, line)
            out.append(line)
        return "\n".join(out)

    # -- Ausgabe ----------------------------------------------------------- #
    def build(self, out_dir: Path, nav_title: str, commit_date: str) -> str:
        raw = (self.repo / self.src).read_text(encoding="utf-8", errors="replace")
        raw = re.sub(r"\A---\n.*?\n---\n", "", raw, flags=re.S)  # vorhandenes Front Matter entfernen
        body = self.rewrite_links(single_h1(normalize(convert_alerts(raw))))

        repo_url = f"https://github.com/{self.owner}/{self.name}"
        src_url = f"{repo_url}/blob/{self.branch}/{self.src}"
        if self.dest.name == "index.md" and len(self.dest.parts) == 1:
            button = (f"[:fontawesome-brands-github: Repository]({repo_url}){{ .md-button .md-button--primary }} "
                      f"[:material-download: Releases]({repo_url}/releases){{ .md-button }} "
                      f"[:material-bug-outline: Issues]({repo_url}/issues){{ .md-button }}")
            body = insert_after_title(body, button)
        footer = (f"\n\n---\n\n<small>Automatisch übernommen aus [`{self.name}/{self.src}`]({src_url}) "
                  f"· Stand: {commit_date}</small>\n")
        front = "---\n" + yaml.safe_dump({"title": nav_title}, allow_unicode=True) + "---\n\n"

        dest = out_dir / self.dest
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(front + body.rstrip() + footer, encoding="utf-8")
        for asset in self.assets:
            target = out_dir / asset
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(self.repo / asset, target)
        return str(self.dest)


def target_path(src: PurePosixPath) -> PurePosixPath:
    """README.md wird zur Startseite ihres Ordners (index.md)."""
    return src.with_name("index.md") if src.stem.lower() == "readme" else src


def relative(from_file: PurePosixPath, to_file: PurePosixPath) -> str:
    return os.path.relpath(str(to_file), str(from_file.parent)).replace("\\", "/")


def insert_after_title(body: str, block: str) -> str:
    lines = body.split("\n")
    for i, line in enumerate(lines[:40]):
        if line.startswith("# ") or "</h1>" in line:
            return "\n".join(lines[: i + 1] + ["", block, ""] + lines[i + 1:])
    return block + "\n\n" + body


def page_title(repo: Path, src: PurePosixPath) -> str:
    stem = src.stem.lower()
    if stem in KNOWN_TITLES and stem != "readme":
        return KNOWN_TITLES[stem]
    for line in (repo / src).read_text(encoding="utf-8", errors="replace").split("\n")[:30]:
        if line.startswith("# "):
            return re.sub(r"[*_`]", "", line[2:]).strip()
    return src.parent.name if stem == "readme" else src.stem


def version_key(stem: str):
    m = re.fullmatch(r"v?(\d+(?:\.\d+)*)", stem)
    return tuple(int(x) for x in m.group(1).split(".")) if m else None


def sort_files(files: list[PurePosixPath]) -> list[PurePosixPath]:
    """Versionsdateien (v1.2.0.md) neueste zuerst, alles andere alphabetisch."""
    if files and all(version_key(f.stem) for f in files):
        return sorted(files, key=lambda f: version_key(f.stem), reverse=True)
    return sorted(files, key=lambda f: (f.stem.lower() != "readme", f.stem.lower()))


# --------------------------------------------------------------------------- #
# Ein Repository verarbeiten
# --------------------------------------------------------------------------- #
def process(owner: str, name: str) -> list | None:
    repo = clone(owner, name)
    if repo is None:
        return None
    branch = git(repo, "rev-parse", "--abbrev-ref", "HEAD") or "main"
    date = git(repo, "log", "-1", "--format=%cd", "--date=format:%d.%m.%Y")

    md_files = [
        PurePosixPath(p.relative_to(repo).as_posix())
        for p in repo.rglob("*.md")
        if not (set(p.relative_to(repo).parts[:-1]) & SKIP_DIRS)
    ]
    root_readme = next((f for f in md_files if len(f.parts) == 1 and f.stem.lower() == "readme"), None)
    out_dir = OUT / name
    prefix = f"projekte/{name}/"

    if root_readme is None:  # Repository ohne README: kleine Platzhalterseite
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "index.md").write_text(
            f"---\ntitle: {name}\n---\n\n# {name}\n\nDieses Repository hat noch kein README.\n\n"
            f"[Zum Repository](https://github.com/{owner}/{name}){{ .md-button }}\n", encoding="utf-8")
    else:
        Page(repo, root_readme, owner, name, branch).build(out_dir, name, date)

    # Weitere Markdown-Dateien: erst die im Hauptordner, dann je Unterordner ein Abschnitt
    children: list = []
    by_dir: dict[str, list[PurePosixPath]] = {}
    for f in md_files:
        if f != root_readme:
            by_dir.setdefault(str(f.parent), []).append(f)
    for folder in sorted(by_dir, key=lambda d: (d != ".", d.lower())):
        entries = []
        for f in sort_files(by_dir[folder]):
            title = page_title(repo, f)
            entries.append({title: prefix + Page(repo, f, owner, name, branch).build(out_dir, title, date)})
        if folder == ".":
            children += entries
        elif len(entries) == 1:
            children += entries
        else:
            label = PurePosixPath(folder).name.replace("-", " ").replace("_", " ").title()
            children.append({label: entries})

    print(f"  {name}: {1 + sum(len(v) for v in by_dir.values())} Seite(n)")
    # Immer als Abschnitt: sonst hält Material die Seite für die Startseite der ganzen Gruppe
    return [prefix + "index.md", *children]


def sync() -> None:
    cfg = load_config()
    owner = cfg["owner"]
    exclude = {e.lower() for e in cfg.get("exclude", [])}
    groups = [dict(g, repos=[dict(r) for r in g.get("repos", [])]) for g in cfg["groups"]]

    listed = {r["name"].lower() for g in groups for r in g["repos"]}
    extra = [r for r in discover(owner) if r["name"].lower() not in listed | exclude]
    if extra:
        print(f"  Neu entdeckt: {', '.join(r['name'] for r in extra)}")
        groups.append({"title": cfg.get("other_title", "Weitere Projekte"), "icon": "material-folder-outline",
                       "repos": extra})

    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True)

    nav, cards = [], []
    for group in groups:
        items = []
        section = [f"## {group['title']}", ""]
        if group.get("description"):
            section += [group["description"], ""]
        section += ['<div class="grid cards" markdown>', ""]
        for r in group["repos"]:
            entry = process(owner, r["name"])
            if entry is None:
                continue
            items.append({r["name"]: entry})
            icon = r.get("icon") or group.get("icon") or "material-file-document-outline"
            section += [f"-   :{icon}:{{ .lg .middle }} **{r['name']}**", "", "    ---", "",
                        f"    {r.get('description') or 'Ohne Beschreibung.'}", "",
                        f"    [:octicons-arrow-right-24: Dokumentation](projekte/{r['name']}/index.md) · "
                        f"[GitHub](https://github.com/{owner}/{r['name']})", ""]
        section += ["</div>", ""]
        if items:
            nav.append({group["title"]: items})
            cards += section

    NAV_FILE.write_text(json.dumps(nav, ensure_ascii=False, indent=2), encoding="utf-8")
    CARDS_FILE.parent.mkdir(parents=True, exist_ok=True)
    CARDS_FILE.write_text("\n".join(cards), encoding="utf-8")
    print(f"Fertig: {sum(len(list(g.values())[0]) for g in nav)} Repositories in {len(nav)} Gruppen.")


# --------------------------------------------------------------------------- #
# MkDocs-Hook
# --------------------------------------------------------------------------- #
_seen_slugs: dict[str, int] = {}


def github_slug(value: str, separator: str = "-") -> str:
    """Anker wie auf GitHub bilden, damit Sprungmarken aus den READMEs funktionieren.

    Doppelte Überschriften zählt GitHub mit -1, -2 ... hoch; das wird hier nachgebildet.
    """
    slug = re.sub(r"[^\w\- ]", "", value.strip().lower()).replace(" ", separator)
    count = _seen_slugs.get(slug, 0)
    _seen_slugs[slug] = count + 1
    return f"{slug}{separator}{count}" if count else slug


def on_page_markdown(markdown, **kwargs):
    _seen_slugs.clear()  # Zähler gilt pro Seite
    return markdown


def on_config(config):
    if not NAV_FILE.exists():
        print("Projektseiten fehlen noch – starte scripts/sync_docs.py ...")
        sync()
    nav = json.loads(NAV_FILE.read_text(encoding="utf-8"))
    config["nav"] = [{"Start": "index.md"}, *nav]
    config["mdx_configs"].setdefault("toc", {})["slugify"] = github_slug
    return config


if __name__ == "__main__":
    sys.exit(sync())
