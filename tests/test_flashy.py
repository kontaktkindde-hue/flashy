"""Tests für Flashy. Laufen ohne Root-Rechte und fassen kein echtes Laufwerk an – als „Stick“ dient eine Datei.

    python3 -m pytest tests -q
"""
import bz2
import errno
import gzip
import hashlib
import io
import json
import lzma
import os
import re
import shutil
import struct
import subprocess
import sys
import xml.dom.minidom
import zipfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "usr", "lib", "flashy")
sys.path.insert(0, APP)

from flashy import (api, bootcfg, bootmsg, cli, diskimage, fat32, isoinfo, job, multi, platform_linux, pro, rawio,
                    report, secureboot)
from flashy.i18n import set_lang
from flashy.util import JobError, MiB, Progress

GiB = 1024 * MiB


def need(tool):
    return pytest.mark.skipif(not shutil.which(tool), reason=f"{tool} fehlt")


@pytest.fixture(autouse=True)
def _german(monkeypatch):
    monkeypatch.setenv("LC_ALL", "de_DE.UTF-8")
    set_lang("de")


@pytest.fixture
def progress():
    events = []
    p = Progress(events.append)
    p.events = events
    return p


def blank(path, size):
    with open(path, "wb") as f:
        f.truncate(size)
    return str(path)


DATA = os.urandom(9 * MiB) + os.urandom(1234)


def packed(tmp_path, kind):
    p = tmp_path / f"a.{kind}"
    if kind == "img":
        p.write_bytes(DATA)
    elif kind == "xz":
        p.write_bytes(lzma.compress(DATA, preset=0))
    elif kind == "gz":
        p.write_bytes(gzip.compress(DATA, 1))
    elif kind == "bz2":
        p.write_bytes(bz2.compress(DATA, 1))
    elif kind == "zip":
        with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("liesmich.txt", "x")
            z.writestr("system.img", DATA)
    elif kind == "zst":
        src = tmp_path / "roh"
        src.write_bytes(DATA)
        subprocess.run(["zstd", "-q", "-1", str(src), "-o", str(p)], check=True)
    return str(p)


@pytest.mark.parametrize("kind", ["img", "xz", "gz", "bz2", "zip", pytest.param("zst", marks=need("zstd"))])
def test_write_and_verify(tmp_path, progress, kind):
    img = packed(tmp_path, kind)
    dev = blank(tmp_path / "stick", 16 * MiB)
    info = isoinfo.analyze(img)
    n, sha = rawio.write_image(img, info["compression"], dev, 16 * MiB, progress, info)
    assert n == len(DATA)
    with open(dev, "rb") as f:
        assert f.read(len(DATA)) == DATA
        assert not f.read().strip(b"\0")
    assert os.path.getsize(dev) == 16 * MiB
    assert rawio.verify(dev, n, sha, progress, 16 * MiB)


