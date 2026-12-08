# adblocker-1.github.io

Quelle der Dokumentations-Website **https://adblocker-1.github.io/**.

Die Seite sammelt die Dokumentation aller meiner Repositories an einem Ort. Die Inhalte
werden nicht hier gepflegt, sondern bei jedem Build automatisch aus den READMEs (und
allen weiteren Markdown-Dateien) der einzelnen Projekte übernommen.

## So funktioniert es

| Datei | Aufgabe |
| --- | --- |
| `repos.yml` | Welche Repositories erscheinen, in welcher Gruppe und Reihenfolge |
| `scripts/sync_docs.py` | Klont die Repositories, baut daraus die Seiten und die Navigation |
| `mkdocs.yml` | Aussehen und Einstellungen der Website (Material for MkDocs) |
| `docs/index.md` | Text der Startseite (die Projekt-Kacheln werden eingefügt) |
| `.github/workflows/docs.yml` | Baut und veröffentlicht die Seite |

Die Seite wird neu gebaut bei jedem Push auf `main`, einmal täglich und auf Knopfdruck
unter **Actions → Doku veröffentlichen → Run workflow**. Änderungen an einem
Projekt-README sind damit spätestens am nächsten Tag online.

## Einmalige Einrichtung

1. Auf GitHub ein öffentliches Repository mit dem Namen `adblocker-1.github.io` anlegen.
2. Den Inhalt dieses Ordners hineinlegen und auf `main` pushen.
3. Warten, bis der Workflow unter **Actions** einmal durchgelaufen ist. Er legt den Branch `gh-pages` an.
4. Unter **Settings → Pages** als Quelle „Deploy from a branch“ und den Branch `gh-pages` (Ordner `/ (root)`) wählen.

## Ein Repository hinzufügen

Neue öffentliche Repositories werden automatisch gefunden und erscheinen unter
„Weitere Projekte“. Um eines einzusortieren, in `repos.yml` bei der passenden Gruppe
ergänzen:

```yaml
      - name: Mein-neues-Repo
        description: Ein Satz, was es tut.
```

Soll ein Repository nicht erscheinen, kommt sein Name in die Liste `exclude`.

## Lokal ansehen

```bash
pip install -r requirements.txt
python scripts/sync_docs.py   # Inhalte holen (dauert ein paar Sekunden)
mkdocs serve                  # http://127.0.0.1:8000
```

Die erzeugten Ordner `docs/projekte/`, `includes/` und `.cache/` stehen in der
`.gitignore` und werden nicht eingecheckt.

## Hinweise

- GitHub pausiert zeitgesteuerte Workflows, wenn ein Repository 60 Tage lang keine
  Aktivität hatte. Ein Klick auf „Enable workflow“ unter **Actions** schaltet ihn wieder ein.
- Private Repositories werden nicht übernommen.
