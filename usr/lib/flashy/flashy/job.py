"""Ablaufsteuerung eines Auftrags (Flashen, Formatieren, Sichern) – identisch für Linux und Windows."""
from __future__ import annotations

import errno
import hashlib
import lzma
import os
import re
import shutil
import signal
import stat
import tempfile
import time
import zipfile
import zlib

from . import bootcfg, bootmsg, diskimage, isoinfo, rawio, wtg
from .i18n import T, get_lang, set_lang
from .util import (FAT32_MAX_FILE, IS_WINDOWS, MiB, Cancelled, Interrupted, JobError, Progress, RateMeter,
                   device_gone_message, human_size, lies_on_drive)

LABEL_LIMITS = {"fat16": 11, "udf": 30, "fat32": 11, "exfat": 11, "ntfs": 32, "ext2": 16, "ext3": 16, "ext4": 16}


def get_platform():
    if IS_WINDOWS:
        from .platform_windows import WindowsPlatform
        return WindowsPlatform()
    from .platform_linux import LinuxPlatform
    return LinuxPlatform()


def recheck_device(platform, selected, repair=False):
    identity_fields = ("size", "path", "model", "serial")
    optical = getattr(platform, "list_optical", list)
    found = [*platform.list_devices(True), *optical()]
    if repair and hasattr(platform, "scan"):
        found += [d for d in platform.scan(True)[1] if d["problem"] == "ro"]
    for device in found:
        if device["id"] == str(selected.get("id")):
            if all(device.get(field) == selected.get(field) for field in identity_fields):
                return device
            break
    raise JobError(T("Das Laufwerk wurde entfernt oder getauscht. Bitte erneut auswählen.",
                     "The drive was removed or replaced. Please select it again."))


def sanitize_label(label: str, fs: str) -> str:
    label = "".join(c for c in str(label or "") if c.isprintable()).strip()
    if fs in ("fat32", "fat16"):
        label = label.upper()
        label = re.sub(r'[*?.,;:/\\|+=<>\[\]"]', "_", label)
        try:
            label.encode("ascii")
        except UnicodeEncodeError:
            label = label.encode("ascii", "replace").decode().replace("?", "_")
    elif fs == "ntfs":
        label = re.sub(r'[*?/\\|<>"]', "_", label)
    return label[:LABEL_LIMITS.get(fs, 11)].strip()