def test_zstd_program_fallback(tmp_path, monkeypatch):
    if not shutil.which("zstd"):
        pytest.skip("zstd fehlt")
    monkeypatch.setattr(isoinfo, "_zstd_module", lambda: None)
    img = packed(tmp_path, "zst")
    assert b"".join(b for b, _ in isoinfo.iter_image_bytes(img, "zstd", MiB)) == DATA
    with open(img, "r+b") as f:
        f.truncate(os.path.getsize(img) // 2)
    with pytest.raises(EOFError):
        list(isoinfo.iter_image_bytes(img, "zstd", MiB))


def test_verify_finds_a_single_wrong_byte(tmp_path, progress):
    img = packed(tmp_path, "img")
    dev = blank(tmp_path / "stick", 16 * MiB)
    n, sha = rawio.write_image(img, None, dev, 16 * MiB, progress, {})
    with open(dev, "r+b") as f:
        f.seek(7 * MiB)
        old = f.read(1)
        f.seek(7 * MiB)
        f.write(bytes([old[0] ^ 1]))
    assert not rawio.verify(dev, n, sha, progress, 16 * MiB)


def test_without_direct_io(tmp_path, progress, monkeypatch):
    """Laufwerke, die O_DIRECT ablehnen, müssen genauso funktionieren."""
    real = os.write

    def picky(fd, data):
        import fcntl
        if fcntl.fcntl(fd, fcntl.F_GETFL) & os.O_DIRECT:
            raise OSError(errno.EINVAL, "nein")
        return real(fd, data)

    monkeypatch.setattr(rawio.os, "write", picky)
    img = packed(tmp_path, "img")
    dev = blank(tmp_path / "stick", 16 * MiB)
    n, sha = rawio.write_image(img, None, dev, 16 * MiB, progress, {})
    with open(dev, "rb") as f:
        assert f.read(len(DATA)) == DATA


@pytest.mark.parametrize("kind", ["img", "xz"])
def test_image_larger_than_drive(tmp_path, progress, kind):
    img = packed(tmp_path, kind)
    dev = blank(tmp_path / "stick", 8 * MiB)
    with pytest.raises(JobError):
        rawio.write_image(img, "xz" if kind == "xz" else None, dev, 8 * MiB, progress, {})


def test_damaged_archive(tmp_path, progress):
    img = packed(tmp_path, "xz")
    with open(img, "r+b") as f:
        f.truncate(3 * MiB)
    dev = blank(tmp_path / "stick", 16 * MiB)
    with pytest.raises(job.IMAGE_ERRORS):
        rawio.write_image(img, "xz", dev, 16 * MiB, progress, {})


def test_write_error_is_reported(tmp_path, progress, monkeypatch):
    img = packed(tmp_path, "img")
    dev = blank(tmp_path / "stick", 16 * MiB)

    def broken(fd, data):
        raise OSError(errno.EIO, "I/O error")

    monkeypatch.setattr(rawio.os, "write", broken)
    with pytest.raises(OSError):
        rawio.write_image(img, None, dev, 16 * MiB, progress, {})


def test_cancel_stops_reader_thread(tmp_path, progress):
    import threading
    img = packed(tmp_path, "img")
    dev = blank(tmp_path / "stick", 16 * MiB)
    progress.cancel_check = lambda: True
    before = threading.active_count()
    with pytest.raises(job.Cancelled):
        rawio.write_image(img, None, dev, 16 * MiB, progress, {})
    assert threading.active_count() == before


def test_backup(tmp_path, progress):
    dev = tmp_path / "stick"
    dev.write_bytes(DATA[:9 * MiB])
    out = str(tmp_path / "b.img")
    rawio.read_image(str(dev), 9 * MiB, out, progress)
    assert open(out, "rb").read() == DATA[:9 * MiB]


def test_cancelled_backup_leaves_no_file(tmp_path, progress):
    dev = blank(tmp_path / "stick", 9 * MiB)
    progress.cancel_check = lambda: True
    with pytest.raises(job.Cancelled):
        rawio.read_image(dev, 9 * MiB, str(tmp_path / "b.img"), progress)
    assert not (tmp_path / "b.img").exists()


def test_bad_blocks(tmp_path, progress, monkeypatch):
    dev = blank(tmp_path / "stick", 32 * MiB)
    assert rawio.bad_blocks(dev, 32 * MiB, 2, progress) == []
    real = rawio.DirectIO.write
    pos = {"n": 0}

    def fake(self, data):
        os.lseek(self.fd, (pos["n"] % 4) * 4 * MiB, os.SEEK_SET)
        pos["n"] += 1
        real(self, data)

    monkeypatch.setattr(rawio.DirectIO, "write", fake)
    assert rawio.bad_blocks(dev, 32 * MiB, 1, progress)


def disk(name, **kw):
    d = {"name": name, "size": 32 * GiB, "model": "X", "vendor": "", "serial": "1", "tran": "usb", "rm": True,
         "hotplug": True, "type": "disk", "mountpoint": None, "label": None, "ro": False, "rota": False}
    d.update(kw)
    return d


def part(name, mp=None, **kw):
    return disk(name, **{"type": "part", "mountpoint": mp, **kw})


def found(monkeypatch, disks, mounts=(), swaps=(), hdd=False, emmc=()):
    class R:
        stdout = json.dumps({"blockdevices": disks})
    monkeypatch.setattr(platform_linux, "run", lambda *a, **k: R)
    monkeypatch.setattr(platform_linux, "mount_table", lambda: list(mounts))
    monkeypatch.setattr(platform_linux, "swap_devices", lambda: set(swaps))
    monkeypatch.setattr(platform_linux, "_is_internal_emmc", lambda b: b in emmc)
    return [d["path"] for d in platform_linux.LinuxPlatform().list_devices(hdd)]


def test_only_removable_drives_are_offered(monkeypatch):
    disks = [disk("/dev/sda", tran="sata", rm=False, hotplug=False), disk("/dev/nvme0n1", tran="nvme", rm=False, hotplug=False),
             disk("/dev/sdb"), disk("/dev/mmcblk0", tran="mmc"), disk("/dev/mmcblk1", tran="mmc"),
             disk("/dev/mmcblk0boot0", tran="mmc"), disk("/dev/sr0", type="rom"), disk("/dev/sdr", ro=True),
             disk("/dev/sde", size=0), disk("/dev/zram0", tran=None)]
    assert found(monkeypatch, disks, emmc=("mmcblk0",)) == ["/dev/sdb", "/dev/mmcblk1"]


def test_usb_hard_disks_only_on_request(monkeypatch):
    disks = [disk("/dev/sdb", rm=False, rota=True), disk("/dev/sdc", rm=False, size=900 * GiB), disk("/dev/sdd", rm=False)]
    assert found(monkeypatch, disks) == ["/dev/sdd"]
    assert found(monkeypatch, disks, hdd=True) == ["/dev/sdb", "/dev/sdc", "/dev/sdd"]


def test_running_system_is_never_offered(monkeypatch):
    btrfs = disk("/dev/sdb", children=[part("/dev/sdb2", "/srv")])
    assert found(monkeypatch, [btrfs], mounts=[("/dev/sdb2", "/"), ("/dev/sdb2", "/srv")]) == []
    luks = disk("/dev/sdc", children=[part("/dev/sdc1", children=[part("/dev/mapper/root", "/", type="crypt")])])
    assert found(monkeypatch, [luks]) == []
    swap = disk("/dev/sdd", children=[part("/dev/sdd1")])
    assert found(monkeypatch, [swap], swaps=["/dev/sdd1"]) == []
    live = disk("/dev/sde", children=[part("/dev/sde1", "/cdrom")])
    assert found(monkeypatch, [live]) == []


def test_damaged_drives(monkeypatch):
    drives = [{**disk("/dev/sdb"), "ro": True}, {**disk("/dev/sdc"), "size": 0}, disk("/dev/sdd")]
    system = {**disk("/dev/sde", children=[part("/dev/sde1", "/")]), "ro": True}
    assert found(monkeypatch, [*drives, system]) == ["/dev/sdd"]
    plat = platform_linux.LinuxPlatform()
    damaged = plat.scan()[1]
    assert [(d["path"], d["problem"]) for d in damaged] == [("/dev/sdb", "ro"), ("/dev/sdc", "empty")]
    assert job.recheck_device(plat, damaged[0], repair=True)["path"] == "/dev/sdb"
    for dev, repair in ((damaged[0], False), (damaged[1], True)):
        with pytest.raises(JobError):
            job.recheck_device(plat, dev, repair)


def test_probe(tmp_path, monkeypatch):
    p, full = blank(tmp_path / "stick", 64 * MiB), 64 * MiB
    assert rawio.probe(p, full) == (full, None)
    real = rawio.write_at
    monkeypatch.setattr(rawio, "write_at", lambda path, pos, data: real(path, pos % (16 * MiB), data))
    assert rawio.probe(p, full) == (9 * MiB, None)

    def broken_end(path, pos, data):
        if pos >= 40 * MiB:
            raise OSError(errno.EIO, "x")
        real(path, pos, data)
    monkeypatch.setattr(rawio, "write_at", broken_end)
    good, err = rawio.probe(p, full)
    assert good == 33 * MiB and err.errno == errno.EIO
    monkeypatch.setattr(rawio, "write_at", lambda *a: None)
    assert rawio.probe(p, full) == (0, None)
    assert rawio.swallows_writes(blank(tmp_path / "leer", 2 * MiB))
    (tmp_path / "mbr").write_bytes(bytes(510) + b"\x55\xaa" + bytes(MiB))
    assert not rawio.swallows_writes(str(tmp_path / "mbr"))


def test_remember_limit(tmp_path, monkeypatch):
    plat = platform_linux.LinuxPlatform()
    monkeypatch.setattr(plat, "LIMITS", str(tmp_path / "limits.json"), raising=False)
    dev = {"model": "UDisk", "serial": "1", "size": 100}
    assert plat.known_limit(dev) is None
    plat.remember_limit(dev, 40)
    assert plat.known_limit(dev) == 40 and plat.known_limit({**dev, "serial": "2"}) is None


def test_drive_stops_while_writing(tmp_path, monkeypatch):
    """Steigt der Stick aus, kommt eine verständliche Meldung und nie nur „Errno 5“."""
    p = blank(tmp_path / "stick", 64 * MiB)
    real = os.fsync

    def run(limit, func):
        def fsync(fd):
            if os.lseek(fd, 0, os.SEEK_CUR) > limit:
                raise OSError(errno.EIO, os.strerror(errno.EIO))
            real(fd)
        monkeypatch.setattr(os, "fsync", fsync)
        events = []
        monkeypatch.setattr(job.Job, "run", lambda self: func())
        assert job.run_job({"device": {}, "lang": "de"}, events.append, lambda: False) == 1
        return events[-1]["msg"]

    late, early = (run(n * MiB, lambda: rawio.zero_head_tail(p, 64 * MiB, MiB)) for n in (48, 0))
    assert "ganz am Ende (64" in late and "Errno" not in late
    assert "antwortet nicht mehr" in early


def test_mount_table(monkeypatch):
    txt = ("29 1 0:26 /root / rw shared:1 - btrfs /dev/zz1 rw\n"
           "30 1 8:17 / /media/u/MEIN\\040STICK rw - vfat /dev/zz2 rw\n"
           "31 1 0:5 / /proc rw - proc proc rw\nkaputt\n")
    monkeypatch.setattr(platform_linux, "host_file", lambda p: txt)
    assert platform_linux.mount_table() == [("/dev/zz1", "/"), ("/dev/zz2", "/media/u/MEIN STICK")]


def test_swapped_drive_is_refused():
    class P:
        def list_devices(self, _):
            return [{"id": "/dev/sdb", "path": "/dev/sdb", "size": 1, "model": "A", "serial": "2"}]
    with pytest.raises(JobError):
        job.recheck_device(P(), {"id": "/dev/sdb", "path": "/dev/sdb", "size": 1, "model": "A", "serial": "1"})


@need("sfdisk")
@pytest.mark.parametrize("scheme", ["mbr", "gpt"])
@pytest.mark.parametrize("fs", ["fat32", "ntfs", "exfat", "ext4"])
def test_partition_table(tmp_path, scheme, fs):
    size = 600 * MiB + 512 * 7
    dev = blank(tmp_path / "stick", size)
    layout = [{"fs": fs, "name": "FLASHY", "size": 400 * MiB}, {"fs": "ext4", "name": "persistence"}]
    subprocess.run(["sfdisk", "-q", dev], input=platform_linux.sfdisk_script(size, scheme, layout, scheme == "mbr"),
                   text=True, check=True)
    t = json.loads(subprocess.run(["sfdisk", "-J", dev], capture_output=True, text=True, check=True).stdout)["partitiontable"]
    a, b = t["partitions"]
    assert t["label"] == ("gpt" if scheme == "gpt" else "dos")
    assert (a["start"], a["size"]) == (2048, 400 * 2048)
    assert b["start"] == 401 * 2048 and (b["start"] + b["size"]) * 512 <= size
    if scheme == "mbr":
        assert a["type"] == {"fat32": "c", "ntfs": "7", "exfat": "7", "ext4": "83"}[fs] and b["type"] == "83"
        assert a["bootable"]
    else:
        assert a["type"] == (platform_linux.GPT_LINUX if fs == "ext4" else platform_linux.GPT_DATA)


@need("fsck.fat")
@pytest.mark.parametrize("size", [300 * MiB, 8 * GiB])
def test_builtin_fat32_is_clean(tmp_path, size):
    dev = blank(tmp_path / "fs", size)
    fat32.format_fat32(dev, 0, size, "FLASHY", None, lambda m: None, hidden_sectors=0)
    r = subprocess.run(["fsck.fat", "-n", dev], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout


@pytest.mark.parametrize("fs,limit", [("fat32", 11), ("exfat", 11), ("ntfs", 32), ("ext4", 16)])
def test_label_length(fs, limit):
    assert len(job.sanitize_label("alpine-virt 3.25.0 x86_64 und noch viel mehr", fs)) == limit
    js = open(os.path.join(APP, "flashy", "ui", "app.js"), encoding="utf-8").read()
    assert "{ fat32: 11, fat16: 11, exfat: 11, ntfs: 32 }[fs] || 16" in js


@pytest.fixture
def iso(tmp_path):
    tool = shutil.which("genisoimage") or shutil.which("mkisofs")
    if not tool:
        pytest.skip("genisoimage fehlt")
    src = tmp_path / "src"
    (src / "EFI/BOOT").mkdir(parents=True)
    (src / "casper").mkdir()
    (src / "boot/grub").mkdir(parents=True)
    (src / "EFI/BOOT/BOOTX64.EFI").write_bytes(b"MZ" + os.urandom(5000))
    (src / "casper/filesystem.squashfs").write_bytes(DATA)
    (src / "boot/grub/grub.cfg").write_text("linux /casper/vmlinuz boot=casper root=LABEL=TESTLINUX ---\n")
    for i in range(40):
        (src / f"datei_{i:02}.txt").write_text(str(i) * i)
    out = tmp_path / "test linux.iso"
    subprocess.run([tool, "-quiet", "-J", "-r", "-V", "TESTLINUX", "-o", str(out), str(src)], check=True)
    return str(out)


class FakePlatform(platform_linux.LinuxPlatform):
    """Alles echt bis auf Einhängen und Bootcode – dafür bräuchte es Root-Rechte."""

    def __init__(self, dev, mnt):
        self.dev, self.mnt = dev, str(mnt)

    def list_devices(self, show_hdd=False):
        return [self.dev]

    def _nothing(self, *a, **k):
        return None

    hold = unhold = release_device = wipe = reread = format = eject = unmount = _nothing
    mount_iso = _nothing

    def partition(self, dev, scheme, layout, bios, log):
        return [dev["path"] + str(i + 1) for i in range(len(layout))]

    def mount(self, part, log, readonly=False):
        return self.mnt

    def install_bios_linux(self, *a):
        return True


def iso_job(tmp_path, iso, progress, **kw):
    path = blank(tmp_path / "stick", 64 * MiB)
    dev = {"id": path, "path": path, "raw": path, "size": 64 * MiB, "name": "Test", "model": "", "serial": ""}
    mnt = tmp_path / "mnt"
    mnt.mkdir(exist_ok=True)
    o = {"action": "flash", "device": dev, "image": iso, "image_info": isoinfo.analyze(iso), "boot": "image",
         "write_mode": "iso", "scheme": "mbr", "target": "both", "fs": "fat32", "label": "NEU", "verify": True, **kw}
    return job.Job(o, progress, FakePlatform(dev, mnt)), mnt


@pytest.mark.parametrize("mounted", [False, True])
def test_iso_mode(tmp_path, iso, progress, mounted):
    j, mnt = iso_job(tmp_path, iso, progress, persistence_mb=16)
    if mounted:
        j.plat.mount_iso = lambda *a: str(tmp_path / "src")
        j.plat.unmount_iso = lambda *a: None
    s = j.run()
    assert s["verified"] and s["files"] == 43
    assert (mnt / "casper/filesystem.squashfs").read_bytes() == DATA
    cfg = (mnt / "boot/grub/grub.cfg").read_text()
    assert "LABEL=NEU" in cfg and "boot=casper persistent" in cfg


def test_iso_mode_finds_wrong_file(tmp_path, iso, progress, monkeypatch):
    j, mnt = iso_job(tmp_path, iso, progress)
    real = j._verify_files

    def damage():
        with open(mnt / "casper/filesystem.squashfs", "r+b") as f:
            f.seek(5 * MiB)
            f.write(b"kaputt")
        real()

    j._verify_files = damage
    with pytest.raises(JobError, match="filesystem.squashfs"):
        j.run()


def test_iso_mode_without_verify(tmp_path, iso, progress):
    j, _ = iso_job(tmp_path, iso, progress, verify=False)
    assert "verified" not in j.run()


def test_iso_too_big_for_drive(tmp_path, iso, progress, monkeypatch):
    j, mnt = iso_job(tmp_path, iso, progress)
    real = shutil.disk_usage
    monkeypatch.setattr(job.shutil, "disk_usage", lambda p: real(p)._replace(free=5 * MiB))
    with pytest.raises(JobError, match="passt nicht"):
        j.run()
    assert not list(mnt.rglob("*.squashfs"))


@need("wimlib-imagex")
def test_split_wim(tmp_path):
    src = tmp_path / "w"
    src.mkdir()
    for i in range(5):
        (src / f"{i}.bin").write_bytes(os.urandom(MiB))
    wim, out = str(tmp_path / "install.wim"), tmp_path / "out"
    out.mkdir()
    subprocess.run(["wimlib-imagex", "capture", str(src), wim, "--compress=none"], check=True, capture_output=True)
    platform_linux.LinuxPlatform().split_wim(wim, str(out), lambda m: None, part_mb=2)
    names = sorted(os.listdir(out))
    assert names[:2] == ["install.swm", "install2.swm"]
    subprocess.run(["wimlib-imagex", "verify", str(out / "install.swm"), f"--ref={out}/install*.swm"],
                   check=True, capture_output=True)


def test_autounattend_is_valid_xml():
    xml_text = bootcfg.autounattend(
        {"bypass": True, "online": True, "user": "Kim & Co", "regional": True, "privacy": True, "bitlocker": True},
        {"locale": "de-DE", "iana_tz": "Europe/Berlin"})
    xml.dom.minidom.parseString(xml_text.encode())
    assert "W. Europe Standard Time" in xml_text


@pytest.mark.parametrize("lang", ["de", "en"])
def test_boot_message_fits(tmp_path, lang):
    for reason in ("bios_no_loader", "bios_uefi_only", "not_bootable"):
        dev = blank(tmp_path / "stick", MiB)
        with open(dev, "r+b") as f:
            f.seek(446)
            f.write(b"\x80" * 64)
        bootmsg.write_mbr(dev, reason, lang)
        head = open(dev, "rb").read(512)
        assert head[446:510] == b"\x80" * 64, "Partitionstabelle muss erhalten bleiben"


def efi_file(sbat=b"sbat,1\nshim,2\n", signature=b""):
    """Kleinste gültige EFI-Datei mit einer .sbat-Sektion."""
    nt, opt_size = 64, 240
    head = bytearray(512)
    head[:2] = b"MZ"
    struct.pack_into("<I", head, 60, nt)
    head[nt:nt + 4] = b"PE\0\0"
    struct.pack_into("<HH", head, nt + 4, 0x8664, 1)
    struct.pack_into("<H", head, nt + 20, opt_size)
    opt = nt + 24
    struct.pack_into("<H", head, opt, 0x20B)
    if signature:
        struct.pack_into("<II", head, opt + 112 + 32, 1024, len(signature))
    struct.pack_into("<8sIIII", head, opt + opt_size, b".sbat", len(sbat), 4096, 512, 512)
    return bytes(head) + sbat.ljust(512, b"\0") + signature


def siglist(kind, *values):
    entry = 16 + len(values[0])
    return kind + struct.pack("<III", 28 + entry * len(values), 0, entry) + b"".join(b"\1" * 16 + v for v in values)


def test_revoked_boot_loader():
    pe = efi_file(signature=b"..ZERTIFIKAT..".ljust(64, b"\0"))
    digest = secureboot.pe_parts(pe)[0]
    other = siglist(secureboot.SIG_SHA256, b"\0" * 32, b"\1" * 32)
    assert secureboot.revoked(pe, other, b"shim,2\n") is None
    assert secureboot.revoked(pe, other + siglist(secureboot.SIG_SHA256, digest), b"") == "hash"
    assert secureboot.revoked(pe, siglist(secureboot.SIG_X509, b"ZERTIFIKAT"), b"") == "cert"
    assert secureboot.revoked(pe, b"", b"sbat,1,2024\nshim,4\n") == "sbat"
    assert secureboot.revoked(pe, b"", b"") is None
    assert secureboot.revoked(pe, other[:-5], b"") is None


def test_digest_matches_a_real_signature():
    path = "/usr/lib/shim/shimx64.efi.signed.latest"
    if not os.path.exists(path):
        pytest.skip("shim-signed fehlt")
    digest, sig, _ = secureboot.pe_parts(open(path, "rb").read())
    assert digest in sig


@pytest.mark.parametrize("mib", [4, 300, 5000])
def test_vhd(tmp_path, mib):
    p = blank(tmp_path / "a.vhd", mib * MiB)
    with open(p, "ab") as f:
        f.write(diskimage.vhd_footer(mib * MiB))
    info = diskimage.vhd_info(p)
    assert info["type"] == "fixed" and info["virtual_size"] == mib * MiB
    if shutil.which("qemu-img"):
        out = subprocess.run(["qemu-img", "info", "-f", "vpc", "-U", "--output=json", p], capture_output=True, text=True, check=True).stdout
        assert abs(json.loads(out)["virtual-size"] - mib * MiB) <= MiB


def test_cli_info(iso, capsys):
    assert cli.main(["info", iso, "--json"]) in (0, 1)
    assert json.loads(capsys.readouterr().out)["label"] == "TESTLINUX"
    cli.main(["info", iso])
    out = capsys.readouterr().out
    assert "UEFI        ✓" in out


def test_cli_refuses_unknown_drive(iso, capsys, monkeypatch):
    monkeypatch.setattr(platform_linux.LinuxPlatform, "list_devices", lambda *a: [])
    assert cli.main(["write", iso, "/dev/sda", "--yes"]) == 1
    assert "kein USB-Stick" in capsys.readouterr().err


def test_every_text_exists_in_both_languages():
    ui = os.path.join(APP, "flashy", "ui")
    read = lambda n: open(os.path.join(ui, n), encoding="utf-8").read()
    de, en = read("i18n.js").split("\n  en: {", 1)
    keys = lambda s: set(re.findall(r'(?:^|[,{])\s*(\w+): "', s, re.M))
    k_de, k_en = keys(de.split("de: {", 1)[1]), keys(en)
    assert k_de == k_en
    used = set(re.findall(r'data-t[pt]?="(\w+)"', read("index.html"))) | set(re.findall(r'\bt\("(\w+)"[,)]', read("app.js")))
    assert used <= k_de, used - k_de
    codes = set(re.findall(r'"code": "(\w+)"', open(os.path.join(APP, "flashy", "isoinfo.py"), encoding="utf-8").read()))
    assert {f"p_{c}" for c in codes} <= k_de


def test_every_id_used_by_the_script_exists():
    ui = os.path.join(APP, "flashy", "ui")
    html = open(os.path.join(ui, "index.html"), encoding="utf-8").read()
    js = open(os.path.join(ui, "app.js"), encoding="utf-8").read()
    ids = re.findall(r'\bid="(\w+)"', html)
    assert len(ids) == len(set(ids))
    assert set(re.findall(r'\$\("(\w+)"\)', js)) <= set(ids) | set(re.findall(r'id="(\w+)"', js))


@pytest.fixture
def shop(monkeypatch, tmp_path):
    """Laden eingetragen, Lizenzdatei im Testordner, Gumroad antwortet aus answers."""
    answers = {"GUT": {"success": True, "purchase": {}}, "ZURUECK": {"success": True, "purchase": {"refunded": True}}}
    monkeypatch.setattr(pro, "PRO_PRODUCT_ID", "test")
    monkeypatch.setattr(pro, "PRO_URL", "https://example.invalid/pro")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "conf"))
    monkeypatch.delenv("SUDO_UID", raising=False)
    monkeypatch.setattr(pro, "_ask", lambda key: answers.get(key, {"success": False}))
    return monkeypatch


