# Änderungen

## 0.4.20

- Fehlt einem Rezept in Mealie nur noch das Titelbild, lässt sich der Entwurf auch dann nicht löschen, wenn Mealie das Rezept gerade nicht findet. In 0.4.19 konnte das Titelbild dabei verloren gehen.

## 0.4.19

- Vor dem Löschen eines Entwurfs mit einem früheren, nicht abgeschlossenen Import fragt Rezeptimport in Mealie nach, ob das Rezept doch noch angekommen ist. So geht das Titelbild nicht verloren, wenn Mealie es noch braucht. Ist Mealie nicht erreichbar, bleibt der Entwurf erhalten.

## 0.4.18

- Meldet Mealie nach einem abgebrochenen Import, dass das Rezept fehlt, bleibt der Entwurf noch bis zu fünf Minuten geschlossen und wird weiter geprüft. Kommt das Rezept erst später in Mealie an, erkennt Rezeptimport das beim nächsten Öffnen.
- Solange ein Import nicht bestätigt ist, lässt sich dasselbe Rezept nicht aus einem zweiten Browser-Tab erneut senden.
- Entwürfe mit unbestätigtem Import oder fehlendem Titelbild lassen sich nicht mehr löschen, damit das Bild für den erneuten Import erhalten bleibt.
- Fotoaufträge, die der Worker noch fortsetzen kann, sind auch dann vor dem Löschen geschützt, wenn der Entwurf schon geschrieben wurde.

## 0.4.17

- Bleibt das Ergebnis eines Imports offen, etwa nach einem Neustart von Home Assistant, fragt Rezeptimport direkt in Mealie nach dem Rezept. Der Entwurf bleibt geschlossen, bis Mealie antwortet. Fehlt nur das Titelbild, lässt es sich mit einem erneuten Import nachreichen.
- Jede Zutat behält beim Speichern ihre eigene Mealie-Verknüpfung, auch wenn mehrere Mealie-Zutaten gleich heißen.
- Unterbrochene Fotoaufträge, die der Worker noch fortsetzen kann, werden als unterbrochen angezeigt und lassen sich nicht mehr löschen.

## 0.4.16

- Bleibt die Antwort auf einen Mealie-Import aus, schließt das Panel den Entwurf und prüft weiter, bis das Ergebnis feststeht. Wurde der Import nicht abgeschlossen, öffnet sich der gespeicherte Entwurf wieder.
- Bereits importierte Rezepte lassen sich nicht mehr versehentlich im Entwurf ändern, auch nicht in einem zweiten Browser-Tab.
- Ist die Mealie-Zutatenliste noch nicht geladen, bleiben vorhandene Verknüpfungen beim Speichern erhalten.
- Die Liste der offenen Entwürfe zeigt auch wartende, laufende und fehlgeschlagene Fotoaufträge. Fehlgeschlagene Aufträge der letzten sieben Tage lassen sich dort öffnen und löschen.

## 0.4.15

- Geht die Bestätigung eines erfolgreichen Mealie-Imports verloren, etwa durch eine Zeitüberschreitung, schließt das Panel den Entwurf trotzdem. Danach lässt sich direkt das nächste Rezept auswählen.
- Bereits importierte Rezepte werden beim erneuten Öffnen des Panels nicht mehr als Entwurf angezeigt. Nicht gespeicherte Eingaben dazu werden verworfen.

## 0.4.14

- Nach dem Update muss CodexInHA einmal neu starten. Bestätige dazu unter **Einstellungen → System → Reparaturen** den Eintrag **CodexInHA-Worker wiederherstellen**. Bis dahin lassen sich keine Studio-Titelbilder erstellen.
- Ein erneuter Klick auf **Studio-Titelbild erstellen** startet das Zeitlimit eines unfertigen Auftrags neu. Bisher erschien eine Fehlermeldung, obwohl das Bild noch erstellt wurde.
- Schlägt das Speichern hochgeladener Fotos fehl, bleiben keine unvollständigen Auftragsordner zurück.
- Die nicht mehr verwendete einfache Retusche und der Abruf der Originalfotos wurden entfernt.

## 0.4.13

- Nach einem bestätigten Mealie-Import wird der Entwurf geschlossen. Spätere Eingaben werden nicht mehr nur lokal gespeichert, ohne Mealie zu erreichen.
- Während ein Fotoauftrag auf CodexInHA wartet oder ausgelesen wird, lassen sich andere Entwürfe öffnen und weitere Fotos hochladen.
- Ist die Mealie-Zutatenliste noch nicht geladen, startet der Import nicht und meldet dies. Bisher gingen dabei die Verknüpfungen der Zutaten verloren.

## 0.4.12

- Wird das Panel verlassen, während das vorgeschlagene Titelbild noch lädt, fragt es beim nächsten Öffnen nicht mehr nach ungespeicherten Änderungen.
- Beim Wiederöffnen wartet das Panel auf jeden laufenden Speichervorgang einzeln, jeweils bis zu 65 Sekunden. Folgen mehrere langsame Speichervorgänge aufeinander, entsteht kein falscher Konflikt mehr.

