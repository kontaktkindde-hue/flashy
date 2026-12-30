# Flashy: bootfähige USB-Sticks für Windows und Linux

[![Tests](../../actions/workflows/tests.yml/badge.svg?branch=main)](../../actions/workflows/tests.yml)
[![Neueste Version](https://img.shields.io/badge/Version-v2.5.2-ffd60a)](../../releases/latest)
[![Lizenz: Flashy-Lizenz](https://img.shields.io/badge/Lizenz-Kostenlos%20nutzbar-007ec6)](LICENSE)
![Für Windows und Linux](https://img.shields.io/badge/System-Windows%20%7C%20Linux-555)
[![Unterstützen](https://img.shields.io/badge/Unterst%C3%BCtzen-Buy%20Me%20a%20Coffee-ffd60a?logo=buymeacoffee&logoColor=white)](https://buymeacoffee.com/kindde.studio)

[English](README.md) · Deutsch

<img src="docs/logo.svg" width="128" alt="Flashy-Logo">

Flashy schreibt Windows- und Linux-Abbilder auf USB-Sticks und prüft sie vorher und nachher. Kostenlos, mit öffentlichem Quellcode.

| Flashy | Setup |
|:---:|:---:|
| <img src="docs/flashy.png" width="400" alt="Flashy mit einem Linux-Mint-Abbild"> | <img src="docs/setup.png" width="400" alt="Setup mit Nutzungsbedingungen"> |

## Funktionen

- Bootfähige USB-Sticks aus Windows 7 bis 11 und aus Linux-Abbildern erstellen
- ISO, IMG, VHD sowie ZIP, XZ, GZ, BZ2 und ZST ohne vorheriges Entpacken schreiben
- BIOS und UEFI, mit und ohne Secure Boot
- Vor dem Schreiben prüfen, ob das Abbild auf Intel/AMD oder ARM startet
- Startprogramm mit der Secure-Boot-Sperrliste dieses PCs vergleichen (DBX und SBAT)
- Nach dem Schreiben alles zurücklesen und mit dem Abbild vergleichen
- Windows 11 ohne TPM-Prüfung und ohne Microsoft-Konto einrichten
- Ein vollständiges Windows auf dem USB-Laufwerk, das an anderen PCs startet (Windows To Go), auf Wunsch mit ausgeschalteten internen Festplatten
- Windows-Dateien über 4 GB automatisch für FAT32 aufteilen
- Änderungen auf Ubuntu- und Debian-Sticks behalten (Persistenz)
- Sticks ohne Namen, ohne Partition oder mit kaputter Tabelle reparieren
- Defekte Blöcke und Sticks mit gefälschter Größe finden
- USB-Sticks als IMG oder VHD sichern, DVDs als ISO
- Mit Fenster und im Terminal, auf Deutsch und Englisch

Fest eingebaute Laufwerke und das laufende System stehen nie zur Auswahl. USB-Festplatten erscheinen nur auf Wunsch.

## Herunterladen

| System | Datei | |
|---|---|---|
| **Windows 10 und 11** | [Flashy-Setup-2.5.2.exe](../../releases/latest/download/Flashy-Setup-2.5.2.exe) | Setup mit Eintrag im Startmenü |
| Windows, ohne Installation | [Flashy-2.5.2-portable.exe](../../releases/latest/download/Flashy-2.5.2-portable.exe) | Eine Datei, direkt starten |
| **Linux, mit Fenster** | [Flashy-Setup-2.5.2.run](../../releases/latest/download/Flashy-Setup-2.5.2.run) | Nutzt deine Paketverwaltung |
| Linux, ohne Installation | [Flashy-2.5.2-x86_64.AppImage](../../releases/latest/download/Flashy-2.5.2-x86_64.AppImage) | Eine Datei für 64-Bit-PCs |
| Ubuntu, Debian, Mint, Pop!_OS | [flashy_2.5.2_all.deb](../../releases/latest/download/flashy_2.5.2_all.deb) | Paket |
| Andere Distributionen | [flashy-2.5.2.tar.gz](../../releases/latest/download/flashy-2.5.2.tar.gz) | Quellcode mit `install.sh` |

Alle Versionen stehen unter [Releases](../../releases). Die Prüfsummen sind in `SHA256SUMS`.

## Installieren

### Windows

Setup starten, Nutzungsbedingungen annehmen, fertig. Entfernen geht in den Windows-Einstellungen unter „Apps“.

Windows fragt nach Administratorrechten, weil das Beschreiben eines Sticks sie braucht. Die Dateien sind noch nicht signiert, deshalb kann SmartScreen warnen.
Fehlt die WebView2 Runtime, wie bei einem frischen Windows 10, bietet das Setup an, sie von Microsoft zu holen.

### Linux

```sh
sh Flashy-Setup-2.5.2.run
```

oder mit dem Paket:

```sh
sudo apt install ./flashy_2.5.2_all.deb
```

oder aus dem Quellarchiv:

```sh
tar xf flashy-2.5.2.tar.gz
cd flashy-2.5.2
sudo ./install.sh
```

oder ganz ohne Installation als AppImage:

```sh
chmod +x Flashy-2.5.2-x86_64.AppImage
./Flashy-2.5.2-x86_64.AppImage
```

Das AppImage bringt alles für das Fenster mit. Zum Schreiben nutzt es Python 3 und die Laufwerks-Programme deines Systems; fehlt etwas, sagt Flashy es dir. Im Terminal: `sudo ./Flashy-2.5.2-x86_64.AppImage write abbild.iso /dev/sdb`.

Setup und Skript kennen apt, dnf, pacman, zypper, apk und xbps. Vorlagen für RPM und AUR liegen in `packaging/`.

## Getestet

Version 2.4.0 in virtuellen Maschinen:

| Geschrieben unter | Abbild | Ergebnis |
|---|---|---|
| Windows 11 | Windows 10 | startet mit BIOS, UEFI und Secure Boot, Windows vollständig installiert |
| Windows 10 | Windows 10 | startet mit Secure Boot |
| Windows 10 | Linux Mint | startet mit BIOS und Secure Boot |
| Linux Mint | Windows 10 | startet mit Secure Boot |
| Linux Mint | Linux Mint | identisch mit dem Abbild |

Windows To Go, Version 2.5.0 in virtuellen Maschinen:

| Geschrieben unter | Windows | Ergebnis |
|---|---|---|
| Linux Mint | Windows 10 Pro (MBR) | startet mit BIOS, UEFI und Secure Boot |
| Linux Mint | Windows 11 Pro (GPT) | startet mit UEFI und Secure Boot |
| Windows 11 | Windows 10 Pro (MBR) | startet mit BIOS, UEFI und Secure Boot |
| Windows 11 | Windows 10 Pro (GPT) | startet mit UEFI und Secure Boot |

**Auf einem echten PC:** Linux-Mint-Stick mit Flashy geschrieben, gebootet und Linux Mint davon ohne Probleme installiert.
Ein Nutzer hat berichtet, dass Windows To Go mit Tiny11 von einer externen USB-SSD am eigenen PC läuft. Mit langsamen USB-Sticks dauerte das Schreiben etwa eine Stunde und das Starten sehr lange.
Unsere eigenen Tests mit Windows 10 und 11 liefen in virtuellen Maschinen.

**AppImage:** In einer virtuellen Maschine mit Linux Mint wurde damit ein Stick geschrieben, der mit BIOS und UEFI startet. Unter Arch Linux und Debian 12 wurde nur das Fenster getestet.

Andere Distributionen und weitere echte PCs: [Dein Bericht](../../issues) hilft.

## Windows To Go

Windows-ISO auswählen, „Windows To Go“ und die Edition wählen. Flashy entpackt Windows auf das Laufwerk, und es startet von dort an anderen PCs.

- Nimm ein schnelles Laufwerk, am besten eine USB-SSD ab 64 GB. Die Mindestgröße hängt von der Edition ab, etwa 16 GB für Windows 10 und 21 GB für Windows 11.
- Die internen Festplatten des PCs bleiben ausgeschaltet. Das lässt sich vor dem Schreiben abwählen.
- Der erste Start dauert länger, weil Windows sich einrichtet.
- Du brauchst eine eigene Windows-Lizenz.

Im Terminal: `sudo flashy write Win11.iso /dev/sdb --to-go "Windows 11 Pro"`, mit `--internal-disks` bleiben die internen Festplatten verfügbar.

## Im Terminal

```console
$ flashy list
/dev/sdb         57,3 GB  SanDisk Ultra  DATEN

$ flashy info linuxmint-22.2-cinnamon-64bit.iso
$ sudo flashy write linuxmint-22.2-cinnamon-64bit.iso /dev/sdb
```

`sudo flashy repair /dev/sdb` setzt einen Stick zurück. `flashy write --help` zeigt alle Optionen.

<details>
<summary><b>DD-Modus oder ISO-Modus?</b></summary>

| | DD | ISO |
|---|---|---|
| Vorgehen | Abbild 1:1 auf den Stick | Stick formatieren, Dateien kopieren |
| Gut für | fast alle Linux-Abbilder, Raspberry Pi | Windows, Persistenz |
| Stick danach | belegt, bis er neu formatiert wird | restlicher Platz nutzbar |

Flashy wählt den passenden Modus selbst.

</details>

<details>
<summary><b>Selbst bauen</b></summary>

```sh
python3 usr/lib/flashy/run.py       # aus dem Quellordner starten
python3 -m pytest tests -q          # braucht kein Root und kein Laufwerk
./build.sh                          # Pakete nach dist/
packaging/appimage/build.sh RUNTIME # AppImage, unter Ubuntu 26.04
.\Build-Windows.ps1                 # Flashy.exe und Setup, unter Windows
```

Voraussetzungen: Python 3.8, GTK 3 mit WebKit2GTK, polkit, util-linux, dosfstools.
Je nach Aufgabe: `ntfs-3g`, `exfatprogs`, `wimlib`, `zstd`, `udftools`, `grub` für i386-pc.

| Datei | Aufgabe |
|---|---|
| `job.py` | Ablauf eines Auftrags |
| `rawio.py` | Lesen und Schreiben auf dem Laufwerk |
| `secureboot.py` | Abgleich mit der Secure-Boot-Sperrliste |
| `isoinfo.py`, `diskimage.py` | Abbilder erkennen und lesen |
| `platform_linux.py`, `platform_windows.py` | Laufwerke, Partitionen, Einhängen |
| `api.py`, `ui/` | Fenster |
| `cli.py` | Terminal |
| `installer/` | Setup für Windows und Linux |

Unter Linux läuft das Fenster ohne Root-Rechte. Nur der Schreibvorgang startet über polkit als eigener Prozess.

</details>

## Hilfe und Kontakt

- Etwas klappt nicht: [Fehler melden](../../issues/new/choose)
- Sicherheit: siehe [SECURITY.md](SECURITY.md)
- Mail: [kontakt.kindde@gmail.com](mailto:kontakt.kindde@gmail.com)
- Webseite: [kindde.de](https://kindde.de)
- Änderungen: [CHANGELOG.md](CHANGELOG.md)

## Flashy unterstützen

Flashy ist kostenlos. Wenn es dir Zeit gespart hat, freue ich mich über einen Kaffee.

[<img src="docs/coffee-de.svg" width="250" alt="Kaffee spendieren">](https://buymeacoffee.com/kindde.studio)

Ein Stern auf GitHub und ein Fehlerbericht helfen genauso.

## Lizenz

Flashy wurde von Rayan K., [KindDE.de](https://kindde.de), gemacht. Es ist kostenlos nutzbar unter der [Flashy-Lizenz](LICENSE):

| Erlaubt | Nicht erlaubt |
|---|---|
| Kostenlos nutzen, privat und bei der Arbeit | Verkaufen oder Geld für den Zugang verlangen |
| Unverändert und kostenlos weitergeben | Unter anderem Namen oder als eigenes Werk veröffentlichen |
| Code lesen und für sich selbst ändern | Veränderte Fassungen weitergeben |
| Änderungen als Pull Request vorschlagen | Autor, Links oder Lizenz entfernen |

Es gilt der vollständige Text in [LICENSE](LICENSE). Mitgelieferte Bibliotheken: siehe `usr/share/doc/flashy/copyright`.
Windows ist eine Marke von Microsoft, Linux eine Marke von Linus Torvalds. Flashy ist mit ihnen nicht verbunden.