def test_pro_is_hidden_without_a_shop(monkeypatch):
    monkeypatch.setattr(pro, "PRO_PRODUCT_ID", "")
    assert not pro.available() and not pro.active() and not pro.activate("GUT")[0]


def test_license(shop):
    for key in ("", "FALSCH", "ZURUECK"):
        assert not pro.activate(key)[0] and not pro.active()
    assert pro.activate(" GUT ")[0] and pro.active()
    assert os.stat(pro._path()).st_mode & 0o077 == 0
    shop.setattr(pro, "PRO_PRODUCT_ID", "anderes")
    assert not pro.active()


def test_license_without_internet(shop):
    def offline(key):
        raise OSError("offline")
    shop.setattr(pro, "_ask", offline)
    ok, msg = pro.activate("GUT")
    assert not ok and "Internet" in msg and not pro.active()


class TwoSticks:
    drives = [{"id": p, "path": p, "raw": p, "size": 64 * MiB, "name": p, "model": "", "serial": p} for p in ("/x/a", "/x/b")]

    def list_devices(self, show_hdd=False):
        return self.drives


def test_several_drives_need_a_license_and_a_clean_selection(shop):
    a, b = TwoSticks.drives
    with pytest.raises(JobError, match="Pro"):
        api.check_drives(TwoSticks(), [a, b])
    pro.activate("GUT")
    assert api.check_drives(TwoSticks(), [a, b]) == [a, b]
    for bad in ([], [a, a], [a, {**b, "serial": "getauscht"}], [{"id": "/dev/sda"}]):
        with pytest.raises(JobError):
            api.check_drives(TwoSticks(), bad)


