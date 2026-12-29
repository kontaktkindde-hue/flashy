# Änderungen

## 2.5.1 – 29.12.2026

**Behoben**
- Linux: Nach der Installation mit der .run-Datei ließ sich Flashy auf manchen Systemen nicht starten („Keine Berechtigung“), zum Beispiel unter Fedora. Eine erneute Installation mit 2.5.1 repariert auch die Ordnerrechte.
- Linux: Das Setup meldete „Fertig“, obwohl Pakete fehlten. Jetzt nennt es die fehlenden Pakete.
- Linux: Ein abgebrochenes Update lässt die alte Version stehen.

**Sicherheit**
- Linux: Das Setup führte mit Root-Rechten Dateien aus einem Ordner aus, den der angemeldete Benutzer ändern konnte. Jetzt prüft und entpackt Root das Archiv selbst in einem eigenen Ordner.
- `install.sh` überschreibt kein Flashy mehr, das als Paket installiert ist, und lehnt ungeeignete Werte für `PREFIX` ab.

Danke für die gründliche Prüfung der Installation und den Fehlerbericht aus der Community.

## 2.5.0 – 29.12.2026

**Neu**
- Windows To Go: Flashy entpackt Windows 8 bis 11 direkt auf ein USB-Laufwerk. Es startet dort ohne Installation, mit eigenen Programmen und Dateien.
- Die Edition (Home, Pro …) ist wählbar, im Fenster und im Terminal mit `--to-go`.
- Die internen Festplatten des PCs bleiben unter Windows To Go ausgeschaltet. Das lässt sich abwählen.
- `flashy info` zeigt die Editionen eines Windows-Abbilds.

**Behoben**
- Windows: Auf kleinen Bildschirmen lag der Start-Knopf hinter der Taskleiste.
- Windows: Das Schreiben mit GPT konnte abbrechen, weil Windows die neue Partition zu spät meldete.

## 2.4.0 – 28.12.2026

**Neu**
- Knopf „Kaffee spendieren“ unten im Fenster und in den Einstellungen.
- Setup für Windows und Linux: zeigt Anbieter und Nutzungsbedingungen, dann wird Flashy entpackt.
- Flashy für Windows auch als einzelne .exe ohne Installation.
- Die Nutzungsbedingungen erscheinen einmal beim ersten Start.
- Eigene Flashy-Lizenz: kostenlos nutzen und weitergeben, nicht verkaufen, nicht als eigenes Werk ausgeben.

**Behoben**
- Das Fenster ließ sich mitten im Schreiben schließen.
- Nach dem Einstecken eines anderen Sticks stand noch „Fertig“ da.
- Windows 10: Fehlt die WebView2 Runtime, holt Flashy sie nach Rückfrage von Microsoft.
- Ein leeres Diskettenlaufwerk wurde als Stick angeboten.
- Windows 10: Mit Anpassungen brach die Installation mit einer Meldung zu „ProductKey“ ab.
- Windows: Das Schreiben brach mit „Das Gerät ist nicht bereit“ ab.
- Windows: Das Fenster war beim Start zu klein, Umlaute im Protokoll waren falsch.

## 2.3.0 – 22.12.2026

**Neu**
- Neues Fenster: Der USB-Stick ist die Anzeige. Seine Speicherzellen zeigen, was drauf ist, was drauf kommt und wie weit Schreiben und Prüfen sind.
- Klein und dicht, Einstellungen als Schalter. Was für ein Abbild nicht gilt, wird ausgeblendet.
- Neues Icon, für jede Größe einzeln gezeichnet, auch als SVG.
- Prüfung gegen die Secure-Boot-Sperrliste dieses PCs (DBX und SBAT). Gesperrte Startprogramme werden vor dem Schreiben gemeldet.
- „Stick reparieren“: setzt Sticks zurück, die nicht mehr angezeigt werden, keinen Namen haben oder sich nicht formatieren lassen. Auch im Terminal: `flashy repair`.
- Sicherung als VHD, DVDs und CDs als ISO.
- Formatieren mit FAT16 (bis 4 GB) und UDF (mit `udftools`).
- Rettungsmodus beim Reparieren: Verbindung zurücksetzen, langsam schreiben, defekten hinteren Teil weglassen und nur den gesunden Teil benutzen.

**Behoben**
- Steigt ein Stick beim Schreiben aus, erklärt Flashy jetzt, an welcher Stelle und was zu tun ist, statt nur „Errno 5“ zu zeigen.
- Sticks, die Schreiben nur vortäuschen, werden gleich zu Beginn erkannt und klar gemeldet.

## 2.2.0 – 22.12.2026

**Neu**
- Neu aufgebaute Oberfläche: Abbild, Laufwerk, Optionen, Start. Seltene Einstellungen sind eingeklappt.
- Während des Schreibens steht die laufende Ausgabe im Fenster.
- Bedienung im Terminal: `flashy list`, `flashy info`, `flashy write`.
- `.zst`-Abbilder werden direkt geschrieben.
- Installation auf Fedora, Arch, openSUSE, Alpine und Void über `install.sh`.

**Behoben**
- Im ISO-Modus wurde trotz eingeschalteter Prüfung nichts geprüft. Jetzt wird jede kopierte Datei zurückgelesen und verglichen.
- Die Prüfung liest vom Stick und nicht aus dem Arbeitsspeicher.
- Fest eingebauter eMMC-Speicher wurde als Speicherkarte angeboten.
- Laufendes System auf Btrfs mit mehreren Subvolumes wird sicher erkannt.
- Ist der Stick noch in Benutzung, bricht Flashy mit einer Meldung ab, statt trotzdem zu schreiben.
- „Sprache und Region übernehmen“ setzte unter Linux immer Englisch.
- exFAT-Formatierung schlug bei Namen mit mehr als 11 Zeichen fehl.
- Abgebrochene Sicherungen lassen keine halbe Datei zurück; freier Platz wird vorher geprüft.

**Schneller**
- Lesen und Entpacken läuft parallel zum Schreiben.
- Viele kleine Dateien werden gesammelt gesichert statt einzeln.