## 0.4.11

- Der Mealie-Import wartet auf das vorgeschlagene Titelbild oder ein separates Gerichtsfoto, auch solange dessen Vorlage noch lädt. Schlägt das Laden fehl, bleibt der Import möglich.
- Beim Verlassen und Wiederöffnen des Panels werden laufende Speichervorgänge auch im eigenen Frame erkannt. Eigene Änderungen melden keinen falschen Konflikt mehr.
- Die Farben folgen dem hellen oder dunklen Modus von Home Assistant statt der Geräteeinstellung.
- Wurde ein geöffneter Entwurf an anderer Stelle gelöscht, endet die Wiederholung nach drei Minuten mit einem Hinweis.
- Nach einem fehlgeschlagenen Foto-Upload wird das automatische Speichern fortgesetzt.

## 0.4.10

- Das eingebettete Panel hat eigene Farben und sichtbare Rahmen für Eingabefelder, Buttons und Rezeptbereiche im hellen und dunklen Modus.
- Der Mealie-Import ist als Hauptaktion hervorgehoben. Auf schmalen Bildschirmen stehen die Eingabefelder untereinander.

## 0.4.9

- Das Rezeptimport-Panel läuft in einem eigenen Home-Assistant-Frame, damit globale Klick- und Tastaturhandler anderer Frontend-Erweiterungen das Formular nicht abfangen.

## 0.4.8

- „Neu in Mealie anlegen“ startet den Import direkt über den Button, auch wenn der Browser das Formular nicht absendet.

## 0.4.7

- Offene Entwürfe können nach Bestätigung samt Fotos aus Home Assistant gelöscht werden.

## 0.4.6

- Eine laufende Bildvorschau blockiert den Mealie-Import nicht. Ein noch unbestätigter Bildausschnitt wird ausdrücklich gemeldet.
- Das Panel zeigt getrennt an, ob der Entwurf gespeichert oder das Rezept in Mealie angelegt wird. Bei ausbleibender Antwort wird der Importknopf wieder freigegeben.

## 0.4.5

- Während eines Foto-Uploads oder Entwurfswechsels ist der alte Entwurf gesperrt. Schlägt der Upload fehl, lässt er sich wieder bearbeiten.
- Der Browser-Tab hält unbestätigte Änderungen vor und bietet beim Wiederöffnen des Entwurfs ihre Wiederherstellung an.
- Während eines HTTP-404 beim Abruf eines Auftrags bleiben Foto-Upload und Entwurfsauswahl verfügbar.

## 0.4.4

- Die Statusabfrage eines Fotoauftrags läuft nach Verbindungsfehlern und vorübergehenden Serverfehlern weiter. Bei durchgängigen HTTP-404-Antworten endet sie nach drei Minuten.
- Beim Wiederöffnen wartet das Panel auf laufende Speichervorgänge und nachgereichte Änderungen, bevor es den Entwurf lädt.

## 0.4.3

- Änderungen während eines laufenden Speichervorgangs werden auch beim Verlassen des Panels nachgespeichert.
- Ein vorübergehender HTTP-404 unterbricht die Wiederholung eines unbestätigten Speichervorgangs nicht.
- Ein beschädigter Auftragsstatus lässt nur den betroffenen Auftrag fehlschlagen. Bei einem Schreibfehler hält der Worker weiterhin an.
- Beim manuellen Speichern springt der Fokus zum ersten ungültigen Feld. Die HACS- und hassfest-Actions sind auf feste Commits gesetzt.

## 0.4.2

- Automatisches Speichern überspringt vollständig leere neue Zutatenzeilen und zeigt ungültige Felder an.
- Nach einem Verbindungsabbruch wiederholt der Importer den Speicherversuch automatisch. Bereits gespeicherte Anfragen werden erkannt, auch wenn ihre Antwort verloren ging.
- Der Worker startet Codex erst, nachdem der Versuch erfolgreich auf dem Datenträger erfasst wurde.

## 0.4.1

- Automatisches Speichern erhält den Eingabefokus und die getippten Zutatennamen. Änderungen während des Speicherns werden anschließend gespeichert.
- Home Assistant bestätigt die Erneuerung des Mealie-Tokens mit einer übersetzten Meldung.
- Der Worker beendet wiederholt unterbrochene Aufträge nach drei Versuchen.
- Mehrere neue Zutaten nutzen denselben Katalogabruf. Der Importer übernimmt den aktualisierten Katalog nach dem Import.

## 0.4.0