def run_two(monkeypatch, tmp_path, script, cancel=lambda: False):
    worker = tmp_path / "worker.py"
    worker.write_text("import json,os,sys,time\no=json.load(open(sys.argv[1]))\nsay=lambda **e: print(json.dumps(e), flush=True)\n" + script)
    monkeypatch.setattr(multi, "_command", lambda job_file: [sys.executable, str(worker), job_file])
    image = tmp_path / "test.img"
    image.write_bytes(DATA)
    events = []
    rc = multi.run_multi({"action": "multi", "devices": TwoSticks.drives, "image": str(image), "lang": "de"}, events.append, cancel)
    assert [e["type"] for e in events].count("done") == 1 and events[-1]["type"] == "done"
    return rc, events


def test_one_broken_drive_does_not_stop_the_others(monkeypatch, tmp_path):
    rc, events = run_two(monkeypatch, tmp_path, """
if o["device"]["path"] == "/x/a": print("kaputt"); sys.exit(3)
say(type="progress", percent=50, step="Schreiben"); time.sleep(.5)
say(type="done", ok=True, summary={"verified": True, "seconds": 1})
""")
    s = events[-1]["summary"]
    assert rc == 1 and [r["ok"] for r in s["results"]] == [False, True] and "1 von 2" in events[-1]["msg"]
    assert "Code 3" in s["results"][0]["msg"]
    assert s["image_sha256"] == hashlib.sha256(DATA).hexdigest()
    assert any(e["type"] == "drive" and e["index"] == 1 and e["percent"] == 50 for e in events)
    page = report.build(s, "Müller <GmbH>")
    assert "Müller &lt;GmbH&gt;" in page and "1 von 2" in page and "Geschrieben und geprüft" in page and "Fehlgeschlagen" in page
    assert s["image_sha256"] in page


