"""Boot-Meldungen: Erklärt beim Starten vom Stick, warum es nicht geht und was zu tun ist.

* BIOS-PCs: eigener MBR-Code (Quelltext: bootsrc/mbr_msg.asm), Text in CP437.
* UEFI-PCs: kleines x86-64-EFI-Programm als EFI/BOOT/BOOTX64.EFI
  (Quelltext: bootsrc/efi_msg.asm), Text in UTF-16.

Beide warten auf einen Tastendruck und geben den Start dann an die Firmware zurück,
damit der PC normal vom nächsten Gerät weiterstartet.
"""
from __future__ import annotations

import struct

MBR_CODE = bytes.fromhex(
    "fa31c08ed88ec08ed0bc007cfbfcb80300cd10be2d7cac84c07409b40ebb0e00cd10ebf231c0cd16cd18f4ebfd")
EFI_CODE = bytes.fromhex(
    "5356574883ec404889d3488b436031c931d24531c04531c9ff9000010000488b73404889f1ba0e000000ff5628"
    "4889f1ff56304889f1488d1551000000ff56084889f1ba07000000ff5628488b7b304889f931d2ff17488b4360"
    "b901000000488d57104c8d442420ff50604889f9488d542428ff57084885c075db48b80e00000000000080488"
    "3c4405f5e5bc390")

MBR_TEXT_MAX = 440 - len(MBR_CODE) - 1

_HEAD = {"de": "FLASHY - Startproblem erkannt", "en": "FLASHY - boot problem detected"}
_KEY = {"de": "Taste drücken: PC startet vom nächsten Gerät.",
        "en": "Press any key to boot from the next device."}
_KEY_EFI = {"de": "Taste drücken: Der PC startet vom nächsten Gerät.",
            "en": "Press any key to boot from the next device."}

REASONS = {
    "bios_uefi_only": {
        "de": ("Dieser Stick startet nur im UEFI-Modus.",
               "Im BIOS-Setup UEFI-Start aktivieren (CSM/Legacy aus)\r\noder den Stick mit Zielsystem 'BIOS oder UEFI' neu erstellen."),
        "en": ("This drive can only boot in UEFI mode.",
               "Enable UEFI boot in the firmware setup (disable CSM/Legacy)\r\nor recreate the drive with target 'BIOS or UEFI'."),
    },
    "bios_no_loader": {
        "de": ("Dieses Abbild hat keinen BIOS-Bootloader.",
               "Im Firmware-Setup UEFI-Start verwenden oder den Stick\r\nmit Flashy im DD-Modus neu erstellen."),
        "en": ("This image has no BIOS boot loader.",
               "Boot in UEFI mode or recreate the drive with Flashy\r\nin DD mode."),
    },
    "not_bootable": {
        "de": ("Dieser Stick ist nicht bootfähig, er enthält nur Daten.",
               "Stick abziehen oder ein ISO-Abbild mit Flashy schreiben."),
        "en": ("This drive is not bootable, it only contains data.",
               "Remove the drive or write an ISO image with Flashy."),
    },
    "efi_bios_only": {
        "de": ("Dieses Abbild unterstützt keinen UEFI-Start (nur altes BIOS).",
               "Im Firmware-Setup 'CSM' bzw. 'Legacy Boot' aktivieren und\r\n"
               "den Stick im Boot-Menü ohne 'UEFI:'-Präfix auswählen."),
        "en": ("This image does not support UEFI boot (legacy BIOS only).",
               "Enable 'CSM' or 'Legacy boot' in the firmware setup and select\r\n"
               "the drive in the boot menu without the 'UEFI:' prefix."),
    },
    "efi_arm64": {
        "de": ("Dieses Abbild ist für ARM64-Geräte (z. B. Snapdragon), nicht für\r\n"
               "PCs mit Intel- oder AMD-Prozessor.",
               "Die x64-Version (amd64 / x86_64) des Systems herunterladen."),
        "en": ("This image is for ARM64 devices (e.g. Snapdragon), not for PCs\r\n"
               "with an Intel or AMD processor.",
               "Download the x64 (amd64 / x86_64) version of the system."),
    },
    "efi_ia32": {
        "de": ("Dieses Abbild ist eine 32-Bit-Version. Sie startet auf diesem\r\n"
               "64-Bit-UEFI-PC nicht.",
               "Die 64-Bit-Version (x64 / amd64) verwenden oder im Firmware-Setup\r\n"
               "'CSM'/'Legacy Boot' aktivieren."),
        "en": ("This image is a 32-bit version and cannot boot on this\r\n"
               "64-bit UEFI PC.",
               "Use the 64-bit version (x64 / amd64) or enable 'CSM'/'Legacy boot'\r\n"
               "in the firmware setup."),
    },
    "efi_win7_failed": {
        "de": ("Windows 7 bringt keinen UEFI-Bootloader für USB-Sticks mit und er\r\n"
               "konnte nicht automatisch ergänzt werden.",
               "Im Firmware-Setup 'CSM'/'Legacy Boot' aktivieren und den Stick ohne\r\n"
               "'UEFI:'-Präfix starten."),
        "en": ("Windows 7 has no UEFI boot loader for USB drives and it could not\r\n"
               "be added automatically.",
               "Enable 'CSM'/'Legacy boot' in the firmware setup and boot the drive\r\n"
               "without the 'UEFI:' prefix."),
    },
}