- Entwürfe werden automatisch gespeichert. Änderungen aus verschiedenen Browser-Tabs werden anhand der gespeicherten Version geprüft.
- Zutaten ohne Katalogtreffer behalten ihre Menge. Fehlende Zutaten können beim Import auf Wunsch in Mealie angelegt werden.
- Ein abgelehnter Mealie-Token löst die erneute Anmeldung in Home Assistant aus.
- Uploads, Auftragsverarbeitung und Worker-Reparatur verwenden getrennte Sperren. Home-Assistant-Einrichtung, HTTP-Endpunkte und Dateiverarbeitung liegen in eigenen Modulen.
- GitHub Actions prüft mit hassfest, der HACS-Validierung, ShellCheck und echtem Home Assistant. Das alte Skript für den Zutatenexport entfällt.

## 0.3.10

- Ein ausstehendes Titelbild lässt sich auch nach Entwurfsänderungen nachreichen. Ein gelöschtes Mealie-Rezept kann aus einem noch vorhandenen Entwurf erneut importiert werden.
- Speichern während der Bildaufbereitung erhält die bisherige Bildauswahl. Vor einem Entwurfswechsel erscheint eine Rückfrage, wenn Änderungen ungespeichert sind. Auch separat ausgewählte Gerichtsfotos werden vor dem Upload verkleinert.
- Grammangaben behalten ihre Dezimalstellen. Kombinierte Angaben in kJ und kcal werden anhand ihrer Beschriftung gelesen.
- Der Worker startet nach einem unerwarteten Prozessabbruch erneut und überspringt den zweiten KI-Aufruf, wenn alle Hauptnährwerte bereits als Schätzung oder eindeutig lesbare Quellenangabe vorliegen.

## 0.3.9

- Korrigiert Energieangaben mit Tausendertrennzeichen und liest die Einheit aus Wert oder Beschriftung.
- Verhindert irreführende Importbestätigungen bei nachträglichen Änderungen und erhält bestätigte Zutatenzuordnungen.
- Erlaubt neue Zutatenzeilen und das Entfernen vorhandener Zeilen. Der Entwurf lässt sich während der Studioerstellung speichern.
- Fehlgeschlagene Bilder lassen sich erneut anfordern. Wartende Aufträge erhalten eine eigene Frist.
- Bereitet Rezeptfotos vor dem Upload auf und lädt den Mealie-Zutatenkatalog im Hintergrund.

## 0.3.8

- Home Assistant meldet veraltete oder ausgefallene CodexInHA-Worker unter Reparaturen. Nach Bestätigung startet Rezeptimport CodexInHA bei Bedarf und prüft die Antwort des aktuellen Workers.

## 0.3.7

- Die Nährwertschätzung startet auch dann, wenn der erste Codex-Lauf alle Hauptnährwerte leer lässt.
- Studioaufträge zeigen ihren Fortschritt. Rezeptimport erkennt einen veralteten Worker und beim erneuten Einrichten lädt CodexInHA die aktuelle Version. Fehlgeschlagene Studioaufträge lassen sich erneut starten.

## 0.3.6

- CodexInHA schätzt fehlende Nährwerte in einem separaten Schritt nach, wenn Zutatenmengen und Portionen vorliegen. Nährwerte aus der Vorlage haben Vorrang. Die Vorschau weist auf fehlende Werte hin.

## 0.3.5

- Mealie erhält jede Zutatenüberschrift einmal am Anfang ihres Abschnitts. Zutaten ohne eindeutige Gruppe stehen zuerst.
- Die optionale KI-Studiofassung verwendet das Gerichtsfoto als Referenz und kann Beleuchtung, Anrichtung, Perspektive und Hintergrund neu gestalten.

## 0.3.4

- Rezeptimport aktualisiert den Zutatenkatalog im laufenden Betrieb einmal täglich.

## 0.3.3

- Rezeptimport lädt den Zutatenkatalog direkt aus Mealie und aktualisiert ihn automatisch.

## 0.3.2

- Der Einrichtungsdialog kann den Rezept-Worker in CodexInHA automatisch konfigurieren, starten und auf Bereitschaft prüfen.

## 0.3.1

- Rezeptimport liefert den CodexInHA-Worker und sein Schema mit und stellt beide Dateien beim Einrichten und nach Updates automatisch bereit.

## 0.3.0 – Vorbereitung der ersten Veröffentlichung

- Einrichtung über die Home-Assistant-Oberfläche mit Mealie-Verbindungstest, Tokenwechsel und Migration der bisherigen Zugangsdaten.
- Prüfung von CodexInHA und des Rezept-Workers bei der Einrichtung, ohne KI-Aufruf.
- Fotoimport mit bearbeitbarer Vorschau, Titelbild und optionaler Codex-Retusche.
- Verknüpfte Zutaten, Einheiten und Utensilien, Auswahl bei mehrdeutigen Treffern, strukturierte Zeiten und Nährwerte sowie Herkunfts- und Benutzer-Tags.
- Automatische Tests, Installationsanleitung und eigenes Integrationslogo.
- Lokale Auftragsdateien werden nach erfolgreichem Import nach 24 Stunden bereinigt, sonst nach sieben Tagen ohne Dateiänderung.