def test_cancel_reaches_every_drive(monkeypatch, tmp_path):
    rc, events = run_two(monkeypatch, tmp_path, """
for _ in range(100):
    if os.path.exists(o["cancel_file"]): say(type="done", ok=False, cancelled=True, msg="Abgebrochen"); sys.exit(2)
    time.sleep(.05)
""", cancel=lambda: True)
    assert rc == 1 and events[-1]["cancelled"] and all(r["cancelled"] for r in events[-1]["summary"]["results"])


def test_cli_several_drives_need_pro(iso, capsys, monkeypatch):
    monkeypatch.setattr(pro, "PRO_PRODUCT_ID", "")
    assert cli.main(["write", iso, "/dev/sdx", "/dev/sdy", "--yes"]) == 1
    assert "nur einen Stick" in capsys.readouterr().err
    monkeypatch.setattr(pro, "PRO_PRODUCT_ID", "test")
    monkeypatch.setattr(pro, "PRO_URL", "https://example.invalid/pro")
    monkeypatch.setattr(pro, "active", lambda: False)
    assert cli.main(["write", iso, "/dev/sdx", "/dev/sdy", "--yes"]) == 1
    assert "Pro" in capsys.readouterr().err


def test_help_does_not_mention_pro_without_a_shop(capsys, monkeypatch):
    monkeypatch.setattr(pro, "PRO_PRODUCT_ID", "")
    for args in (["--help"], ["write", "--help"]):
        with pytest.raises(SystemExit):
            cli.main(args)
    assert "Pro" not in capsys.readouterr().out.replace("Prüf", "")


