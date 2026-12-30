"""Windows-Implementierung für Windows 7, 8, 8.1, 10 und 11 (32 und 64 Bit).

Neuere Windows-Versionen bieten die Storage-Befehle (Get-Disk, Format-Volume, Mount-DiskImage).
Windows 7 hat nur PowerShell 2.0 – dafür gibt es jeweils einen Weg über WMI, diskpart,
mountvol, format.com, Windows-API-Aufrufe und den eingebauten ISO-Entpacker.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import string
import struct
import sys
import tempfile
import time

from .i18n import T
from .util import GiB, JobError, powershell, ps_quote, run, stream, win_exe

FS_WIN = {"fat32": "FAT32", "ntfs": "NTFS", "exfat": "exFAT"}


def windows_build() -> int:
    try:
        return int(sys.getwindowsversion().build)
    except Exception:
        return 0


MODERN = windows_build() >= 9200

_LIST_MODERN = r"""
$ErrorActionPreference = 'SilentlyContinue'
if (-not (Get-Command Get-Disk -ErrorAction SilentlyContinue)) { 'NOSTORAGE'; exit }
$out = @()
$drives = @{}
foreach ($w in Get-CimInstance Win32_DiskDrive) { $drives[[int]$w.Index] = $w }
foreach ($disk in Get-Disk) {
  $bus = [string]$disk.BusType
  if (@('USB','SD','MMC') -notcontains $bus) { continue }
  if ($disk.IsBoot -or $disk.IsSystem) { continue }
  $n = [int]$disk.Number
  $w = $drives[$n]
  $media = if ($w) { [string]$w.MediaType } else { '' }
  $letters = @(Get-Partition -DiskNumber $n | ForEach-Object { [string]$_.DriveLetter } | Where-Object { $_ -match '^[A-Za-z]$' })
  $labels = @()
  foreach ($l in $letters) { $v = Get-Volume -DriveLetter $l; if ($v.FileSystemLabel) { $labels += [string]$v.FileSystemLabel } }
  $model = if ($disk.FriendlyName) { [string]$disk.FriendlyName } elseif ($w) { [string]$w.Model } else { "Disk $n" }
  $out += [pscustomobject]@{
    index = $n; model = $model; size = [int64]$disk.Size; bus = $bus; media = $media
    readonly = [bool]$disk.IsReadOnly; letters = $letters; labels = $labels
    serial = ([string]$disk.SerialNumber).Trim()
  }
}
ConvertTo-Json -InputObject @($out) -Depth 4 -Compress
"""

_LIST_WMI = r"""
$ErrorActionPreference = 'SilentlyContinue'
$sys = ([string]$env:SystemDrive).ToUpper()
foreach ($d in Get-WmiObject Win32_DiskDrive) {
  $pnp = [string]$d.PNPDeviceID
  $media = [string]$d.MediaType
  $iface = [string]$d.InterfaceType
  $usb = ($iface -eq 'USB') -or ($pnp -match '^(USBSTOR|UASPSTOR)\\')
  $sd = ($pnp -match '^(SD|SDBUS)\\') -or ($media -match 'Removable')
  if (-not ($usb -or $sd)) { continue }
  $id = ([string]$d.DeviceID).Replace('\', '\\')
  $letters = @(); $labels = @(); $isSys = $false
  foreach ($p in Get-WmiObject -Query "ASSOCIATORS OF {Win32_DiskDrive.DeviceID='$id'} WHERE AssocClass=Win32_DiskDriveToDiskPartition") {
    foreach ($l in Get-WmiObject -Query "ASSOCIATORS OF {Win32_DiskPartition.DeviceID='$($p.DeviceID)'} WHERE AssocClass=Win32_LogicalDiskToPartition") {
      $letter = ([string]$l.DeviceID).Substring(0, 1)
      if (([string]$l.DeviceID).ToUpper() -eq $sys) { $isSys = $true }
      $letters += $letter
      if ($l.VolumeName) { $labels += ([string]$l.VolumeName -replace '[|;\r\n]', '_') }
    }
  }
  if ($isSys) { continue }
  $model = ([string]$d.Model) -replace '[|;\r\n]', '_'
  $bus = if ($usb) { 'USB' } else { 'SD' }
  'D|' + $d.Index + '|' + $model + '|' + $d.Size + '|' + ($media -replace '[|\r\n]', '_') + '|' + $bus + '|' + ($letters -join ';') + '|' + ($labels -join ';')
}
"""


def _k32():
    """kernel32 mit vollständigen Typangaben (wichtig für 64-Bit-Handles)."""
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
                                    wintypes.LPVOID, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID]
    k32.DeviceIoControl.restype = wintypes.BOOL
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    k32.CloseHandle.restype = wintypes.BOOL
    return k32


def _invalid(h) -> bool:
    import ctypes
    return not h or h == ctypes.c_void_p(-1).value


def _partition_info(letter: str) -> tuple:
    """(Startposition, Größe) einer Partition in Bytes – per Windows-API, funktioniert ab Windows XP."""
    import ctypes
    from ctypes import wintypes
    k32 = _k32()
    h = k32.CreateFileW(rf"\\.\{letter}:", 0, 0x3, None, 3, 0, None)
    if _invalid(h):
        raise JobError(T("Laufwerk {l}: kann nicht geöffnet werden.", "Cannot open drive {l}:.", l=letter))
    try:
        buf = ctypes.create_string_buffer(144)
        ret = wintypes.DWORD()
        if not k32.DeviceIoControl(h, 0x00070048, None, 0, buf, len(buf), ctypes.byref(ret), None):
            raise JobError(T("Partitionsdaten von {l}: nicht lesbar.", "Cannot read partition data of {l}:.", l=letter))
        start, length = struct.unpack_from("<qq", buf.raw, 8)
        return start, length
    finally:
        k32.CloseHandle(h)


class WindowsPlatform:
    name = "windows"
    supports_fs = ("fat32", "ntfs", "exfat")

    def list_devices(self, show_hdd: bool = False) -> list:
        raw = []
        if MODERN:
            try:
                out = powershell(_LIST_MODERN, check=False, timeout=30).stdout.strip()
                if out and out != "NOSTORAGE":
                    data = json.loads(out)
                    raw = [data] if isinstance(data, dict) else data
            except Exception:
                raw = []
        if not raw:
            raw = self._list_wmi()
        devices = []
        for d in raw:
            try:
                size = int(d.get("size") or 0)
                index = int(d["index"])
            except (TypeError, ValueError, KeyError):
                continue
            if size <= 0 or d.get("readonly"):
                continue
            media = (d.get("media") or "").lower()
            removable = "removable" in media or d.get("bus") in ("SD", "MMC")
            looks_hdd = not removable and ("external hard" in media or size > 512 * 1024 ** 3)
            if looks_hdd and not show_hdd:
                continue
            letters = [x.upper() for x in (d.get("letters") or []) if isinstance(x, str) and len(x) == 1 and x.isalpha()]
            name = (d.get("model") or f"Datenträger {index}").replace(" USB Device", "").strip()
            devices.append({
                "id": str(index),
                "index": index,
                "path": rf"\\.\PhysicalDrive{index}",
                "raw": rf"\\.\PhysicalDrive{index}",
                "size": size,
                "vendor": "",
                "model": name,
                "serial": str(d.get("serial") or ""),
                "name": name,
                "labels": [x for x in (d.get("labels") or []) if isinstance(x, str)],
                "mounts": [f"{x}:" for x in letters],
                "bus": "USB" if d.get("bus") == "USB" else "SD/MMC",
                "removable": removable,
                "hdd": looks_hdd,
            })
        return devices

    @staticmethod
    def _list_wmi() -> list:
        try:
            out = powershell(_LIST_WMI, check=False, timeout=45).stdout
        except Exception:
            return []
        result = []
        for line in out.splitlines():
            parts = line.strip().split("|")
            if len(parts) != 8 or parts[0] != "D":
                continue
            _, idx, model, size, media, bus, letters, labels = parts
            result.append({"index": idx, "model": model, "size": size, "media": media, "bus": bus,
                           "letters": [x for x in letters.split(";") if x], "labels": [x for x in labels.split(";") if x]})
        return result

    def _diskpart(self, lines: list, log):
        script = "\r\n".join(lines) + "\r\nexit\r\n"
        fd, path = tempfile.mkstemp(suffix=".txt", prefix="flashy-dp-")
        with os.fdopen(fd, "w", encoding="ascii") as f:
            f.write(script)
        try:
            log("diskpart: " + " | ".join(lines))
            r = run([win_exe("diskpart.exe"), "/s", path], check=False, log=log, timeout=600)
            if r.returncode != 0:
                raise JobError(T("diskpart ist fehlgeschlagen – ist das Laufwerk schreibgeschützt oder in Benutzung?",
                                 "diskpart failed – is the drive write-protected or in use?"))
        finally:
            os.unlink(path)

    def release_device(self, dev: dict, log):
        """Laufwerksbuchstaben entfernen. Nicht mit /p: Das schaltet Wechselmedien offline, diskpart meldet dann „nicht bereit“."""
        for m in dev.get("mounts") or []:
            if m and m[0].isalpha():
                run([win_exe("mountvol.exe"), f"{m[0]}:\\", "/d"], check=False, log=log, timeout=60)

    def wipe(self, dev: dict, log):
        lines = [f"select disk {int(dev['index'])}", "attributes disk clear readonly noerr", "online disk noerr", "clean"]
        for attempt in range(4):
            try:
                self._diskpart(lines, log)
                break
            except JobError:
                if attempt == 3:
                    raise
                time.sleep(2)
                self._diskpart(["rescan"], log)
        time.sleep(1)

    def _patiently(self, lines: list, log):
        """Neue Partitionen meldet Windows manchmal erst nach einigen Sekunden."""
        for attempt in range(6):
            try:
                return self._diskpart(lines, log)
            except JobError:
                if attempt == 5:
                    raise
                time.sleep(2)
                self._diskpart(["rescan"], log)

    def _drop_reserved_partition(self, disk: str, log):
        """Auf USB-Festplatten legt „convert gpt“ vorn eine MSR-Partition an, auf Sticks nicht."""
        try:
            self._diskpart([disk, "select partition 1", "delete partition override"], log)
        except JobError:
            log(T("Keine reservierte Partition vorhanden.", "No reserved partition present."))

    def reread(self, dev: dict, log):
        if MODERN:
            powershell("Update-HostStorageCache", check=False, log=log)
        else:
            self._diskpart(["rescan"], log)
        time.sleep(1.5)

    def partition(self, dev: dict, scheme: str, layout: list, bios_active: bool, log) -> list:
        disk = f"select disk {int(dev['index'])}"
        self._diskpart([disk, "clean", "convert gpt" if scheme == "gpt" else "convert mbr"], log)
        if scheme == "gpt":
            self._drop_reserved_partition(disk, log)
        lines, letters = [disk], []
        for part in layout:
            size = part.get("size")
            create = "create partition primary align=1024"
            if size:
                create += f" size={max(1, int(size) // (1024 * 1024))}"
            lines.append(create)
        self._diskpart(lines, log)
        for i in range(len(layout)):
            letter = self._free_letter(exclude=letters)
            letters.append(letter)
            lines = [disk, f"select partition {i + 1}"]
            if i == 0 and bios_active and scheme == "mbr":
                lines.append("active")
            self._patiently([*lines, f"assign letter={letter}"], log)
        self.reread(dev, log)
        return [f"{x}:" for x in letters]

    @staticmethod
    def _free_letter(exclude=()) -> str:
        used = {c for c in string.ascii_uppercase if os.path.exists(f"{c}:\\")}
        try:
            import ctypes
            mask = ctypes.windll.kernel32.GetLogicalDrives()
            used |= {c for i, c in enumerate(string.ascii_uppercase) if mask >> i & 1}
        except AttributeError:
            pass
        for c in reversed("DEFGHIJKLMNOPQRSTUVWXYZ"):
            if c not in used and c not in exclude:
                return c
        raise JobError(T("Kein freier Laufwerksbuchstabe verfügbar.", "No free drive letter available."))

    def format(self, part: str, fs: str, label: str, cluster: int | None, log, dev=None, part_size=None):
        if fs not in FS_WIN:
            raise JobError(T("Dateisystem {fs} wird unter Windows nicht unterstützt.", "File system {fs} is not supported on Windows.", fs=fs))
        offset, size = _partition_info(part[0])
        if fs == "fat32" and size > 32 * GiB:
            from . import fat32
            log(T("Partition > 32 GB: verwende eingebauten FAT32-Formatierer.", "Partition > 32 GB: using built-in FAT32 formatter."))
            with _LockedVolume(rf"\\.\{part[0]}:", log) as lv:
                fat32.format_fat32(lv.fd, 0, size, label, cluster, log, hidden_sectors=offset // 512)
            self.mount(part, log)
            return
        clean_label = label.replace('"', "")
        if MODERN:
            cmd = (f"Format-Volume -DriveLetter {part[0]} -FileSystem {FS_WIN[fs]} -Force -Confirm:$false "
                   f"-NewFileSystemLabel {ps_quote(clean_label)}")
            if cluster:
                cmd += f" -AllocationUnitSize {int(cluster)}"
            if powershell(cmd + " | Out-Null", check=False, log=log, timeout=3600).returncode == 0:
                return
        args = [win_exe("format.com"), f"{part[0]}:", f"/FS:{FS_WIN[fs]}", f"/V:{clean_label}", "/Q", "/X", "/Y"]
        if cluster:
            args.append(f"/A:{int(cluster)}")
        run(args, input_text="\r\n", log=log, timeout=3600)

    def mount(self, part: str, log, readonly=False) -> str:
        root = part[0] + ":\\"
        for _ in range(60):
            if os.path.exists(root):
                return root
            time.sleep(0.25)
        raise JobError(T("Laufwerk {part} ist nicht verfügbar.", "Drive {part} is not available.", part=part))

    def unmount(self, mnt: str, log):
        pass

    def mount_iso(self, iso: str, log) -> str | None:
        """ISO einhängen (ab Windows 8). Unter Windows 7 nutzt Flashy den eingebauten Entpacker."""
        if not MODERN:
            return None
        ps = (f"$i = Mount-DiskImage -ImagePath {ps_quote(iso)} -PassThru -StorageType ISO -Access ReadOnly; "
              "for ($k = 0; $k -lt 20; $k++) { $l = ($i | Get-Volume).DriveLetter; if ($l) { break }; "
              "Start-Sleep -Milliseconds 300 }; $l")
        out = powershell(ps, check=False, log=log, timeout=120).stdout.strip()
        if out and out[0].isalpha():
            return out[0] + ":\\"
        return None

    def unmount_iso(self, mnt: str, log, iso: str | None = None):
        if iso and MODERN:
            powershell(f"Dismount-DiskImage -ImagePath {ps_quote(iso)} | Out-Null", check=False, log=log)

    def can_split_wim(self) -> bool:
        return MODERN

    def split_wim(self, src: str, dst_dir: str, log, part_mb: int = 3800):
        run([win_exe("dism.exe"), "/English", "/Split-Image", f"/ImageFile:{src}",
             f"/SWMFile:{os.path.join(dst_dir, 'install.swm')}", f"/FileSize:{part_mb}"], log=log, timeout=7200)

    @staticmethod
    def keep_on_screen(hwnd: int):
        """Schiebt das Fenster hoch, wenn sein unterer Rand hinter der Taskleiste liegt."""
        import ctypes
        from ctypes import wintypes

        class MonitorInfo(ctypes.Structure):
            _fields_ = [("size", wintypes.DWORD), ("monitor", wintypes.RECT), ("work", wintypes.RECT), ("flags", wintypes.DWORD)]

        user32, rect, info = ctypes.WinDLL("user32"), wintypes.RECT(), MonitorInfo(ctypes.sizeof(MonitorInfo))
        user32.MonitorFromWindow.restype = wintypes.HMONITOR
        user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
        user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(MonitorInfo)]
        user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND] + [ctypes.c_int] * 4 + [wintypes.UINT]
        if not (user32.GetWindowRect(hwnd, ctypes.byref(rect))
                and user32.GetMonitorInfoW(user32.MonitorFromWindow(hwnd, 2), ctypes.byref(info))):
            return
        over = rect.bottom - info.work.bottom
        if over > 0:
            user32.SetWindowPos(hwnd, None, rect.left, max(info.work.top, rect.top - over), 0, 0, 0x0001 | 0x0004 | 0x0010)

    def wtg_missing(self) -> str | None:
        return None if MODERN else T("Windows To Go lässt sich ab Windows 8 erstellen.", "Windows To Go can be created on Windows 8 or later.")

    def apply_image(self, wim: str, index: int, part: str, progress):
        progress.set_step(T("Windows wird entpackt", "Extracting Windows"), 0)

        def on_line(line):
            m = re.search(r"(\d+)[.,]\d%", line)
            if m:
                progress.update(int(m[1]))
            return bool(m)

        with tempfile.TemporaryDirectory(prefix="flashy-dism-", ignore_cleanup_errors=True) as scratch:
            stream([win_exe("dism.exe"), "/English", "/Apply-Image", f"/ImageFile:{wim}", f"/Index:{index}",
                    f"/ApplyDir:{part[0]}:\\", "/Verify", f"/ScratchDir:{scratch}"],
                   on_line, check_cancel=progress.check, log=progress.log)

    def wtg_boot(self, dev: dict, win: str, boot: str, edition: dict, efi: bool, bios: bool, log) -> dict:
        """bcdboot aus dem neuen Windows, sonst das von diesem PC."""
        firmware = "ALL" if efi and bios else "UEFI" if efi else "BIOS"
        for tool in (os.path.join(win, "Windows", "System32", "bcdboot.exe"), win_exe("bcdboot.exe")):
            try:
                r = run([tool, os.path.join(win, "Windows"), "/s", boot[:2], "/f", firmware], check=False, log=log, timeout=600)
            except (OSError, JobError) as e:
                log(repr(e))
                continue
            if r.returncode == 0:
                return {"efi": efi, "bios": bios}
        raise JobError(T("Die Startdateien ließen sich nicht schreiben (bcdboot).", "Could not write the boot files (bcdboot)."))

    def wtg_finish(self, dev: dict, scheme: str, log):
        if scheme == "gpt":
            try:
                self._diskpart([f"select disk {int(dev['index'])}", "select partition 1",
                                "set id=c12a7328-f81f-11d2-ba4b-00a0c93ec93b override noerr"], log)
            except JobError as e:
                log(str(e))

    def extract_bootmgfw(self, wim: str, out_file: str, log) -> bool:
        """Windows 7 als Ziel: UEFI-Loader aus boot.wim holen – über DISM (neue und alte Syntax)."""
        dism = win_exe("dism.exe")
        mnt = tempfile.mkdtemp(prefix="flashy-wim-")
        attempts = [
            ([dism, "/English", "/Mount-Image", f"/ImageFile:{wim}", "/Index:1", f"/MountDir:{mnt}", "/ReadOnly"],
             [dism, "/English", "/Unmount-Image", f"/MountDir:{mnt}", "/Discard"]),
            ([dism, "/English", "/Mount-Wim", f"/WimFile:{wim}", "/Index:1", f"/MountDir:{mnt}", "/ReadOnly"],
             [dism, "/English", "/Unmount-Wim", f"/MountDir:{mnt}", "/Discard"]),
        ]
        try:
            for mount_cmd, unmount_cmd in attempts:
                if run(mount_cmd, check=False, log=log, timeout=900).returncode != 0:
                    continue
                try:
                    src = os.path.join(mnt, "Windows", "Boot", "EFI", "bootmgfw.efi")
                    if os.path.exists(src):
                        os.makedirs(os.path.dirname(out_file), exist_ok=True)
                        shutil.copyfile(src, out_file)
                        return True
                finally:
                    run(unmount_cmd, check=False, log=log, timeout=900)
            return False
        finally:
            try:
                os.rmdir(mnt)
            except OSError:
                pass

    def install_bios_windows(self, dev: dict, part: str, mnt: str, iso_root: str, fs: str, log):
        candidates = [os.path.join(iso_root, "boot", "bootsect.exe"), os.path.join(mnt, "boot", "bootsect.exe"),
                      win_exe("bootsect.exe")]
        for bootsect in candidates:
            if os.path.exists(bootsect) and run([bootsect, "/nt60", f"{part[0]}:", "/force", "/mbr"],
                                                check=False, log=log, timeout=120).returncode == 0:
                return True
        log(T("BIOS-Bootcode konnte nicht geschrieben werden (bootsect). UEFI-Start funktioniert.",
              "Could not write BIOS boot code (bootsect). UEFI boot works."))
        return False

    def install_bios_linux(self, dev, part, mnt, info, fs, log) -> bool:
        log(T("Hinweis: BIOS-Start für Linux im ISO-Modus wird unter Windows nicht eingerichtet – "
              "für BIOS-PCs den DD-Modus verwenden. UEFI funktioniert.",
              "Note: BIOS boot for Linux in ISO mode is not set up on Windows – use DD mode for BIOS PCs. UEFI works."))
        return False

    def sync(self, log):
        pass

    def eject(self, dev: dict, log):
        for m in dev.get("mounts") or []:
            if m and m[0].isalpha():
                run([win_exe("mountvol.exe"), f"{m[0]}:\\", "/p"], check=False, log=log, timeout=60)

    def host_locale(self) -> dict:
        """Sprache, Tastatur und Zeitzone dieses PCs – per Windows-API und tzutil (ab Windows 7)."""
        import ctypes
        result = {"locale": "en-US", "input": None, "win_tz": None}
        try:
            buf = ctypes.create_unicode_buffer(85)
            if ctypes.windll.kernel32.GetUserDefaultLocaleName(buf, 85):
                result["locale"] = buf.value
            kl = ctypes.create_unicode_buffer(9)
            if ctypes.windll.user32.GetKeyboardLayoutNameW(kl):
                layout = kl.value.lower()
                result["input"] = f"{layout[-4:]}:{layout}"
        except Exception:
            pass
        try:
            tz = run([win_exe("tzutil.exe"), "/g"], check=False, timeout=10).stdout.strip()
            if tz:
                result["win_tz"] = tz
        except JobError:
            pass
        return result


class _LockedVolume:
    """Sperrt und trennt ein Volume, damit roh darauf geschrieben werden darf."""

    FSCTL_LOCK_VOLUME = 0x00090018
    FSCTL_DISMOUNT_VOLUME = 0x00090020

    def __init__(self, path, log):
        self.path = path
        self.log = log
        self.fd = None

    def __enter__(self):
        import ctypes
        import msvcrt
        from ctypes import wintypes
        k32 = _k32()
        h = k32.CreateFileW(self.path, 0xC0000000, 0x3, None, 3, 0, None)
        if _invalid(h):
            raise JobError(T("Volume {v} kann nicht gesperrt werden.", "Cannot lock volume {v}.", v=self.path))
        ret = wintypes.DWORD()
        for code in (self.FSCTL_LOCK_VOLUME, self.FSCTL_DISMOUNT_VOLUME):
            for _ in range(20):
                if k32.DeviceIoControl(h, code, None, 0, None, 0, ctypes.byref(ret), None):
                    break
                time.sleep(0.25)
            else:
                self.log(f"DeviceIoControl 0x{code:X}: {ctypes.get_last_error()}")
        try:
            self.fd = msvcrt.open_osfhandle(h, os.O_RDWR | os.O_BINARY)
        except OSError:
            k32.CloseHandle(h)
            raise
        return self

    def __exit__(self, *exc):
        if self.fd is not None:
            os.close(self.fd)