class Job:
    def __init__(self, opts: dict, progress: Progress, platform=None):
        self.o = opts
        self.p = progress
        self.plat = platform or get_platform()
        self.dev = opts["device"]
        self.log = progress.log
        self.mounts: list[tuple[str, str]] = []
        self.summary: dict = {"warnings": []}
        self.lang = get_lang()
        self._iso_root = None
        self._tmp_wim = None
        self._wim_extents = None
        self._copied: list[tuple[str, int, bytes]] = []

    def run(self) -> dict:
        t0 = time.time()
        o = self.o
        dev = self.dev = recheck_device(self.plat, self.dev, o.get("action") == "repair")
        if dev.get("optical") and o.get("action") != "backup":
            raise JobError(T("Auf DVDs kann Flashy nicht schreiben.", "Flashy cannot write to DVDs."))
        info = o.get("image_info") or {}
        if o.get("action") != "backup" and o.get("boot") == "image":
            errs = [p["code"] for p in info.get("problems", []) if p["level"] == "error"]
            if "incomplete" in errs:
                raise JobError(T("Das ISO-Abbild ist unvollständig (Download abgebrochen?). Bitte erneut herunterladen.",
                                 "The ISO image is incomplete (interrupted download?). Please download it again."))
            if "xp" in errs:
                raise JobError(T("Windows XP/2000/2003 wird nicht unterstützt. Unterstützt: Windows Vista, 7, 8, 10, 11.",
                                 "Windows XP/2000/2003 is not supported. Supported: Windows Vista, 7, 8, 10, 11."))
            if errs:
                raise JobError(T("Dieses Abbild kann nicht verwendet werden ({c}). Details stehen in der Startprüfung.",
                                 "This image cannot be used ({c}). See the boot check for details.", c=", ".join(errs)))
        self.log(T("Flashy – Ziel: {n} ({s}) {p}", "Flashy – target: {n} ({s}) {p}",
                   n=dev["name"], s=human_size(dev["size"]), p=dev["path"]))
        if o.get("image"):
            self.log(T("Abbild: {p}", "Image: {p}", p=o["image"]))
        self._precheck()
        self.p.check()
        try:
            self.p.set_step(T("Laufwerk wird freigegeben", "Releasing drive"), 0)
            if not dev.get("optical"):
                self.plat.release_device(dev, self.log)
            self.p.check()
            if o.get("action") != "backup" and o.get("boot") == "image":
                self._image_readable()

            if o.get("action") == "backup":
                self._backup()
            elif o.get("action") == "repair":
                self._repair()
            else:
                if o.get("badblocks"):
                    self._bad_blocks()
                if o.get("boot") == "image" and o.get("write_mode") == "wtg":
                    self._run_wtg()
                elif o.get("boot") == "image" and o.get("write_mode") == "dd":
                    self._run_dd()
                else:
                    self._run_iso_or_format()
                if o.get("eject"):
                    self.plat.eject(self._eject_target(), self.log)

            self.summary["seconds"] = round(time.time() - t0, 1)
            self.p.set_step(T("Fertig", "Done"), 100)
            return self.summary
        finally:
            self._cleanup()

    def _image_readable(self):
        try:
            with open(self.o["image"], "rb") as f:
                empty = not f.read(1)
        except OSError as e:
            raise JobError(T("Das Abbild ist nicht lesbar ({e}). Der Stick wurde nicht verändert. Liegt es auf einem "
                             "Netzlaufwerk, bitte zuerst auf diesen PC kopieren.",
                             "The image cannot be read ({e}). The drive was not changed. If it is on a network share, "
                             "please copy it to this PC first.", e=e.strerror or e)) from e
        if empty:
            raise JobError(T("Das Abbild ist leer. Der Stick wurde nicht verändert.",
                             "The image is empty. The drive was not changed."))

    def _precheck(self):
        """Alles, woran der Auftrag scheitern würde, bevor auf dem Laufwerk etwas gelöscht wird."""
        o, dev, info = self.o, self.dev, self.o.get("image_info") or {}
        if o.get("action") == "backup":
            return
        image, mode = o.get("boot") == "image", o.get("write_mode")
        if image:
            self._image_readable()
            if lies_on_drive(o["image"], dev):
                raise JobError(T("Das Abbild liegt auf dem Stick, der beschrieben werden soll, und würde dabei gelöscht. "
                                 "Bitte zuerst auf den PC kopieren.",
                                 "The image is stored on the drive that is about to be written and would be erased. "
                                 "Please copy it to the PC first."))
            need = info.get("image_size") or info.get("file_size") or 0
            if mode == "dd" and not info.get("compression"):
                need = os.path.getsize(o["image"])
            if mode != "wtg" and (not info.get("compression") or info.get("size_exact")) and need > dev["size"]:
                raise JobError(T("Abbild ({a}) ist größer als das Laufwerk ({b}).", "Image ({a}) is larger than the drive ({b}).",
                                 a=human_size(need), b=human_size(dev["size"])))
            if mode == "dd":
                return
            if not info.get("is_iso"):
                raise JobError(T("Dieses Abbild lässt sich nur 1:1 schreiben (DD-Modus).",
                                 "This image can only be written 1:1 (DD mode)."))
        wtg_mode = image and mode == "wtg"
        if o.get("action") == "repair":
            fs = "fat32" if dev["size"] <= 32 * 1024 ** 3 else "exfat"
        else:
            fs = "ntfs" if wtg_mode else o.get("fs", "fat32")
            if fs not in self.plat.supports_fs:
                raise JobError(T("Das Dateisystem {f} wird auf diesem Betriebssystem nicht unterstützt.",
                                 "The file system {f} is not supported on this operating system.", f=fs.upper()))
            if dev["size"] > MBR_MAX and o.get("scheme", "mbr") == "mbr":
                raise JobError(T("Das Laufwerk ist größer als 2 TB. Bitte als Partitionsschema GPT wählen.",
                                 "The drive is larger than 2 TB. Please choose GPT as the partition scheme."))
            if dev["size"] > MBR_MAX and fs == "fat32":
                raise JobError(T("FAT32 unterstützt maximal 2 TB.", "FAT32 supports at most 2 TB."))
        missing = getattr(self.plat, "missing_tools", lambda *_: None)(fs)
        if missing:
            raise JobError(missing)
        if not image or wtg_mode:
            return
        wim = info.get("install_wim") or {}
        big = [f["path"] for f in info.get("large_files") or [] if f["path"].lower() != str(wim.get("path")).lower()]
        if fs == "fat32" and big:
            raise JobError(_too_big_for_fat32(big[0].lstrip("/")))
        if fs == "fat32" and wim.get("size", 0) > FAT32_MAX_FILE and not getattr(self.plat, "can_split_wim", lambda: True)():
            raise JobError(_no_split())
        keep = int(o.get("persistence_mb") or 0)
        if keep < 0 or (keep and info.get("persistence") and not IS_WINDOWS
                        and dev["size"] - keep * MiB - 4 * MiB < (info.get("image_size") or 0)):
            raise JobError(T("Für die Persistenz ist auf dem Stick zu wenig Platz. Bitte einen kleineren Wert wählen.",
                             "There is not enough space on the drive for persistence. Please choose a smaller value."))

    def _eject_target(self):
        d = dict(self.dev)
        if IS_WINDOWS and getattr(self, "_parts", None):
            d["mounts"] = self._parts
        return d

    def _cleanup(self):
        self._unmount_all()
        if self._tmp_wim:
            shutil.rmtree(os.path.dirname(self._tmp_wim), ignore_errors=True)
        if hasattr(self.plat, "unhold"):
            try:
                self.plat.unhold(self.dev, self.log)
            except Exception as e:
                self.log(T("Aufräumen: {e}", "Cleanup: {e}", e=e))

    def _unmount_all(self):
        for kind, path in reversed(self.mounts):
            try:
                if kind == "iso":
                    if IS_WINDOWS:
                        self.plat.unmount_iso(path, self.log, iso=self.o.get("image"))
                    else:
                        self.plat.unmount_iso(path, self.log)
                else:
                    self.plat.unmount(path, self.log)
            except Exception as e:
                self.log(T("Aufräumen: {e}", "Cleanup: {e}", e=e))
        self.mounts.clear()

    def _backup(self):
        out = self.o["backup_path"]
        self.p.set_step(T("Laufwerk wird gesichert", "Backing up drive"), 0)
        free = shutil.disk_usage(os.path.dirname(os.path.abspath(out))).free
        if free < self.dev["size"]:
            raise JobError(T("Für die Sicherung sind {a} nötig, am Ziel sind nur {b} frei.",
                             "The backup needs {a}, but only {b} are free at the target.",
                             a=human_size(self.dev["size"]), b=human_size(free)))
        sha = rawio.read_image(self.dev["raw"], self.dev["size"], out, self.p)
        if out.lower().endswith(".vhd"):
            try:
                with open(out, "ab") as f:
                    f.write(diskimage.vhd_footer(self.dev["size"]))
                self.p.set_step(T("Prüfsumme wird berechnet", "Calculating checksum"), 100)
                sha = rawio.file_sha256(out, self.p)
            except BaseException:
                os.remove(out)
                raise
        with open(out + ".sha256", "w") as f:
            f.write(f"{sha}  {os.path.basename(out)}\n")
        uid, gid = self.o.get("uid"), self.o.get("gid")
        if uid is not None and hasattr(os, "chown"):
            for p in (out, out + ".sha256"):
                try:
                    os.chown(p, uid, gid)
                except OSError:
                    pass
        self.summary.update({"mode": "backup", "file": out, "written": self.dev["size"], "sha256": sha})
        self.log(T("Sicherung gespeichert: {p} (SHA-256 {h})", "Backup saved: {p} (SHA-256 {h})", p=out, h=sha))

    def _bad_blocks(self):
        passes = int(self.o.get("bb_passes") or 1)
        self.p.set_step(T("Prüfe auf defekte Blöcke ({n}×)", "Checking for bad blocks ({n}×)", n=passes), 0)
        self.plat.wipe(self.dev, self.log)
        bad = rawio.bad_blocks(self.dev["raw"], self.dev["size"], passes, self.p)
        if bad:
            raise JobError(T(
                "{n} defekte Bereiche gefunden (erster bei {a}). Der Stick ist defekt oder hat eine gefälschte Kapazität.",
                "{n} bad areas found (first at {a}). The drive is faulty or has a fake capacity.",
                n=len(bad), a=human_size(bad[0])))
        self.log(T("Keine defekten Blöcke gefunden.", "No bad blocks found."))
        self.summary["badblocks"] = 0

    def _repair(self):
        """Setzt einen Stick zurück, der keinen Namen, keine Partition oder eine kaputte Tabelle hat."""
        dev = self.dev
        self.p.set_step(T("Stick wird getestet", "Testing drive"), 0)
        if dev.get("problem") == "ro":
            self.plat.make_writable(dev, self.log)
        self.plat.wipe(dev, self.log)
        size = dev["size"]
        known = self.plat.known_limit(dev) if hasattr(self.plat, "known_limit") else None
        test = min(size, known or size)
        tick = lambda pct: self.p.update(pct)
        good, err = rawio.probe(dev["raw"], test, tick)
        if good < test and hasattr(self.plat, "gentle"):
            self.log(T("Test bis {g} von {s} bestanden. Rettungsversuch mit langsamem Schreiben …",
                       "Test passed up to {g} of {s}. Rescue attempt with slow writing …",
                       g=human_size(good), s=human_size(test)))
            self.p.set_step(T("Rettungsversuch: langsames Schreiben", "Rescue: slow writing"), 0)
            for flush in (True, False):
                if not self.plat.gentle(dev, self.log, flush):
                    break
                again, err = rawio.probe(dev["raw"], test, tick)
                if err:
                    self.log(repr(err))
                good = max(good, again) if again else good
                if good == test:
                    break
        if not good and not err:
            self.log(rawio.readback_report(dev["raw"]))
        if (not IS_WINDOWS and not os.path.exists(dev["path"])) or (err and err.errno in (errno.ENODEV, errno.ENXIO)):
            if good and hasattr(self.plat, "remember_limit"):
                self.plat.remember_limit(dev, good)
                raise JobError(T("Der Stick ist hinter {g} ausgestiegen, davor speichert er. Bitte abziehen, wieder "
                                 "einstecken und noch einmal reparieren: Flashy benutzt dann nur den vorderen Teil.",
                                 "The drive stopped responding after {g}; before that it stores data. Please unplug it, "
                                 "plug it in again and repair once more: Flashy will then use only the front part.",
                                 g=human_size(good)))
            raise err or JobError(rawio.fake_write_message())
        if not good:
            raise JobError(rawio.fake_write_message() + " " + T(
                "Langsames Schreiben hat Flashy auch versucht.", "Flashy also tried slow writing."))
        self.p.set_step(T("Alte Partitionsdaten werden gelöscht", "Deleting old partition data"), 5)
        rawio.zero_head_tail(dev["raw"], good, min(8 * MiB, good // 4 // MiB * MiB))
        if good < size:
            self.o["limit"] = good
            self.summary["usable"] = good
            self.log(T("Nur die ersten {g} speichern zuverlässig. Der Rest bleibt unbenutzt.",
                       "Only the first {g} store data reliably. The rest stays unused.", g=human_size(good)))
        else:
            self.log(T("Schreibtest bestanden.", "Write test passed."))
        self.plat.reread(dev, self.log)
        self.o.update({"boot": "none", "scheme": "gpt" if good > MBR_MAX else "mbr", "target": "both", "quick": True, "cluster": None,
                       "ext_label": False, "fs": "fat32" if dev["size"] <= 32 * 1024 ** 3 else "exfat",
                       "label": self.o.get("label") or "USB"})
        self._run_iso_or_format()
        self.summary["mode"] = "repair"

    def _run_dd(self):
        info = self.o["image_info"]
        dev = self.dev
        self.p.set_step(T("Partitionstabellen werden gelöscht", "Deleting partition tables"), 0)
        self.plat.wipe(dev, self.log)
        if not IS_WINDOWS:
            rawio.zero_head_tail(dev["raw"], dev["size"], 1 * MiB)
        self.p.set_step(T("Abbild wird geschrieben (DD-Modus)", "Writing image (DD mode)"), 0)
        written, sha = rawio.write_image(self.o["image"], info.get("compression"), dev["raw"], dev["size"], self.p, info)
        if not written:
            raise EOFError("empty image")
        self.summary.update({"mode": "dd", "written": written, "sha256_written": sha})
        self.log(T("{s} geschrieben.", "{s} written.", s=human_size(written)))
        if self.o.get("verify", True):
            self.p.set_step(T("Geschriebene Daten werden überprüft", "Verifying written data"), 0)
            if not rawio.verify(dev["raw"], written, sha, self.p, dev["size"]):
                raise JobError(T("Überprüfung fehlgeschlagen: Die gelesenen Daten weichen ab. Der Stick ist möglicherweise defekt.",
                                 "Verification failed: the data read back differs. The drive may be faulty."))
            self.log(T("Überprüfung erfolgreich – Daten sind identisch.", "Verification successful – data is identical."))
            self.summary["verified"] = True
        self.p.set_step(T("Laufwerk wird neu eingelesen", "Re-reading drive"), 100)
        self.plat.reread(dev, self.log)

    def _run_iso_or_format(self):
        o = self.o
        dev = self.dev
        bootable = o.get("boot") == "image"
        info = o.get("image_info") or {}
        fs = o.get("fs", "fat32")
        scheme = o.get("scheme", "mbr")
        target = o.get("target", "both")
        if fs not in self.plat.supports_fs:
            raise JobError(T("Das Dateisystem {f} wird auf diesem Betriebssystem nicht unterstützt.",
                             "The file system {f} is not supported on this operating system.", f=fs.upper()))
        label = sanitize_label(o.get("label") or info.get("label") or "FLASHY", fs)

        if not o.get("quick", True):
            self.p.set_step(T("Vollständige Formatierung: Laufwerk wird überschrieben",
                              "Full format: overwriting the drive"), 0)
            self.plat.wipe(dev, self.log)
            rawio.zero_device(dev["raw"], dev["size"], self.p)
        else:
            self.p.set_step(T("Partitionstabellen werden gelöscht", "Deleting partition tables"), 0)
            self.plat.wipe(dev, self.log)

        layout = [{"fs": fs, "name": "FLASHY"}]
        if o.get("limit"):
            layout[0]["size"] = _mib_floor(o["limit"] - 2 * MiB)
        persist_mb = int(o.get("persistence_mb") or 0)
        persist_kind = info.get("persistence") if bootable else None
        if persist_mb and persist_kind and not IS_WINDOWS:
            layout[0]["size"] = _mib_floor(dev["size"] - persist_mb * MiB - 4 * MiB)
            layout.append({"fs": "ext4", "name": "persistence"})
        elif persist_mb and persist_kind:
            self.log(T("Persistenz wird unter Windows nicht unterstützt (ext4 nötig) – übersprungen.",
                       "Persistence is not supported on Windows (needs ext4) – skipped."))
        if bootable and fs in ("ntfs", "exfat") and target in ("uefi", "both"):
            self.summary["warnings"].append("ntfs_uefi")
            self.log(T("Hinweis: Viele UEFI-PCs starten nur von FAT32. Für maximale Kompatibilität FAT32 wählen.",
                       "Note: many UEFI PCs only boot from FAT32. Choose FAT32 for maximum compatibility."))

        bios_active = bootable and scheme == "mbr" and target in ("bios", "both")
        self.p.set_step(T("Partitionen werden erstellt ({s})", "Creating partitions ({s})", s=scheme.upper()), 5)
        parts = self.plat.partition(dev, scheme, layout, bios_active, self.log)
        self._parts = parts
        main = parts[0]

        self.p.set_step(T("Formatiere {f} – „{l}“", "Formatting {f} – \"{l}\"", f=fs.upper(), l=label), 10)
        self.plat.format(main, fs, label, o.get("cluster") or None, self.log, dev=dev,
                         part_size=layout[0].get("size") or None)
        if len(layout) > 1 and layout[1]["name"] == "persistence":
            plabel = "writable" if persist_kind == "casper" else "persistence"
            self.p.set_step(T("Persistenz-Partition wird angelegt ({n} MB)", "Creating persistence partition ({n} MB)",
                              n=persist_mb), 12)
            self.plat.format(parts[1], "ext4", plabel, None, self.log)
            if persist_kind == "debian":
                pm = self.plat.mount(parts[1], self.log)
                self.mounts.append(("dst", pm))
                with open(os.path.join(pm, "persistence.conf"), "w") as f:
                    f.write("/ union\n")
                self._unmount_all()

        self.summary.update({"mode": "iso" if bootable else "format", "fs": fs, "label": label, "scheme": scheme})

        mnt = self.plat.mount(main, self.log)
        self.mounts.append(("dst", mnt))

        if bootable:
            self._copy_iso(mnt, fs, label, info)
            if target in ("uefi", "both"):
                self._ensure_uefi(mnt, info)

        if o.get("ext_label"):
            bootcfg.write_extended_label(mnt, o.get("label") or label, self.log)

        bios_msg = None
        if bootable and bios_active:
            self.p.set_step(T("BIOS-Bootcode wird installiert", "Installing BIOS boot code"), 97)
            if info.get("is_windows"):
                ok = self.plat.install_bios_windows(dev, main, mnt, self._iso_root or mnt, fs, self.log)
            else:
                ok = self.plat.install_bios_linux(dev, main, mnt, info, fs, self.log)
            self.summary["bios_boot"] = bool(ok)
            if not ok:
                bios_msg = "bios_no_loader"
        elif bootable:
            bios_msg = "bios_uefi_only"
        else:
            bios_msg = "not_bootable"

        self.p.set_step(T("Daten werden auf das Laufwerk geschrieben (Sync)", "Flushing data to the drive (sync)"), 99)
        self.plat.sync(self.log)
        self._unmount_all()

        if bios_msg:
            try:
                bootmsg.write_mbr(dev["raw"], bios_msg, self.lang)
                self.log(T("BIOS-Startmeldung geschrieben ({r}).", "BIOS boot message written ({r}).", r=bios_msg))
            except OSError as e:
                if e.errno in DEVICE_ERRNOS:
                    raise
                self.log(T("BIOS-Startmeldung konnte nicht geschrieben werden: {e}",
                           "Could not write BIOS boot message: {e}", e=e))

    def _run_wtg(self):
        """Windows To Go: entpackt Windows auf das Laufwerk, sodass es direkt davon startet."""
        o, dev, info = self.o, self.dev, self.o.get("image_info") or {}
        edition = next((e for e in info.get("editions") or [] if e["index"] == int(o.get("edition") or 0)), None)
        if not edition:
            raise JobError(T("Diese Windows-Edition gibt es im Abbild nicht.", "The image does not contain this Windows edition."))
        reason = self.plat.wtg_missing()
        if reason:
            raise JobError(reason)
        need = wtg.space_needed(edition)
        if dev["size"] < need:
            raise JobError(T("Windows To Go braucht mindestens {a}, das Laufwerk hat {b}.",
                             "Windows To Go needs at least {a}, the drive has {b}.",
                             a=human_size(need), b=human_size(dev["size"])))
        scheme = "gpt" if o.get("scheme") == "gpt" else "mbr"
        target = "uefi" if scheme == "gpt" else o.get("target", "both")
        efi, bios = target in ("uefi", "both"), target in ("bios", "both") and edition["arch"] in ("x64", "x86")

        self.p.set_step(T("ISO wird geöffnet", "Opening ISO"), 0)
        src = self.plat.mount_iso(o["image"], self.log)
        if not src:
            raise JobError(T("Die ISO lässt sich nicht einhängen.", "The ISO cannot be mounted."))
        self.mounts.append(("iso", src))
        wim = os.path.join(src, _ci_path(src, info["install_wim"]["path"].lstrip("/")))

        self.p.set_step(T("Partitionstabellen werden gelöscht", "Deleting partition tables"), 0)
        self.plat.wipe(dev, self.log)
        if not o.get("quick", True):
            self.p.set_step(T("Vollständige Formatierung: Laufwerk wird überschrieben",
                              "Full format: overwriting the drive"), 0)
            rawio.zero_device(dev["raw"], dev["size"], self.p)
        self.p.set_step(T("Partitionen werden erstellt ({s})", "Creating partitions ({s})", s=scheme.upper()), 0)
        layout = [{"fs": "fat32", "name": "BOOT", "size": wtg.BOOT_SIZE, "esp": True}, {"fs": "ntfs", "name": "Windows"}]
        boot, main = self._parts = self.plat.partition(dev, scheme, layout, bios, self.log)
        label = sanitize_label(o.get("label") or "Windows", "ntfs")
        self.p.set_step(T("Formatiere {f} – „{l}“", "Formatting {f} – \"{l}\"", f="NTFS", l=label), 0)
        self.plat.format(boot, "fat32", "BOOT", None, self.log, dev=dev, part_size=wtg.BOOT_SIZE)
        self.plat.format(main, "ntfs", label, None, self.log, dev=dev)
        self.summary.update({"mode": "wtg", "fs": "ntfs", "label": label, "scheme": scheme, "edition": edition["name"]})
        self.log(T("Edition: {n}", "Edition: {n}", n=edition["name"]))

        self.plat.apply_image(wim, edition["index"], main, self.p)
        win = self.plat.mount(main, self.log)
        self.mounts.append(("dst", win))
        if o.get("verify", True) and hasattr(self.plat, "image_files"):
            self.p.set_step(T("Kopierte Dateien werden überprüft", "Verifying copied files"), 0)
            n = wtg.verify_files(win, self.plat.image_files(wim, edition["index"]), self.p, _forget_cached)
            self.log(T("Überprüfung erfolgreich – {n} Dateien sind identisch.",
                       "Verification successful – {n} files are identical.", n=n))
            self.summary["verified"] = True

        self.p.set_step(T("Windows wird angepasst", "Adjusting Windows"), 95)
        opts = o.get("win") or {}
        if opts.get("offline_disks", True):
            self.summary["offline_disks"] = wtg.protect_internal_disks(win, self.log)
        wtg.write_unattend(win, bootcfg.autounattend({**opts, "wtg": True}, self._locale()))

        self.p.set_step(T("Startdateien werden geschrieben", "Writing boot files"), 97)
        mnt = self.plat.mount(boot, self.log)
        self.mounts.append(("dst", mnt))
        done = self.plat.wtg_boot(dev, win, mnt, edition, efi, bios, self.log)
        if efi and not done["efi"]:
            self.summary["warnings"].append("wtg_no_uefi")
        if done["bios"]:
            done["bios"] = bool(self.plat.install_bios_windows(dev, boot, mnt, src, "fat32", self.log))
        self.summary.update({"bios_boot": done["bios"] if bios else None, "uefi_boot": done["efi"]})
        if o.get("ext_label"):
            bootcfg.write_extended_label(win, o.get("label") or label, self.log)

        self.p.set_step(T("Daten werden auf das Laufwerk geschrieben (Sync)", "Flushing data to the drive (sync)"), 99)
        self.plat.sync(self.log)
        self._unmount_all()
        if not done["bios"]:
            bootmsg.write_mbr(dev["raw"], "bios_no_loader" if bios else "bios_uefi_only", self.lang)
        self.plat.wtg_finish(dev, scheme, self.log)

    def _ensure_uefi(self, dst: str, info: dict):
        """Sorgt für EFI/BOOT/BOOTX64.EFI: echter Loader (Windows 7) oder eine Erklärung beim Start."""
        efi_dir = os.path.join(dst, _ci_path(dst, "efi/boot"))
        existing = os.path.join(efi_dir, _ci_path(efi_dir, "bootx64.efi")) if os.path.isdir(efi_dir) else None
        if existing and os.path.exists(existing):
            return
        target = os.path.join(efi_dir, "BOOTX64.EFI")
        if info.get("win7_efi"):
            self.p.set_step(T("Windows 7: UEFI-Bootloader wird ergänzt", "Windows 7: adding UEFI boot loader"), 96)
            wim = os.path.join(dst, _ci_path(dst, "sources/boot.wim"))
            try:
                if self.plat.extract_bootmgfw(wim, target, self.log):
                    self.log(T("UEFI-Bootloader aus boot.wim ergänzt – Windows 7 startet jetzt auch per UEFI.",
                               "UEFI boot loader added from boot.wim – Windows 7 now also boots via UEFI."))
                    self.summary["win7_efi"] = True
                    return
            except Exception as e:
                self.log(str(e))
            self.summary["warnings"].append("win7_efi_failed")
        reason = bootmsg.efi_reason_for(info)
        if not reason:
            return
        os.makedirs(efi_dir, exist_ok=True)
        with open(target, "wb") as f:
            f.write(bootmsg.efi_app(reason, self.lang))
        self.summary["efi_message"] = reason
        self.log(T("UEFI-Startmeldung hinterlegt ({r}): Auf UEFI-PCs erklärt der Stick beim Starten das Problem.",
                   "UEFI boot message added ({r}): on UEFI PCs the drive explains the problem at boot.", r=reason))

    def _copy_iso(self, dst: str, fs: str, label: str, info: dict):
        iso = self.o["image"]
        self.p.set_step(T("ISO wird geöffnet", "Opening ISO"), 14)
        src = self.plat.mount_iso(iso, self.log)
        split_wim = None
        wim = info.get("install_wim")
        if fs == "fat32" and wim and wim["size"] > FAT32_MAX_FILE:
            split_wim = wim["path"].lstrip("/")
            if not getattr(self.plat, "can_split_wim", lambda: True)():
                raise JobError(_no_split())
        if src:
            self.mounts.append(("iso", src))
            self._iso_root = src
            self._copy_tree(src, dst, fs, split_wim)
        else:
            self._extract_builtin(iso, dst, fs, split_wim)

        if split_wim:
            self.p.set_step(T("install.wim wird für FAT32 aufgeteilt", "Splitting install.wim for FAT32"), 90)
            src_wim = (os.path.join(self._iso_root, _ci_path(self._iso_root, split_wim))
                       if self._iso_root else self._tmp_wim)
            dst_dir = os.path.join(dst, os.path.dirname(_ci_path(dst, split_wim)))
            os.makedirs(dst_dir, exist_ok=True)
            self.plat.split_wim(src_wim, dst_dir, self.log)
            if self._tmp_wim:
                shutil.rmtree(os.path.dirname(self._tmp_wim), ignore_errors=True)
                self._tmp_wim = None

        if self.o.get("verify", True):
            self._verify_files()
        self.p.set_step(T("Bootkonfiguration wird angepasst", "Adjusting boot configuration"), 95)
        if not info.get("is_windows"):
            bootcfg.patch_labels(dst, info.get("label") or "", label, self.log)
            if self.o.get("persistence_mb") and info.get("persistence") and not IS_WINDOWS:
                bootcfg.add_persistence(dst, info["persistence"], self.log)
        else:
            xml = bootcfg.autounattend(self.o.get("win") or {}, self._locale())
            if xml:
                with open(os.path.join(dst, "autounattend.xml"), "w", encoding="utf-8") as f:
                    f.write(xml)
                self.log(T("autounattend.xml mit den gewählten Windows-Anpassungen geschrieben.",
                           "autounattend.xml with the selected Windows customizations written."))
                self.summary["unattend"] = True

    def _check_space(self, dst: str, need: int):
        free = shutil.disk_usage(dst).free
        if need > free:
            raise JobError(T("Der Inhalt des Abbilds ({a}) passt nicht auf den Stick ({b} frei).",
                             "The image contents ({a}) do not fit on the drive ({b} free).",
                             a=human_size(need), b=human_size(free)))

    def _verify_files(self):
        """Liest alle kopierten Dateien vom Stick zurück und vergleicht sie mit dem Abbild."""
        self.p.set_step(T("Kopierte Dateien werden überprüft", "Verifying copied files"), 0)
        total = sum(size for _, size, _ in self._copied)
        meter = RateMeter(total)
        done = 0
        for path, _size, digest in self._copied:
            h = hashlib.blake2b(digest_size=20)
            with open(path, "rb") as f:
                _forget_cached(f)
                while True:
                    self.p.check()
                    b = f.read(4 * MiB)
                    if not b:
                        break
                    h.update(b)
                    done += len(b)
                    speed, eta = meter.add(done)
                    self.p.update(done * 100.0 / max(total, 1), speed, eta)
            if h.digest() != digest:
                raise JobError(T("Überprüfung fehlgeschlagen: {p} wurde nicht richtig geschrieben. Der Stick ist "
                                 "möglicherweise defekt.",
                                 "Verification failed: {p} was not written correctly. The drive may be faulty.",
                                 p=os.path.basename(path)))
        self.log(T("Überprüfung erfolgreich – {n} Dateien sind identisch.",
                   "Verification successful – {n} files are identical.", n=len(self._copied)))
        self.summary["verified"] = True

    def _locale(self):
        if self.o.get("locale"):
            return self.o["locale"]
        try:
            return self.plat.host_locale()
        except Exception:
            return None

    def _copy_tree(self, src: str, dst: str, fs: str, skip_rel: str | None):
        files = []
        total = 0
        extra = 0
        src_real = os.path.realpath(src)
        taken = set()

        def unreadable(e):
            raise _image_unreadable(e.filename or "") from e

        for dirpath, dirnames, filenames in os.walk(src, followlinks=False, onerror=unreadable):
            rel_dir = os.path.relpath(dirpath, src)
            for d in dirnames:
                os.makedirs(os.path.join(dst, _safe_rel(os.path.normpath(os.path.join(rel_dir, d)).replace(os.sep, "/"))), exist_ok=True)
            for fn in filenames:
                sp = os.path.join(dirpath, fn)
                rel = os.path.normpath(os.path.join(rel_dir, fn)).replace(os.sep, "/")
                if skip_rel and rel.lower() == skip_rel.lower():
                    extra = os.path.getsize(sp)
                    continue
                if os.path.islink(sp):
                    target = os.path.realpath(sp)
                    if os.path.commonpath([src_real, target]) != src_real or not os.path.isfile(target):
                        self.log(T("Übersprungen (Verknüpfung nach außen): {r}", "Skipped (link outside the ISO): {r}", r=rel))
                        continue
                try:
                    st = os.stat(sp)
                except OSError:
                    self.log(T("Übersprungen (defekter Link): {r}", "Skipped (broken link): {r}", r=rel))
                    continue
                if not stat.S_ISREG(st.st_mode):
                    self.log(T("Übersprungen (keine normale Datei): {r}", "Skipped (not a regular file): {r}", r=rel))
                    continue
                size, safe = st.st_size, _safe_rel(rel)
                if self._taken(safe, taken):
                    continue
                if fs == "fat32" and size > FAT32_MAX_FILE:
                    raise JobError(_too_big_for_fat32(rel))
                files.append((sp, os.path.join(dst, safe), size))
                total += size
        self._check_space(dst, total + extra)
        self.log(T("Kopiere {n} Dateien ({s}) …", "Copying {n} files ({s}) …", n=len(files), s=human_size(total)))
        self.p.set_step(T("Dateien werden kopiert", "Copying files"), 15)
        meter = RateMeter(total)
        done = 0
        span = 75.0 if skip_rel else 80.0
        pending = 0
        for sp, dp, size in files:
            self.p.check()
            h = hashlib.blake2b(digest_size=20)
            with open(sp, "rb") as fsrc, open(dp, "wb") as fdst:
                while True:
                    try:
                        b = fsrc.read(4 * MiB)
                    except OSError as e:
                        raise _image_unreadable(os.path.relpath(sp, src)) from e
                    if not b:
                        break
                    fdst.write(b)
                    h.update(b)
                    done += len(b)
                    pending += len(b)
                    if pending >= SYNC_EVERY:
                        _flush(fdst, everything=True)
                        pending = 0
                    speed, eta = meter.add(done)
                    self.p.update(15 + span * done / max(total, 1), speed, eta)
                    self.p.check()
                if IS_WINDOWS:
                    _flush(fdst)
            self._copied.append((dp, size, h.digest()))
        _flush_dir(dst)
        self.summary["files"] = len(files)
        self.summary["copied"] = total

    def _taken(self, rel: str, taken: set) -> bool:
        """FAT, exFAT und NTFS unterscheiden Groß- und Kleinschreibung nicht: Von „a“ und „A“ passt nur eine Datei."""
        if rel.lower() in taken:
            self.log(T("Übersprungen (Name kommt doppelt vor): {r}", "Skipped (name exists twice): {r}", r=rel))
            return True
        taken.add(rel.lower())
        return False

    def _extract_builtin(self, iso: str, dst: str, fs: str, split_rel: str | None):
        """Kopiert die Dateien direkt aus der ISO – funktioniert ohne Einhängen (z. B. Windows 7)."""
        self.log(T("ISO lässt sich nicht einhängen – verwende eingebauten Entpacker.",
                   "ISO cannot be mounted – using built-in extractor."))
        try:
            entries = isoinfo.list_files(iso)
        except (ValueError, OSError) + isoinfo.PARSE_ERRORS as e:
            raise JobError(T("Die ISO-Datei kann nicht gelesen werden: {e}", "The ISO file cannot be read: {e}", e=e)) from e
        files, total, taken = [], 0, set()
        for rel, size, is_dir, extents, is_link in entries:
            safe = _safe_rel(rel)
            if not safe or any(part in ("", ".", "..") for part in safe.split("/")):
                continue
            if is_link:
                self.log(T("Übersprungen (Verknüpfung): {r}", "Skipped (link): {r}", r=rel))
                continue
            target = os.path.join(dst, *safe.split("/"))
            if is_dir:
                os.makedirs(target, exist_ok=True)
                continue
            if split_rel and rel.lower() == split_rel.lower():
                self._wim_extents = (extents, size)
                continue
            if self._taken(safe, taken):
                continue
            if fs == "fat32" and size > FAT32_MAX_FILE:
                raise JobError(_too_big_for_fat32(rel))
            files.append((target, size, extents))
            total += size
        self._check_space(dst, total + (self._wim_extents[1] if self._wim_extents else 0))
        self.log(T("Kopiere {n} Dateien ({s}) …", "Copying {n} files ({s}) …", n=len(files), s=human_size(total)))
        self.p.set_step(T("Dateien werden kopiert", "Copying files"), 15)
        meter = RateMeter(total)
        span = 75.0 if split_rel else 80.0
        done = [0]
        cur = {"f": None, "pending": 0}
        hashed = _Hashed()

        def tick(n):
            done[0] += n
            cur["pending"] += n
            if cur["pending"] >= SYNC_EVERY and cur["f"] is not None:
                _flush(cur["f"], everything=True)
                cur["pending"] = 0
            speed, eta = meter.add(done[0])
            self.p.update(15 + span * done[0] / max(total, 1), speed, eta)
            self.p.check()

        with open(iso, "rb") as src:
            for target, size, extents in files:
                self.p.check()
                os.makedirs(os.path.dirname(target), exist_ok=True)
                with open(target, "wb") as out:
                    cur["f"] = out
                    hashed.start(out)
                    isoinfo.copy_extents(src, hashed, extents, size, tick)
                    if IS_WINDOWS:
                        _flush(out)
                    cur["f"] = None
                self._copied.append((target, size, hashed.h.digest()))
            _flush_dir(dst)
            if split_rel and self._wim_extents:
                tmp = tempfile.mkdtemp(prefix="flashy-wim-", dir=_roomy_folder(self._wim_extents[1]))
                self._tmp_wim = os.path.join(tmp, os.path.basename(split_rel))
                ext, size = self._wim_extents
                with open(self._tmp_wim, "wb") as out:
                    isoinfo.copy_extents(src, out, ext, size, lambda n: self.p.check())
        self.summary["files"] = len(files)
        self.summary["copied"] = total



MBR_MAX = 2 * 1024 ** 4


def _no_split() -> str:
    return T("Die Windows-Installationsdatei ist größer als 4 GB und kann auf diesem System nicht für FAT32 "
             "aufgeteilt werden. Lösung: NTFS als Dateisystem wählen (startet auf BIOS-PCs) oder den Stick "
             "unter Windows 8/10/11 oder Linux (mit wimlib) erstellen.",
             "The Windows install file is larger than 4 GB and cannot be split for FAT32 on this system. "
             "Solution: choose NTFS (boots on BIOS PCs) or create the drive on Windows 8/10/11 or Linux (with wimlib).")


def _too_big_for_fat32(rel: str) -> str:
    return T("Datei {r} ist größer als 4 GB und passt nicht auf FAT32. Bitte NTFS oder exFAT wählen oder den DD-Modus nutzen.",
             "File {r} is larger than 4 GB and does not fit on FAT32. Please choose NTFS or exFAT or use DD mode.", r=rel)


def _image_unreadable(name: str) -> JobError:
    return JobError(T("Das Abbild ist an einer Stelle nicht lesbar ({n}). Bitte neu herunterladen.",
                      "Part of the image cannot be read ({n}). Please download it again.", n=name))


def _safe_rel(rel: str) -> str:
    """Ersetzt Zeichen, die FAT, exFAT und NTFS in Dateinamen nicht erlauben."""
    return "/".join("".join("_" if c in '<>:"|?*\\' or ord(c) < 32 else c for c in part) for part in rel.split("/"))


def _roomy_folder(need: int) -> str:
    """Ordner für große Zwischendateien. /tmp liegt oft im Arbeitsspeicher, dann ist /var/tmp besser."""
    folders = [d for d in (tempfile.gettempdir(), "" if IS_WINDOWS else "/var/tmp") if d and os.path.isdir(d)]
    best = max(folders, key=lambda d: shutil.disk_usage(d).free)
    if shutil.disk_usage(best).free < need:
        raise JobError(T("Zum Aufteilen der Windows-Datei fehlen auf diesem PC {a} freier Platz.",
                         "Splitting the Windows file needs {a} of free space on this PC.", a=human_size(need)))
    return best


IMAGE_ERRORS = (zipfile.BadZipFile, lzma.LZMAError, zlib.error, EOFError, diskimage.ImageError)


SYNC_EVERY = 32 * MiB


def _flush(f, everything=False):
    """Schreibt die Datei auf den Stick; everything=True alle offenen Daten dieses Dateisystems.

    Viele kleine Dateien einzeln zu sichern bremst Sticks extrem aus, darum wird unter Linux gesammelt.
    """
    f.flush()
    try:
        if everything and _syncfs(f.fileno()):
            return
        os.fsync(f.fileno())
    except OSError as e:
        if e.errno in DEVICE_ERRNOS or e.errno == errno.ENOSPC:
            raise


def _syncfs(fd: int) -> bool:
    if IS_WINDOWS:
        return False
    import ctypes
    try:
        fn = ctypes.CDLL(None, use_errno=True).syncfs
    except (OSError, AttributeError):
        return False
    if fn(fd) != 0:
        no = ctypes.get_errno()
        raise OSError(no, os.strerror(no))
    return True


def _flush_dir(path: str):
    if IS_WINDOWS:
        return
    fd = os.open(path, os.O_RDONLY)
    try:
        _syncfs(fd)
    finally:
        os.close(fd)


def _forget_cached(f):
    """Beim Überprüfen vom Stick lesen, nicht aus dem Arbeitsspeicher."""
    if hasattr(os, "posix_fadvise"):
        try:
            os.posix_fadvise(f.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)
        except OSError:
            pass


class _Hashed:
    """Schreibt durch und bildet dabei die Prüfsumme."""

    def start(self, out):
        self.out = out
        self.h = hashlib.blake2b(digest_size=20)

    def write(self, b):
        self.h.update(b)
        return self.out.write(b)


DEVICE_ERRNOS = (errno.EIO, errno.ENODEV, errno.ENXIO, getattr(errno, "ENOMEDIUM", 123), getattr(errno, "ESHUTDOWN", 108))


def _mib_floor(n: int) -> int:
    return (n // MiB) * MiB


def _ci_path(root: str, rel: str) -> str:
    """Findet einen Pfad unabhängig von Groß-/Kleinschreibung (ISO9660 vs. FAT)."""
    cur = root
    out = []
    for part in rel.split("/"):
        match = part
        try:
            for e in os.listdir(cur):
                if e.lower() == part.lower():
                    match = e
                    break
        except OSError:
            pass
        out.append(match)
        cur = os.path.join(cur, match)
    return os.path.join(*out)


def interrupted_message(signum: int) -> str:
    try:
        name = signal.Signals(signum).name
    except (ValueError, AttributeError):
        name = str(signum)
    return T("Der Schreibvorgang wurde vom System beendet ({n}) – z. B. durch Abmelden, Herunterfahren oder weil der "
             "Stick nicht mehr reagierte. Bitte den Stick abziehen, wieder einstecken und erneut versuchen.",
             "The write was stopped by the system ({n}) – e.g. by logging out, shutting down or because the drive "
             "stopped responding. Please unplug the drive, plug it in again and retry.", n=name)


def _report_cancelled(emit) -> int:
    emit({"type": "done", "ok": False, "cancelled": True, "msg": T("Vorgang abgebrochen.", "Operation cancelled.")})
    return 2


def _report_damaged(emit, e) -> int:
    emit({"type": "log", "msg": repr(e)})
    emit({"type": "done", "ok": False, "msg": T(
        "Das Abbild ist beschädigt und konnte nicht vollständig gelesen werden. Bitte neu herunterladen.",
        "The image is damaged and could not be read completely. Please download it again.")})
    return 1


def run_job(opts: dict, emit, cancel_check) -> int:
    """Einstiegspunkt für Worker/Thread. Gibt Exit-Code zurück."""
    set_lang(opts.get("lang"))
    p = Progress(emit)
    p.cancel_check = cancel_check
    try:
        summary = Job(opts, p).run()
        emit({"type": "done", "ok": True, "summary": summary})
        return 0
    except Cancelled:
        return _report_cancelled(emit)
    except Interrupted as e:
        emit({"type": "done", "ok": False, "msg": interrupted_message(e.signum)})
        return 1
    except JobError as e:
        if cancel_check():
            emit({"type": "log", "msg": str(e)})
            return _report_cancelled(emit)
        emit({"type": "done", "ok": False, "msg": str(e)})
        return 1
    except IMAGE_ERRORS as e:
        return _report_damaged(emit, e)
    except OSError as e:
        if e.errno is None:
            return _report_damaged(emit, e)
        emit({"type": "log", "msg": repr(e)})
        full = {errno.ENOSPC: T("Der Platz auf dem Ziel reicht nicht aus.", "There is not enough space on the target."),
                errno.EFBIG: T("Die Datei ist für das Dateisystem am Ziel zu groß. FAT32 kann höchstens 4 GB je Datei. "
                               "Bitte einen anderen Ordner wählen.",
                               "The file is too large for the file system at the target. FAT32 allows at most 4 GB per file. "
                               "Please choose another folder.")}.get(e.errno)
        if full:
            emit({"type": "done", "ok": False, "msg": full})
            return 1
        if e.errno in DEVICE_ERRNOS:
            emit({"type": "done", "ok": False, "msg": device_gone_message(e.strerror or "")})
            return 1
        emit({"type": "done", "ok": False, "msg": T(
            "Lese- oder Schreibfehler ({e}). Wurde der Stick abgezogen? Bitte erneut einstecken und nochmal versuchen.",
            "Read or write error ({e}). Was the drive unplugged? Please plug it in again and retry.",
            e=e.strerror or e)})
        return 1
    except Exception as e:
        if type(e).__name__ == "ZstdError":
            return _report_damaged(emit, e)
        import traceback
        emit({"type": "log", "msg": traceback.format_exc()})
        emit({"type": "done", "ok": False, "msg": T("Unerwarteter Fehler: {e}", "Unexpected error: {e}", e=e)})
        return 1