def test_floppy_is_not_offered(monkeypatch):
    disk = lambda name, **k: {"name": "/dev/" + name, "type": "disk", "size": 8 * GiB, "rm": True, "hotplug": True, **k}
    out = json.dumps({"blockdevices": [disk("sdb", tran="usb"), disk("fd0", size=4096), disk("nvme0n1", rm=False, hotplug=False)]})
    monkeypatch.setattr(platform_linux, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, out, ""))
    monkeypatch.setattr(platform_linux.LinuxPlatform, "_system_disks", staticmethod(lambda data: set()))
    assert [d["path"] for d in platform_linux.LinuxPlatform().list_devices()] == ["/dev/sdb"]


def test_wipe_on_windows_retries_when_the_drive_is_not_ready(monkeypatch):
    from flashy import platform_windows as pw
    calls = []

    def diskpart(self, lines, log):
        calls.append(lines)
        if "clean" in lines and len(calls) == 1:
            raise pw.JobError("nicht bereit")

    cls = next(c for c in vars(pw).values() if isinstance(c, type) and hasattr(c, "wipe"))
    monkeypatch.setattr(cls, "_diskpart", diskpart)
    monkeypatch.setattr(pw.time, "sleep", lambda s: None)
    cls.wipe(object.__new__(cls), {"index": 1}, lambda m: None)
    assert [("clean" in c) for c in calls] == [True, False, True]