def _text(reason: str, lang: str, efi: bool) -> str:
    lang = lang if lang in ("de", "en") else "en"
    problem, fix = REASONS[reason][lang]
    p_lbl, f_lbl = ("Problem:", "Lösung:") if lang == "de" else ("Problem:", "Solution:")
    key = (_KEY_EFI if efi else _KEY)[lang]
    if efi:
        return (f"\r\n  {_HEAD[lang]}\r\n\r\n  {p_lbl}\r\n  " + problem.replace("\r\n", "\r\n  ") +
                f"\r\n\r\n  {f_lbl}\r\n  " + fix.replace("\r\n", "\r\n  ") + f"\r\n\r\n  {key}\r\n")
    return f"{_HEAD[lang]}\r\n\r\n{p_lbl} {problem}\r\n\r\n{f_lbl}\r\n{fix}\r\n\r\n{key}"


def mbr_code(reason: str, lang: str) -> bytes:
    """Liefert genau 440 Bytes Bootcode (Partitionstabelle ab Byte 446 bleibt unberührt)."""
    txt = _text(reason, lang, efi=False).encode("cp437", "replace")[:MBR_TEXT_MAX]
    code = MBR_CODE + txt + b"\x00"
    return code.ljust(440, b"\x00")


def write_mbr(device_path_or_fd, reason: str, lang: str):
    import os
    code = mbr_code(reason, lang)
    own = not isinstance(device_path_or_fd, int)
    fd = os.open(device_path_or_fd, os.O_RDWR | getattr(os, "O_BINARY", 0)) if own else device_path_or_fd
    try:
        os.lseek(fd, 0, os.SEEK_SET)
        sector = bytearray(os.read(fd, 512))
        sector[:440] = code
        if sector[510:512] != b"\x55\xaa":
            sector[510:512] = b"\x55\xaa"
        os.lseek(fd, 0, os.SEEK_SET)
        os.write(fd, bytes(sector))
        try:
            os.fsync(fd)
        except OSError:
            pass
    finally:
        if own:
            os.close(fd)


def _align(n, a):
    return (n + a - 1) // a * a


def efi_app(reason: str, lang: str) -> bytes:
    """Baut eine vollständige, positionsunabhängige EFI-Anwendung (x86-64)."""
    msg = _text(reason, lang, efi=True).encode("utf-16-le") + b"\x00\x00"
    text = EFI_CODE + msg
    FA, SA = 0x200, 0x1000
    hdr_size = FA
    text_rva = SA
    text_raw = _align(len(text), FA)
    reloc_rva = text_rva + _align(len(text), SA)
    reloc = struct.pack("<IIH", text_rva, 10, 0)
    reloc_raw = _align(len(reloc), FA)
    image_size = reloc_rva + SA

    dos = bytearray(0x40)
    dos[0:2] = b"MZ"
    struct.pack_into("<I", dos, 0x3C, 0x40)
    coff = struct.pack("<HHIIIHH", 0x8664, 2, 0, 0, 0, 0xF0, 0x0226)
    dirs = [(0, 0)] * 16
    dirs[5] = (reloc_rva, len(reloc))
    opt = struct.pack("<HBBIIIII", 0x20B, 0, 0, text_raw, reloc_raw, 0, text_rva, text_rva)
    opt += struct.pack("<QIIHHHHHHIIIIHHQQQQII",
                       0, SA, FA, 0, 0, 0, 0, 0, 0, 0, image_size, hdr_size, 0, 10, 0,
                       0x10000, 0x10000, 0x10000, 0x1000, 0, 16)
    opt += b"".join(struct.pack("<II", a, s) for a, s in dirs)
    assert len(opt) == 0xF0

    def section(name, vsize, rva, raw_size, raw_ptr, chars):
        return struct.pack("<8sIIIIIIHHI", name, vsize, rva, raw_size, raw_ptr, 0, 0, 0, 0, chars)

    sec = section(b".text", len(text), text_rva, text_raw, hdr_size, 0x60000020)
    sec += section(b".reloc", len(reloc), reloc_rva, reloc_raw, hdr_size + text_raw, 0x42000040)
    head = bytes(dos) + b"PE\x00\x00" + coff + opt + sec
    out = head.ljust(hdr_size, b"\x00") + text.ljust(text_raw, b"\x00") + reloc.ljust(reloc_raw, b"\x00")
    return out


def efi_reason_for(info: dict) -> str | None:
    """Welche UEFI-Meldung braucht ein Stick aus diesem Abbild (wenn BOOTX64.EFI fehlt)?"""
    archs = info.get("efi_archs") or []
    if "x64" in archs:
        return None
    if info.get("win7_efi"):
        return "efi_win7_failed"
    if "arm64" in archs or "arm" in archs:
        return "efi_arm64"
    if "ia32" in archs:
        return "efi_ia32"
    return "efi_bios_only"
