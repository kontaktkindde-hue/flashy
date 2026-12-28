"""Nutzungsbedingungen: Text, Version und gemerkte Zustimmung."""
from __future__ import annotations

import os
import sys

VERSION = 1
MARKER = "terms.txt"

DE = """Nutzungsbedingungen für Flashy

Stand: 28.12.2026
Anbieter: Rayan K., KindDE.de, kontakt.kindde@gmail.com

1. Was Flashy macht
Flashy schreibt Abbilder von Windows, Linux und anderen Systemen auf USB-Laufwerke, formatiert sie und sichert ihren Inhalt.

2. Kosten und Lizenz
Flashy ist kostenlos. Du darfst es nutzen und unverändert kostenlos weitergeben. Nicht erlaubt sind der Verkauf, die Weitergabe veränderter Fassungen, die Veröffentlichung unter anderem Namen und das Entfernen des Autors. Es gilt die beiliegende Flashy-Lizenz; sie geht diesen Bedingungen vor. Spenden sind freiwillig und geben keinen Anspruch auf eine Leistung.

3. Deine Daten auf dem Laufwerk
Beim Schreiben, Formatieren und Reparieren wird das ausgewählte Laufwerk vollständig gelöscht. Sichere vorher, was du behalten willst, und prüfe vor dem Start, ob das richtige Laufwerk ausgewählt ist.

4. Abbilder und fremde Lizenzen
Flashy liefert keine Betriebssysteme mit. Verwende nur Abbilder, die du nutzen darfst. Für Windows, Linux und andere Systeme gelten die Bedingungen ihrer Hersteller. Flashy ersetzt keine Lizenz und keinen Produktschlüssel.

5. Datenschutz
Flashy braucht kein Konto und sendet keine Daten an KindDE.de. Einstellungen bleiben auf diesem Computer. Links öffnen den Browser; dort gilt der Datenschutz der jeweiligen Seite. Fehlt unter Windows die WebView2 Runtime, lädt Flashy sie nach deiner Zustimmung von Microsoft.

6. Haftung
Flashy wird kostenlos und so bereitgestellt, wie es ist. Ein fehlerfreier Betrieb auf jedem Gerät kann nicht zugesagt werden. Die Haftung ist ausgeschlossen, soweit das Gesetz es erlaubt. Sie bleibt bestehen bei Vorsatz und grober Fahrlässigkeit, bei Schäden an Leben, Körper oder Gesundheit und überall dort, wo das Gesetz sie zwingend vorschreibt.

7. Marken
Windows ist eine Marke von Microsoft, Linux eine Marke von Linus Torvalds. Flashy ist mit keinem Hersteller verbunden.
"""

EN = """Terms of use for Flashy

As of: 28 December 2026
Provider: Rayan K., KindDE.de, kontakt.kindde@gmail.com

1. What Flashy does
Flashy writes images of Windows, Linux and other systems to USB drives, formats drives and backs up their contents.

2. Price and licence
Flashy is free. You may use it and share unmodified copies free of charge. You may not sell it, pass on modified versions, publish it under another name or remove the author. The enclosed Flashy License applies and takes precedence over these terms. Donations are voluntary and do not entitle you to any service.

3. Your data on the drive
Writing, formatting and repairing erases the selected drive completely. Back up what you want to keep, and check that the right drive is selected before you start.

4. Images and other licences
Flashy does not include any operating system. Only use images you are allowed to use. Windows, Linux and other systems are subject to the terms of their makers. Flashy does not replace a licence or a product key.

5. Privacy
Flashy needs no account and sends no data to KindDE.de. Settings stay on this computer. Links open your browser, where the privacy policy of that site applies. If the WebView2 Runtime is missing on Windows, Flashy downloads it from Microsoft after you agree.

6. Liability
Flashy is provided free of charge and as it is. Error-free operation on every device cannot be promised. Liability is excluded as far as the law allows. It remains in cases of intent and gross negligence, for injury to life, body or health, and wherever the law requires it.

7. Trademarks
Windows is a trademark of Microsoft, Linux is a trademark of Linus Torvalds. Flashy is not affiliated with any of these companies.
"""


def text(lang: str) -> str:
    return DE if lang == "de" else EN


def marker_paths() -> list[str]:
    if getattr(sys, "frozen", False):
        return [os.path.join(os.path.dirname(os.path.abspath(sys.executable)), MARKER)]
    return []


def accepted(settings: dict) -> bool:
    try:
        if int(settings.get("terms") or 0) >= VERSION:
            return True
    except (TypeError, ValueError):
        pass
    for path in marker_paths():
        try:
            with open(path, encoding="utf-8") as f:
                if int(f.readline(16).strip() or 0) >= VERSION:
                    return True
        except (OSError, ValueError):
            continue
    return False