def test_output_of_old_windows_tools_is_readable(monkeypatch):
    from flashy import util
    assert util._decode("Datenträger\r\n".encode()) == "Datenträger\n"
    assert util._decode(None) == ""


def test_answer_file_has_an_empty_product_key_for_windows_10_setup():
    from flashy import bootcfg
    xml = bootcfg.autounattend({"bypass_hw": True, "bypass_online": True, "no_privacy": True}, {"locale": "de-DE"})
    pe = xml.split('pass="windowsPE"')[1].split("</settings>")[0]
    assert pe.count("<ProductKey>") == pe.count("<component ") == 3


def test_terms_are_asked_once_and_name_the_provider(monkeypatch, tmp_path):
    from flashy import terms
    monkeypatch.setattr(api, "_settings_path", lambda: str(tmp_path / "s.json"))
    first = api.Api()
    shown = first.get_platform()["terms"]
    assert "KindDE.de" in shown and "vollständig gelöscht" in shown
    first.accept_terms()
    assert api.Api().get_platform()["terms"] is None
    assert "KindDE.de" in terms.text("en") and terms.DE.count("\n\n") == terms.EN.count("\n\n")


def test_terms_marker_written_by_the_windows_setup(monkeypatch, tmp_path):
    from flashy import terms
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "Flashy.exe"))
    assert not terms.accepted({})
    (tmp_path / terms.MARKER).write_text(f"{terms.VERSION}\n\n{terms.DE}", encoding="utf-8")
    assert terms.accepted({})
    (tmp_path / terms.MARKER).write_text("kaputt", encoding="utf-8")
    assert not terms.accepted({"terms": "x"})


