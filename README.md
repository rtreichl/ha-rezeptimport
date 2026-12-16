<img src="custom_components/rezeptimport/brand/icon.png" width="96" alt="Rezeptimport-Logo">

# Rezeptimport für Home Assistant und Mealie

Fotografiere ein Rezept, prüfe den bearbeitbaren Entwurf in Home Assistant und speichere ihn in Mealie. CodexInHA liest Rezeptseiten aus. Der Importer verknüpft Zutaten, Einheiten und Utensilien mit deinem Mealie-Katalog und speichert Zeiten, Nährwerte und das gewählte Titelbild in den vorgesehenen Rezeptfeldern.

<!-- ha-marketplace:exclude-start -->
[![Rezeptimport im Home Assistant Marketplace öffnen](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=rtreichl&repository=ha-rezeptimport&category=integration)
<!-- ha-marketplace:exclude-end -->

## Voraussetzungen

- Home Assistant OS ab 2026.12 mit der App [CodexInHA](https://github.com/LayerTM/CodexInHA#installation).
- Eine funktionierende Codex-Anmeldung in der App. Die integrierte Codex-Bildbearbeitung ist für die optionale Retusche erforderlich.
- Eine erreichbare Mealie-Instanz mit einem API-Token für Rezeptimporte. Der zugehörige Benutzer braucht Schreibrechte für Rezepte und, für neu anzulegende Tags oder Utensilien, Zugriff auf deren Verwaltung. Der Lesetest bei der Einrichtung prüft die Anmeldung.

## Installation

1. Öffne **Einstellungen → Marketplace → Aus Link hinzufügen** und verwende `https://github.com/rtreichl/ha-rezeptimport`. Wähle **Integration** und installiere **Rezeptimport**. Alternativ kopiere `custom_components/rezeptimport/` nach `/config/custom_components/`.
2. Starte Home Assistant neu. Öffne **Einstellungen → Geräte & Dienste → Integration hinzufügen → Rezeptimport** und gib deine Mealie-Basis-URL ohne `/api` und den API-Token ein. Das Formular zeigt den Status von CodexInHA und des Workers. Beim Speichern legt Rezeptimport das Worker-Skript und sein Schema automatisch in `/share/rezeptimport-worker/` ab.
3. Aktiviere im gleichen Formular **CodexInHA-Worker einrichten**. Beim Speichern ergänzt Rezeptimport den Startbefehl in CodexInHA, startet die App bei Bedarf und wartet auf den Worker. Melde dich anschließend in CodexInHA an, falls die App noch keine aktive Codex-Anmeldung hat.
4. Öffne **Rezeptimport** in der Seitenleiste. Das Panel ist für Home-Assistant-Administratoren verfügbar.

Zur manuellen Einrichtung lässt du die Option im Formular aus und ergänzt diesen Befehl in den bestehenden `init_commands` von CodexInHA. Starte die App danach neu.

   ```sh
   nohup bash /share/rezeptimport-worker/codexinha-worker.sh >>/data/rezeptimport-worker.log 2>&1 </dev/null &
   ```

Beim Update aktualisiert Rezeptimport seine Worker-Dateien beim nächsten Start von Home Assistant. Wenn CodexInHA noch eine ältere Worker-Version verwendet oder der Worker ausfällt, erscheint unter **Einstellungen → System → Reparaturen** der Eintrag **CodexInHA-Worker wiederherstellen**. Nach deiner Bestätigung startet Rezeptimport CodexInHA bei Bedarf neu und prüft, ob der aktuelle Worker antwortet.

Über **Neu konfigurieren** kannst du Mealie-URL und Token später ändern. Ein vorhandener Eintrag übernimmt beim Upgrade die Werte aus `/config/rezeptimport-mealie.local.json`, sofern die Datei gültig ist. Prüfe danach die Verbindung über den Importer, bevor du die alte Datei manuell entfernst. Sichere Home-Assistant-Konfiguration und Backups privat, da sie die Zugangsdaten enthalten können.

## Zutatenkatalog

Rezeptimport lädt den Zutatenkatalog beim Einrichten und bei jedem Neustart automatisch mit dem hinterlegten Mealie-Token. Die Integration aktualisiert ihn danach einmal täglich, einschließlich neuer, geänderter und gelöschter Zutaten. Schlägt ein Abruf fehl, verwendet sie den letzten erfolgreichen Abruf seit dem Start weiter und versucht es nach spätestens fünf Minuten erneut.

Einheiten und Utensilien werden direkt aus Mealie geladen. Bei mehreren Treffern kannst du den Eintrag anhand seiner Mealie-ID auswählen. Fehlende Utensilien können in der Vorschau zur Anlage ausgewählt werden.

## Ein Rezept importieren

Entwürfe werden beim Bearbeiten automatisch in Home Assistant gespeichert. Wenn Mealie einen API-Token abweist, erscheint in Home Assistant die Aufforderung, den Token für die bestehende Verbindung zu erneuern.

1. Wähle bis zu sechs Fotos, sortiere die Seiten und tippe auf **Auslesen**.
2. Prüfe Zutaten, Einheiten, Schritte, Zeiten und Nährwerte pro Portion. Die Vorschau unterscheidet Quellenangaben, Schätzwerte und manuell eingegebene Werte.
3. Wähle das Titelbild. Der Importer kann das Gerichtsfoto aus der Vorlage entzerren oder ein separates Foto verwenden. **Studio-Titelbild erstellen** verwendet den Ausschnitt als Referenz für eine neue KI-Studiofassung. Bildausschnitt, Anrichtung und Hintergrund dürfen sich ändern. Vergleiche beide Fassungen, bevor du das Titelbild auswählst.
4. Tippe auf **Neu in Mealie anlegen**. Allgemeine Zutaten stehen zuerst. Jede benannte Zutatengruppe erhält genau eine Abschnittsüberschrift. Der Importer ergänzt Herkunfts- und Benutzer-Tag. Bei einem vorübergehenden Fehler beim Bild-Upload kann derselbe Auftrag ohne zweites Rezept erneut abgeschickt werden.

CodexInHA übermittelt Rezeptseiten und bei optionaler Retusche den Bildausschnitt an OpenAI. Die Originalfotos, Entwürfe und Bildfassungen liegen lokal in `/share/rezeptimport`. Der Mealie-Token bleibt bei der Home-Assistant-Integration.

Bestätigte Importe werden nach 24 Stunden lokal bereinigt, offene oder fehlgeschlagene Aufträge nach sieben Tagen ohne Dateiänderung. Die Integration prüft die Fristen alle 15 Minuten. Laufende Worker-Aufträge bleiben erhalten. Die Fristen betreffen den lokalen Auftragsordner; das gespeicherte Mealie-Rezept behält sein Titelbild.

## Tests und Kompatibilität

GitHub Actions prüft bei Pushes und Pull Requests den Einrichtungsdialog, den Worker-Status, die Rezeptzuordnung, den Bild-Upload und Wiederholungsversuche mit künstlichen Daten. Der Workflow benötigt keine Zugangsdaten.

```sh
python -m pip install -r tests/requirements.txt
python tests/check_setup.py
python tests/check_recipe_routes.py
python tests/check_recipe_import.py
node --test tests/panel.test.cjs
bash -n custom_components/rezeptimport/worker/codexinha-worker.sh
```

Vor einem Release prüfen wir zusätzlich mit einer separaten Home-Assistant- und Mealie-Instanz die Neueinrichtung, den Tokenwechsel und den vollständigen Ablauf vom Foto bis zum Rezeptbild. Dieser Test prüft auch den tatsächlichen Bildexport von CodexInHA. Richtwerte für die erste Veröffentlichung sind Home Assistant 2026.12, CodexInHA 0.5.0 und Mealie 3.31.0.

[Änderungen](CHANGELOG.md) · [MIT-Lizenz](LICENSE)
