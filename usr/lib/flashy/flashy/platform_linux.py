"""Linux-Implementierung: lsblk, parted, mkfs.*, mount, wimlib, grub/syslinux."""
from __future__ import annotations

import glob
import json
import os
import re
import shutil
import subprocess
import tempfile
import time

from .i18n import T
from .util import JobError, MiB, RateMeter, host_cmd, host_file, install_hint, run, stream, which

FS_PARTED = {"fat16": "fat16", "udf": "ntfs", "fat32": "fat32", "ntfs": "ntfs", "exfat": "ntfs", "ext2": "ext2", "ext3": "ext3", "ext4": "ext4"}


class LinuxPlatform:
    name = "linux"

    @property
    def supports_fs(self):
        return ("fat32", "ntfs", "exfat", "ext2", "ext3", "ext4", "fat16") + (("udf",) if which("mkudffs") else ())

    def list_devices(self, show_hdd: bool = False) -> list[dict]:
        return self.scan(show_hdd)[0]

    def scan(self, show_hdd: bool = False) -> tuple[list[dict], list[dict]]:
        """(nutzbare Laufwerke, Laufwerke mit Problem). Problem ist „ro“ (schreibgeschützt)
        oder „empty“ (meldet keine Größe: leerer Kartenleser oder defekter Stick)."""
        cols = "NAME,SIZE,MODEL,VENDOR,SERIAL,TRAN,RM,HOTPLUG,TYPE,MOUNTPOINT,LABEL,RO,ROTA,FSTYPE"
        try:
            out = run(["lsblk", "-a", "-J", "-b", "-p", "-o", cols], check=True).stdout
            data = json.loads(out).get("blockdevices", [])
        except Exception:
            return [], []
        system = self._system_disks(data)
        devices, damaged = [], []
        for d in data:
            path = d.get("name") or ""
            base = os.path.basename(path)
            if d.get("type") != "disk" or not path.startswith("/dev/"):
                continue
            if path in system or re.match(r"(loop|zram|sr|ram|nbd|md|dm-|fd\d)", base):
                continue
            if re.search(r"(boot\d+|rpmb)$", base) or _is_internal_emmc(base):
                continue
            size = int(d.get("size") or 0)
            problem = "empty" if size <= 0 else "ro" if _truthy(d.get("ro")) else None
            tran = (d.get("tran") or "").lower()
            is_usb = tran == "usb"
            is_card = tran in ("mmc", "sdio") or base.startswith("mmcblk")
            hot = _truthy(d.get("rm")) or _truthy(d.get("hotplug"))
            if not (is_usb or is_card or hot):
                continue
            looks_hdd = is_usb and not _truthy(d.get("rm")) and (_truthy(d.get("rota")) or size > 512 * 1024 ** 3)
            if looks_hdd and not show_hdd:
                continue
            children = d.get("children") or []
            vendor = (d.get("vendor") or "").strip()
            model = (d.get("model") or "").strip().replace("_", " ")
            entry = {
                "id": path,
                "path": path,
                "raw": path,
                "size": size,
                "vendor": vendor,
                "model": model,
                "serial": (d.get("serial") or "").strip(),
                "name": " ".join(x for x in (vendor, model) if x) or base,
                "labels": [c.get("label") for c in children if c.get("label")],
                "mounts": [c.get("mountpoint") for c in children if c.get("mountpoint")],
                "bus": "USB" if is_usb else ("SD/MMC" if is_card else (tran.upper() or "Wechselmedium")),
                "removable": _truthy(d.get("rm")),
                "hdd": looks_hdd,
                "partitions": len(children),
                "parts": [{"size": int(c.get("size") or 0), "label": c.get("label") or "",
                           "fs": {"vfat": "FAT", "crypto_LUKS": "LUKS"}.get(c.get("fstype"), c.get("fstype") or "")}
                          for c in children],
            }
            if problem:
                damaged.append({**entry, "problem": problem})
            else:
                devices.append(entry)
        return devices, damaged

    def missing_tools(self, fs: str) -> str | None:
        """Fehlt ein Programm zum Partitionieren oder Formatieren? Wird vor dem Löschen gefragt."""
        if not (which("sfdisk") or which("parted")):
            return T("'sfdisk' fehlt. Installieren mit: {c}", "'sfdisk' is missing. Install it with: {c}", c=install_hint("part"))
        if fs == "ntfs" and not (which("mkfs.ntfs") or which("mkntfs")):
            return T("NTFS-Werkzeuge fehlen. Installieren mit: {c}", "NTFS tools are missing. Install them with: {c}", c=install_hint("ntfs"))
        if fs == "exfat" and not (which("mkfs.exfat") or which("mkexfatfs")):
            return T("exFAT-Werkzeuge fehlen. Installieren mit: {c}", "exFAT tools are missing. Install them with: {c}", c=install_hint("exfat"))
        if fs in ("ext2", "ext3", "ext4") and not which(f"mkfs.{fs}"):
            return T("mkfs.{fs} fehlt. Installieren mit: {c}", "mkfs.{fs} is missing. Install it with: {c}", fs=fs, c=install_hint("ext"))
        if fs == "fat16" and not (which("mkfs.vfat") or which("mkfs.fat")):
            return T("Es fehlt: dosfstools", "Missing: dosfstools")
        return None

    def make_writable(self, dev: dict, log):
        """Hebt einen Schreibschutz auf, den nur das System gesetzt hat."""
        run(["blockdev", "--setrw", dev["path"]], check=False, log=log)
        if run(["blockdev", "--getro", dev["path"]], check=False).stdout.strip() == "1":
            raise JobError(T("Der Stick ist schreibgeschützt. Bitte den kleinen Schalter am Stick oder an der Karte prüfen. "
                             "Gibt es keinen, hat sich der Speicher selbst gesperrt und ist verbraucht.",
                             "The drive is write-protected. Please check the small switch on the drive or card. "
                             "If there is none, the memory has locked itself and is worn out."))

    def gentle(self, dev: dict, log, flush: bool = True) -> bool:
        """Rettungsmodus: USB-Verbindung zurücksetzen, winzige Häppchen, Zwischenspeicher ausdrücklich leeren.

        Manche Sticks kennen das Leeren nicht und melden dabei einen Fehler: dann flush=False.
        Gilt bis zum Abziehen. Gibt False zurück, wenn der Stick nicht mehr antwortet.
        """
        name = os.path.basename(dev["path"])
        base = f"/sys/block/{name}"
        node = os.path.realpath(f"{base}/device")
        while len(node) > 5 and not os.path.exists(f"{node}/idVendor"):
            node = os.path.dirname(node)
        try:
            import fcntl
            with open(f"{node}/busnum") as b, open(f"{node}/devnum") as d:
                usb = f"/dev/bus/usb/{int(b.read()):03d}/{int(d.read()):03d}"
            fd = os.open(usb, os.O_WRONLY)
            try:
                fcntl.ioctl(fd, 0x5514, 0)
            finally:
                os.close(fd)
            log(T("USB-Verbindung zurückgesetzt.", "USB connection reset."))
        except (OSError, ValueError) as e:
            log(f"USB reset: {e}")
        time.sleep(2)
        settings = [(f"{base}/queue/max_sectors_kb", "4")]
        settings += [(p, "temporary write " + ("back" if flush else "through")) for p in glob.glob(f"{base}/device/scsi_disk/*/cache_type")]
        for path, value in settings:
            try:
                with open(path, "w") as f:
                    f.write(value)
            except OSError as e:
                log(f"{path}: {e}")
        try:
            with open(f"{base}/size") as f:
                return int(f.read()) > 0
        except (OSError, ValueError):
            return False

    LIMITS = "/run/flashy-limits.json"

    @staticmethod
    def _limit_key(dev: dict) -> str:
        return "|".join(str(dev.get(k)) for k in ("model", "serial", "size"))

    def _limits(self) -> dict:
        try:
            with open(self.LIMITS, encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def known_limit(self, dev: dict):
        n = self._limits().get(self._limit_key(dev))
        return n if isinstance(n, int) and n > 0 else None

    def remember_limit(self, dev: dict, size: int):
        data = {**self._limits(), self._limit_key(dev): size}
        with open(self.LIMITS, "w", encoding="utf-8") as f:
            json.dump(data, f)

    def list_optical(self) -> list[dict]:
        """Eingelegte CDs, DVDs und Blu-rays – nur zum Auslesen als ISO."""
        try:
            out = run(["lsblk", "-J", "-b", "-p", "-d", "-o", "NAME,SIZE,TYPE,VENDOR,MODEL,SERIAL,LABEL,FSTYPE"]).stdout
            data = json.loads(out).get("blockdevices", [])
        except Exception:
            return []
        return [{"id": d["name"], "path": d["name"], "raw": d["name"], "size": int(d["size"]), "bus": "DVD",
                 "model": (d.get("model") or "").strip(), "serial": (d.get("serial") or "").strip(),
                 "name": (d.get("model") or "DVD").strip(), "labels": [d["label"]] if d.get("label") else [],
                 "mounts": [], "optical": True}
                for d in data if d.get("type") == "rom" and d.get("fstype") and int(d.get("size") or 0) > 0]

    @staticmethod
    def _system_disks(data) -> set[str]:
        critical = {"/", "/boot", "/boot/efi", "/efi", "/usr", "/home", "/var", "[SWAP]",
                    "/cdrom", "/run/live/medium", "/lib/live/mount/medium", "/run/initramfs/live",
                    "/run/archiso/bootmnt", "/run/rootfsbase", "/isodevice", "/run/miso/bootmnt",
                    "/sysroot", "/var/home", "/nix", "/nix/store", "/boot/firmware", "/run/initramfs/isoscan"}
        result = set()
        used = {src for src, mp in mount_table() if mp in critical} | swap_devices()

        def walk(node, top):
            if (node.get("mountpoint") or "") in critical or node.get("name") in used:
                result.add(top)
            for c in node.get("children") or []:
                walk(c, top)

        for d in data:
            walk(d, d.get("name") or "")
        return result

    HOLD_DIR = "/run/udev/rules.d"

    def _hold_rule(self, dev: dict) -> str:
        return os.path.join(self.HOLD_DIR, f"90-flashy-{os.path.basename(dev['path'])}.rules")

    def hold(self, dev: dict, log):
        """Während des Schreibens: Desktop soll die neuen Partitionen nicht automatisch einhängen
        (sonst greifen Dateimanager und Flashy gleichzeitig auf den Stick zu)."""
        base = os.path.basename(dev["path"])
        if not base.replace("-", "").replace("_", "").isalnum() or not which("udevadm"):
            return
        try:
            os.makedirs(self.HOLD_DIR, exist_ok=True)
            with open(self._hold_rule(dev), "w") as f:
                f.write(f'SUBSYSTEM=="block", KERNEL=="{base}*", ENV{{UDISKS_IGNORE}}="1", ENV{{UDISKS_AUTO}}="0"\n')
            run(["udevadm", "control", "--reload"], check=False)
            run(["udevadm", "trigger", "--action=change", "--subsystem-match=block", f"--sysname-match={base}*"], check=False)
        except OSError as e:
            log(T("Automatisches Einhängen konnte nicht pausiert werden: {e}", "Could not pause automount: {e}", e=e))

    def unhold(self, dev: dict, log):
        try:
            os.remove(self._hold_rule(dev))
        except OSError:
            return
        base = os.path.basename(dev["path"])
        for cmd in (["control", "--reload"], ["settle", "--timeout=10"],
                    ["trigger", "--action=change", "--subsystem-match=block", f"--sysname-match={base}*"],
                    ["settle", "--timeout=10"]):
            run(["udevadm", *cmd], check=False)
        for _ in range(12):
            rows = run(["lsblk", "-nrpo", "TYPE,FSTYPE", dev["path"]], check=False).stdout.splitlines()
            parts = [r.split() for r in rows if r.startswith("part")]
            if parts and all(len(p) == 2 for p in parts):
                break
            time.sleep(0.25)

    def release_device(self, dev: dict, log):
        """Hängt alle Partitionen des Laufwerks aus und deaktiviert Swap."""
        self.hold(dev, log)
        rows = [ln.split() for ln in run(["lsblk", "-lnp", "-o", "NAME,TYPE", dev["path"]], check=False).stdout.splitlines()]
        rows = [r for r in rows if len(r) == 2]
        names = {r[0] for r in rows}
        for p in swap_devices() & names:
            run(["swapoff", p], check=False, log=log)
        stuck = []
        for src, mp in reversed(mount_table()):
            if src not in names:
                continue
            for attempt in range(3):
                if run(["umount", mp], check=False, log=log).returncode == 0:
                    break
                time.sleep(0.5)
            else:
                stuck.append(mp)
        if stuck:
            raise JobError(T("Der Stick wird noch benutzt ({m}). Bitte offene Dateien, Ordner und Terminals darauf "
                             "schließen und erneut versuchen.",
                             "The drive is still in use ({m}). Please close open files, folders and terminals on it "
                             "and try again.", m=", ".join(stuck)))
        for name, kind in reversed(rows):
            if kind in ("crypt", "lvm") and which("dmsetup"):
                run(["dmsetup", "remove", name], check=False, log=log)

    def wipe(self, dev: dict, log):
        if which("wipefs"):
            run(["wipefs", "-a", "-f", dev["path"]], check=False, log=log)

    def reread(self, dev: dict, log):
        if not os.path.exists(dev["path"]):
            from .util import device_gone_message
            raise JobError(device_gone_message(dev["path"]))
        for cmd in (["blockdev", "--rereadpt", dev["path"]], ["partprobe", dev["path"]], ["udevadm", "settle"]):
            if which(cmd[0]):
                run(cmd, check=False, log=log)
        time.sleep(1)

    def partition(self, dev: dict, scheme: str, layout: list[dict], bios_active: bool, log) -> list[str]:
        path = dev["path"]
        if which("udevadm"):
            run(["udevadm", "settle", "--timeout=10"], check=False)
        if which("sfdisk"):
            run(["sfdisk", "--wipe", "always", "--wipe-partitions", "always", path],
                input_text=sfdisk_script(dev["size"], scheme, layout, bios_active), log=log)
        elif which("parted"):
            self._partition_parted(dev, scheme, layout, bios_active, log)
        else:
            raise JobError(T("'sfdisk' fehlt. Installieren mit: {c}", "'sfdisk' is missing. Install it with: {c}",
                             c=install_hint("part")))
        self.reread(dev, log)
        parts = [self.part_path(path, i + 1) for i in range(len(layout))]
        for p in parts:
            for _ in range(40):
                if os.path.exists(p):
                    break
                time.sleep(0.25)
            else:
                from . import rawio
                if rawio.swallows_writes(path):
                    raise JobError(rawio.fake_write_message())
                raise JobError(T("Partition {p} ist nicht erschienen.", "Partition {p} did not appear.", p=p))
        return parts

    def _partition_parted(self, dev: dict, scheme: str, layout: list[dict], bios_active: bool, log):
        path = dev["path"]
        run(["parted", "-s", path, "mklabel", "gpt" if scheme == "gpt" else "msdos"], log=log)
        start = 1 * MiB
        total = dev["size"]
        end_limit = total - (1 * MiB if scheme == "gpt" else 0)
        for i, part in enumerate(layout):
            size = part.get("size")
            end = end_limit if not size else start + size
            end = min(end, end_limit)
            fs_type = FS_PARTED.get(part["fs"], "fat32")
            name = ["primary"] if scheme == "mbr" else [part.get("name", f"part{i + 1}")]
            run(["parted", "-s", "-a", "optimal", path, "unit", "B", "mkpart", *name, fs_type,
                 f"{start}B", f"{end - 1}B"], log=log)
            num = str(i + 1)
            if scheme == "mbr":
                if part["fs"] in ("ntfs", "exfat"):
                    run(["parted", "-s", path, "set", num, "lba", "off"], check=False)
                if i == 0 and bios_active:
                    run(["parted", "-s", path, "set", num, "boot", "on"], log=log)
            else:
                if part.get("esp"):
                    run(["parted", "-s", path, "set", num, "esp", "on"], check=False, log=log)
                elif part["fs"] in ("fat32", "ntfs", "exfat"):
                    run(["parted", "-s", path, "set", num, "msftdata", "on"], check=False, log=log)
            start = end

    @staticmethod
    def part_path(disk: str, n: int) -> str:
        return f"{disk}p{n}" if disk[-1].isdigit() else f"{disk}{n}"

    @staticmethod
    def part_offset(part: str) -> int:
        name = os.path.basename(os.path.realpath(part))
        with open(f"/sys/class/block/{name}/start") as f:
            return int(f.read()) * 512

    @staticmethod
    def part_size(part: str) -> int:
        name = os.path.basename(os.path.realpath(part))
        with open(f"/sys/class/block/{name}/size") as f:
            return int(f.read()) * 512

    def format(self, part: str, fs: str, label: str, cluster: int | None, log, dev=None, part_size=None):
        if fs == "udf":
            run([which("mkudffs") or "mkudffs", "--utf8", "--media-type=hd", "--blocksize=512",
                 f"--label={label or 'USB'}", part], log=log)
        elif fs == "fat16":
            tool = which("mkfs.vfat") or which("mkfs.fat")
            if not tool:
                raise JobError(T("Es fehlt: dosfstools", "Missing: dosfstools"))
            run([tool, "-F", "16", "-I", "-n", label or "USB", *(["-s", str(cluster // 512)] if cluster else []), part], log=log)
        elif fs == "fat32":
            if which("mkfs.vfat") or which("mkfs.fat"):
                cmd = [which("mkfs.vfat") or which("mkfs.fat"), "-F", "32", "-I"]
                if label:
                    cmd += ["-n", label]
                if cluster:
                    cmd += ["-s", str(max(1, cluster // 512))]
                run(cmd + [part], log=log)
            else:
                from . import fat32
                log(T("mkfs.vfat fehlt – verwende eingebauten FAT32-Formatierer.", "mkfs.vfat missing – using built-in FAT32 formatter."))
                fat32.format_fat32(dev["path"], self.part_offset(part), part_size or self.part_size(part),
                                   label, cluster, log)
        elif fs == "ntfs":
            tool = which("mkfs.ntfs") or which("mkntfs")
            if not tool:
                raise JobError(T("NTFS-Werkzeuge fehlen. Installieren mit: {c}", "NTFS tools are missing. Install them with: {c}", c=install_hint("ntfs")))
            cmd = [tool, "-Q", "-F"]
            if label:
                cmd += ["-L", label]
            if cluster:
                cmd += ["-c", str(cluster)]
            run(cmd + [part], log=log)
        elif fs == "exfat":
            tool = which("mkfs.exfat") or which("mkexfatfs")
            if not tool:
                raise JobError(T("exFAT-Werkzeuge fehlen. Installieren mit: {c}", "exFAT tools are missing. Install them with: {c}", c=install_hint("exfat")))
            ver = run([tool, "-V"], check=False)
            progs = "exfatprogs" in ((ver.stdout or "") + (ver.stderr or "")).lower()
            cmd = [tool]
            if progs:
                if label:
                    cmd += ["-L", label]
                if cluster:
                    cmd += ["-c", str(cluster)]
            else:
                if label:
                    cmd += ["-n", label]
                if cluster:
                    cmd += ["-s", str(max(1, cluster // 512))]
            run(cmd + [part], log=log)
        elif fs in ("ext2", "ext3", "ext4"):
            tool = which(f"mkfs.{fs}")
            if not tool:
                raise JobError(T("mkfs.{fs} fehlt. Installieren mit: {c}", "mkfs.{fs} is missing. Install it with: {c}", fs=fs, c=install_hint("ext")))
            cmd = [tool, "-F", "-q"]
            if label:
                cmd += ["-L", label[:16]]
            if cluster in (1024, 2048, 4096):
                cmd += ["-b", str(cluster)]
            run(cmd + [part], log=log)
        else:
            raise JobError(T("Dateisystem {fs} wird unter Linux nicht unterstützt.", "File system {fs} is not supported on Linux.", fs=fs))

    def mount(self, part: str, log, readonly=False) -> str:
        mnt = tempfile.mkdtemp(prefix="flashy-dst-")
        opts = "nosuid,nodev" + (",ro" if readonly else "")
        r = run(["mount", "-o", opts, part, mnt], check=False, log=log)
        if r.returncode != 0:
            r = run(["mount", "-t", "ntfs-3g", "-o", opts, part, mnt], check=False, log=log)
            if r.returncode != 0:
                os.rmdir(mnt)
                raise JobError(T("Partition {part} konnte nicht eingehängt werden.", "Could not mount partition {part}.", part=part))
        return mnt

    def unmount(self, mnt: str, log):
        run(["sync"], check=False)
        if not os.path.ismount(mnt):
            try:
                os.rmdir(mnt)
            except OSError:
                pass
            return
        for _ in range(5):
            if run(["umount", mnt], check=False, log=log).returncode == 0:
                break
            time.sleep(1)
        else:
            run(["umount", "-l", mnt], check=False, log=log)
        try:
            os.rmdir(mnt)
        except OSError:
            pass

    def mount_iso(self, iso: str, log) -> str | None:
        mnt = tempfile.mkdtemp(prefix="flashy-iso-")
        r = run(["mount", "-o", "loop,ro,nosuid,nodev,noexec", iso, mnt], check=False, log=log)
        if r.returncode != 0:
            r = run(["mount", "-t", "udf", "-o", "loop,ro,nosuid,nodev,noexec", iso, mnt], check=False, log=log)
        if r.returncode != 0:
            os.rmdir(mnt)
            return None
        return mnt

    def unmount_iso(self, mnt: str, log):
        self.unmount(mnt, log)

    def can_split_wim(self) -> bool:
        return bool(which("wimlib-imagex") or which("wimsplit"))

    def split_wim(self, src: str, dst_dir: str, log, part_mb: int = 3800):
        tool = which("wimlib-imagex") or which("wimsplit")
        if not tool:
            raise JobError(T("install.wim > 4 GB: 'wimlib-imagex' fehlt (Paket wimtools bzw. wimlib). "
                             "Alternativ NTFS als Dateisystem wählen.",
                             "install.wim > 4 GB: 'wimlib-imagex' is missing (package wimtools or wimlib). "
                             "Alternatively choose NTFS as file system.") + f"\n{install_hint('wim')}")
        if tool.endswith("wimsplit"):
            run([tool, src, os.path.join(dst_dir, "install.swm"), str(part_mb)], log=log)
        else:
            run([tool, "split", src, os.path.join(dst_dir, "install.swm"), str(part_mb)], log=log)

    def wtg_missing(self) -> str | None:
        """Was für Windows To Go noch fehlt, sonst None."""
        for tools, what in ((("wimlib-imagex",), "wim"), (("mkfs.ntfs", "mkntfs"), "ntfs")):
            if not any(which(t) for t in tools):
                return T("Für Windows To Go fehlt {t}. Installieren mit: {c}", "Windows To Go needs {t}. Install it with: {c}",
                         t=tools[0], c=install_hint(what))
        return None

    def apply_image(self, wim: str, index: int, part: str, progress):
        """Entpackt Windows direkt in das NTFS-Dateisystem, mit Rechten, Kurznamen und festen Links."""
        steps = {"Creating files": T("Ordner und Dateien werden angelegt", "Creating folders and files"),
                 "Extracting file data": T("Windows wird entpackt", "Extracting Windows"),
                 "Applying metadata": T("Dateirechte werden gesetzt", "Setting file permissions")}
        progress.set_step(steps["Creating files"], 0)
        fd = os.open(part, os.O_RDONLY)
        state = {"step": "Creating files", "sync": time.time(), "meter": None}

        def on_line(line):
            m = re.match(r"([A-Z][a-z]+ [a-z ]+?)(?: to files)?: (\d+)(?: (\w+))? of (\d+)(?: \w+)? \((\d+)%\)", line)
            if not m or m[1] not in steps:
                return False
            if m[1] != state["step"]:
                state["step"] = m[1]
                progress.set_step(steps[m[1]], 0)
            speed = eta = None
            unit = {"MiB": MiB, "GiB": 1024 * MiB}.get(m[3])
            if unit:
                state["meter"] = state["meter"] or RateMeter(int(m[4]) * unit)
                speed, eta = state["meter"].add(int(m[2]) * unit)
            progress.update(int(m[5]), speed, eta)
            if time.time() - state["sync"] > 2:
                os.fsync(fd)
                state["sync"] = time.time()
            return True

        try:
            stream([which("wimlib-imagex"), "apply", wim, str(index), part], on_line, check_cancel=progress.check, log=progress.log)
            progress.set_step(T("Daten werden auf das Laufwerk geschrieben (Sync)", "Flushing data to the drive (sync)"), 99)
            os.fsync(fd)
        finally:
            os.close(fd)
        if which("blockdev"):
            run(["blockdev", "--flushbufs", part], check=False)

    def image_files(self, wim: str, index: int) -> list:
        from . import wtg
        with subprocess.Popen(host_cmd([which("wimlib-imagex"), "dir", wim, str(index), "--detailed"]),
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, encoding="utf-8", errors="surrogateescape") as p:
            files = list(wtg.parse_listing(p.stdout))
        if p.returncode or not files:
            raise JobError(T("Die Dateiliste des Windows-Abbilds ist nicht lesbar.", "Cannot read the file list of the Windows image."))
        return files

    def wtg_boot(self, dev: dict, win: str, boot: str, edition: dict, efi: bool, bios: bool, log) -> dict:
        from . import wtg
        with open(dev["raw"], "rb") as f:
            def read(off, n):
                f.seek(off)
                return f.read(n)
            disk = wtg.read_disk(read)
        return wtg.write_boot_files(win, boot, disk, edition, efi, bios, log)

    def wtg_finish(self, dev: dict, scheme: str, log):
        self.reread(dev, log)

    def extract_bootmgfw(self, wim: str, out_file: str, log) -> bool:
        """Windows 7: UEFI-Loader aus boot.wim holen (Index 1)."""
        tmp = tempfile.mkdtemp(prefix="flashy-efi-")
        try:
            tool = which("wimlib-imagex") or which("wimextract")
            inner = "/Windows/Boot/EFI/bootmgfw.efi"
            if tool:
                args = ([tool, "extract", wim, "1", inner] if tool.endswith("imagex") else [tool, wim, "1", inner])
                run(args + [f"--dest-dir={tmp}", "--no-acls"], check=False, log=log)
            src = os.path.join(tmp, "bootmgfw.efi")
            if not os.path.exists(src):
                seven = which("7z") or which("7zz") or which("7za")
                if seven:
                    run([seven, "e", "-y", f"-o{tmp}", wim, "1/Windows/Boot/EFI/bootmgfw.efi"], check=False, log=log)
            if os.path.exists(src) and os.path.getsize(src) > 0:
                os.makedirs(os.path.dirname(out_file), exist_ok=True)
                shutil.copyfile(src, out_file)
                return True
            return False
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def install_bios_windows(self, dev: dict, part: str, mnt: str, iso_root: str, fs: str, log):
        grub = which("grub-install") or which("grub2-install")
        if not grub or not _grub_has_pc(grub):
            log(T("Hinweis: GRUB (i386-pc) nicht gefunden – BIOS-Start nicht eingerichtet, UEFI funktioniert.", "Note: GRUB (i386-pc) not found – BIOS boot not set up, UEFI works."))
            return False
        prefix = "grub2" if grub.endswith("grub2-install") else "grub"
        if run([grub, "--target=i386-pc", "--force", "--removable", f"--boot-directory={mnt}/boot", dev["path"]],
               check=False, log=log).returncode != 0:
            log(T("GRUB ließ sich nicht einrichten – BIOS-Start geht nicht, UEFI funktioniert.",
                  "GRUB could not be set up – BIOS boot is not available, UEFI works."))
            return False
        cfg_dir = os.path.join(mnt, "boot", prefix)
        os.makedirs(cfg_dir, exist_ok=True)
        with open(os.path.join(cfg_dir, "grub.cfg"), "w") as f:
            f.write(
                "# Flashy – startet den Windows Boot Manager im BIOS-Modus\n"
                "insmod part_msdos\ninsmod fat\ninsmod ntfs\ninsmod exfat\ninsmod ntldr\n"
                "set timeout=0\nif [ ! -f /bootmgr ]; then search --no-floppy --file --set=root /bootmgr; fi\n"
                "ntldr /bootmgr\nboot\n"
            )
        return True

    def install_bios_linux(self, dev: dict, part: str, mnt: str, info: dict, fs: str, log) -> bool:
        grub = which("grub-install") or which("grub2-install")
        has_grub_cfg = os.path.exists(os.path.join(mnt, "boot", "grub", "grub.cfg"))
        if grub and _grub_has_pc(grub) and has_grub_cfg:
            r = run([grub, "--target=i386-pc", "--force", "--removable", "--no-floppy",
                     f"--boot-directory={mnt}/boot", dev["path"]], check=False, log=log)
            if r.returncode == 0:
                if grub.endswith("grub2-install") and not os.path.exists(os.path.join(mnt, "boot", "grub2", "grub.cfg")):
                    os.makedirs(os.path.join(mnt, "boot", "grub2"), exist_ok=True)
                    with open(os.path.join(mnt, "boot", "grub2", "grub.cfg"), "w") as f:
                        f.write("configfile /boot/grub/grub.cfg\n")
                return True
        if info.get("syslinux") and fs == "fat32" and which("syslinux"):
            cfg = None
            for cand in ("isolinux/isolinux.cfg", "boot/isolinux/isolinux.cfg", "syslinux/syslinux.cfg",
                         "boot/syslinux/syslinux.cfg", "isolinux.cfg"):
                p = os.path.join(mnt, cand)
                if os.path.exists(p):
                    cfg = p
                    break
            if cfg:
                cfg_dir = os.path.dirname(cfg)
                rel = "/" + os.path.relpath(cfg_dir, mnt).replace(os.sep, "/")
                if rel == "/.":
                    rel = "/"
                syslinux_cfg = os.path.join(cfg_dir, "syslinux.cfg")
                if not os.path.exists(syslinux_cfg):
                    shutil.copyfile(cfg, syslinux_cfg)
                self.unmount(mnt, log)
                r = run(["syslinux", "--install", "--directory", rel, part], check=False, log=log)
                mbr = _find_file(["/usr/lib/syslinux/mbr/mbr.bin", "/usr/share/syslinux/mbr.bin",
                                  "/usr/lib/syslinux/bios/mbr.bin", "/usr/lib/SYSLINUX/mbr.bin"])
                if r.returncode == 0 and mbr:
                    with open(mbr, "rb") as fsrc, open(dev["path"], "r+b") as fdst:
                        fdst.write(fsrc.read()[:440])
                    log(T("Syslinux installiert.", "Syslinux installed."))
                    return True
        log(T("Hinweis: BIOS-Start im ISO-Modus nicht eingerichtet (UEFI funktioniert). "
              "Für ältere BIOS-PCs den DD-Modus verwenden.",
              "Note: BIOS boot not set up in ISO mode (UEFI works). Use DD mode for older BIOS PCs."))
        return False

    def sync(self, log):
        run(["sync"], check=False, log=log)

    def eject(self, dev: dict, log):
        if which("eject"):
            run(["eject", dev["path"]], check=False, log=log)

    def host_locale(self) -> dict:
        lang = (os.environ.get("LC_ALL") or os.environ.get("LANG") or "en_US.UTF-8").split(".")[0]
        if not re.fullmatch(r"[a-z]{2,3}_[A-Z]{2}", lang) or lang in ("en_DE", "en_DK", "en_SE", "en_IL", "en_SC"):
            lang = "en_US"
        tz = ""
        try:
            tz = os.path.realpath("/etc/localtime").split("zoneinfo/")[-1]
        except OSError:
            pass
        return {"locale": lang.replace("_", "-"), "iana_tz": tz}


def mount_table() -> list[tuple[str, str]]:
    """[(Gerät, Einhängepunkt)] aus der Einhängeliste des Kernels, in der Reihenfolge des Einhängens."""
    try:
        txt = host_file("/proc/self/mountinfo")
    except OSError:
        return []
    rows = []
    for line in txt.splitlines():
        left, sep, right = line.partition(" - ")
        lf, rf = left.split(), right.split()
        if not sep or len(lf) < 5 or len(rf) < 2 or not rf[1].startswith("/dev/"):
            continue
        mp = re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), lf[4])
        rows.append((_dm_name(rf[1]), mp))
    return rows


def swap_devices() -> set[str]:
    try:
        return {_dm_name(ln.split()[0]) for ln in host_file("/proc/swaps").splitlines()[1:] if ln.startswith("/dev/")}
    except OSError:
        return set()


def _dm_name(path: str) -> str:
    """/dev/dm-0 und /dev/disk/by-uuid/… auf den Namen bringen, den lsblk benutzt."""
    if path.startswith("/dev/mapper/"):
        return path
    real = os.path.realpath(path)
    base = os.path.basename(real)
    if base.startswith("dm-"):
        try:
            with open(f"/sys/class/block/{base}/dm/name") as f:
                return "/dev/mapper/" + f.read().strip()
        except OSError:
            pass
    return real


def _is_internal_emmc(base: str) -> bool:
    if not base.startswith("mmcblk"):
        return False
    try:
        with open(f"/sys/block/{base}/device/type") as f:
            return f.read().strip().upper() == "MMC"
    except OSError:
        return False


MBR_TYPES = {"fat16": "e", "fat32": "c", "ntfs": "7", "exfat": "7", "udf": "7"}
GPT_DATA = "EBD0A0A2-B9E5-4433-87C0-68B6B72699C7"
GPT_ESP = "C12A7328-F81F-11D2-BA4B-00A0C93EC93B"
GPT_LINUX = "0FC63DAF-8483-4772-8E79-3D69D8477DE4"


def sfdisk_script(total: int, scheme: str, layout: list[dict], bios_active: bool) -> str:
    """Partitionstabelle in MiB – dadurch richtig für Laufwerke mit 512- und 4096-Byte-Sektoren."""
    lines = [f"label: {'gpt' if scheme == 'gpt' else 'dos'}"]
    start = 1
    end = total // MiB - (1 if scheme == "gpt" else 0)
    for i, part in enumerate(layout):
        size = part["size"] // MiB if part.get("size") else end - start
        size = min(size, end - start)
        f = [f"start={start}MiB", f"size={size}MiB"]
        if scheme == "gpt":
            f += [f"type={GPT_ESP if part.get('esp') else GPT_DATA if part['fs'] in MBR_TYPES else GPT_LINUX}", f'name="{part.get("name", "FLASHY")}"']
        else:
            f.append(f"type={MBR_TYPES.get(part['fs'], '83')}")
            if i == 0 and bios_active:
                f.append("bootable")
        lines.append(", ".join(f))
        start += size
    return "\n".join(lines) + "\n"


def _truthy(v) -> bool:
    return v in (True, 1, "1", "true", "True")


def _find_file(cands):
    for c in cands:
        if os.path.exists(c):
            return c
    return None


def _grub_has_pc(grub: str) -> bool:
    for base in ("/usr/lib/grub/i386-pc", "/usr/lib/grub2/i386-pc", "/usr/share/grub2/i386-pc"):
        if os.path.isdir(base):
            return True
    return bool(glob.glob("/usr/lib*/grub*/i386-pc"))