def test_uninstall_only_deletes_its_own_files():
    import ctypes
    from flashy import uninstall_windows as u
    cmd = u.cleanup_command(r"C:\Program Files\Flashy")
    assert "/s" not in cmd.lower() and cmd.count("del /f /q") == len(u.FILES)


@need("dpkg-deb")
def test_linux_setup_file_unpacks_and_rejects_damage(tmp_path):
    runs = [f for f in os.listdir(os.path.join(ROOT, "dist"))] if os.path.isdir(os.path.join(ROOT, "dist")) else []
    runs = [f for f in runs if f.endswith(".run")]
    if not runs:
        pytest.skip("erst build.sh ausführen")
    raw = open(os.path.join(ROOT, "dist", runs[0]), "rb").read()
    (tmp_path / "t").mkdir()
    env = {**os.environ, "TMPDIR": str(tmp_path / "t"), "HOME": str(tmp_path), "LANG": "de_DE.UTF-8", "LC_ALL": "de_DE.UTF-8"}

    def go(data, answer):
        import pty
        f = tmp_path / "setup.run"
        f.write_bytes(data)
        m, s = pty.openpty()
        os.write(m, answer)
        r = subprocess.run(["sh", str(f), "--text"], stdin=s, capture_output=True, text=True, env=env, timeout=60)
        os.close(m)
        os.close(s)
        assert not os.listdir(tmp_path / "t")
        return r
    ok = go(raw, b"n\n")
    assert ok.returncode == 1 and "Nutzungsbedingungen" in ok.stdout and "nichts installiert" in ok.stdout
    bad = go(raw[:-5000] + b"x" * 5000, b"j\n")
    assert bad.returncode == 1 and "beschädigt" in bad.stderr and "Nutzungsbedingungen" not in bad.stdout


def test_webview2_download_is_refused_without_connection_or_signature(monkeypatch):
    from flashy import webview2
    ran = []
    monkeypatch.setattr(webview2.subprocess, "run", lambda *a, **k: ran.append(a))

    def offline(*a, **k):
        raise OSError("getaddrinfo failed")
    monkeypatch.setattr(webview2.urllib.request, "urlopen", offline)
    assert webview2.install() == "keine Verbindung zu Microsoft"
    monkeypatch.setattr(webview2.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(b"MZ"))
    monkeypatch.setattr(webview2, "signed_by_microsoft", lambda p: False)
    assert webview2.install() == "Signatur ungültig" and not ran
