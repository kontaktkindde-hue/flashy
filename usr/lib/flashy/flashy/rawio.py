"""Roher Gerätezugriff: Image schreiben (DD), verifizieren, Bad-Block-Test, Löschen.

Funktioniert identisch unter Linux (/dev/sdX) und Windows (\\\\.\\PhysicalDriveN).
"""
from __future__ import annotations

import errno
import hashlib
import mmap
import os
import queue
import threading
import time

from . import isoinfo
from .i18n import T
from .util import IS_WINDOWS, MiB, JobError, RateMeter, human_size

CHUNK = 4 * MiB
ALIGN = 4096
SECTOR = 512


def _open_device(path: str, write: bool):
    flags = os.O_RDWR if write else os.O_RDONLY
    if IS_WINDOWS:
        flags |= os.O_BINARY
    else:
        flags |= getattr(os, "O_CLOEXEC", 0)
        if write:
            flags |= os.O_EXCL
    for attempt in range(12):
        try:
            return os.open(path, flags)
        except PermissionError as e:
            raise JobError(T("Kein Zugriff auf {p} – bitte mit Administrator-/Root-Rechten starten.", "No access to {p} – please run with administrator/root rights.", p=path)) from e
        except OSError as e:
            if e.errno == errno.EBUSY and not IS_WINDOWS:
                if attempt < 11:
                    time.sleep(0.25)
                    continue
                raise JobError(T("{p} wird noch von einem anderen Programm benutzt. Bitte offene Dateien und Ordner auf "
                                 "dem Stick schließen und erneut versuchen.",
                                 "{p} is still in use by another program. Please close open files and folders on the "
                                 "drive and try again.", p=path)) from e
            raise JobError(T("Gerät {p} kann nicht geöffnet werden: {e}", "Cannot open device {p}: {e}", p=path, e=e)) from e


class DirectIO:
    """Liest und schreibt am Zwischenspeicher vorbei (O_DIRECT).

    Dadurch stimmt die angezeigte Geschwindigkeit, der Arbeitsspeicher läuft nicht voll und die
    Überprüfung liest wirklich vom Stick. Kann das Laufwerk kein O_DIRECT, wird normal gearbeitet.
    """

    def __init__(self, fd: int):
        self.fd = fd
        self.on = False
        self.buf = None
        if IS_WINDOWS or not hasattr(os, "O_DIRECT"):
            return
        try:
            import fcntl
            fcntl.fcntl(fd, fcntl.F_SETFL, fcntl.fcntl(fd, fcntl.F_GETFL) | os.O_DIRECT)
            self.buf = mmap.mmap(-1, CHUNK)
            self.on = True
        except (OSError, ValueError):
            pass

    def off(self):
        if self.on:
            import fcntl
            self.on = False
            fcntl.fcntl(self.fd, fcntl.F_SETFL, fcntl.fcntl(self.fd, fcntl.F_GETFL) & ~os.O_DIRECT)

    def write(self, data: bytes):
        view = memoryview(data)
        while self.on and view:
            if len(view) % SECTOR:
                self.off()
                break
            n = min(len(view), CHUNK)
            self.buf[:n] = view[:n]
            with memoryview(self.buf) as whole, whole[:n] as part:
                try:
                    n = os.write(self.fd, part)
                except OSError as e:
                    if e.errno != errno.EINVAL:
                        raise
                    self.off()
                    break
            if n <= 0:
                break
            view = view[n:]
        if view:
            _write_all(self.fd, view)

    def read(self, n: int) -> bytes:
        if self.on and n <= CHUNK and n % SECTOR == 0:
            with memoryview(self.buf) as whole, whole[:n] as part:
                try:
                    return bytes(part[:os.readv(self.fd, [part])])
                except OSError as e:
                    if e.errno != errno.EINVAL:
                        raise
                    self.off()
        elif self.on:
            self.off()
        return os.read(self.fd, n)

    def close(self):
        if self.buf is not None:
            self.buf.close()
            self.buf = None
        self.on = False


def read_ahead(gen, depth: int = 4):
    """Liest (und entpackt) in einem zweiten Thread voraus, während der Stick noch schreibt."""
    q: queue.Queue = queue.Queue(depth)
    stop = threading.Event()

    def put(item):
        while not stop.is_set():
            try:
                q.put(item, timeout=0.2)
                return True
            except queue.Full:
                continue
        return False

    def work():
        try:
            for item in gen:
                if not put((item, None)):
                    return
            put((None, None))
        except BaseException as e:
            put((None, e))
        finally:
            gen.close()

    th = threading.Thread(target=work, daemon=True)
    th.start()
    try:
        while True:
            item, err = q.get()
            if err is not None:
                raise err
            if item is None:
                return
            yield item
    finally:
        stop.set()
        th.join(timeout=5)


def _aligned(n: int, pos: int, device_size: int | None) -> int:
    """Rundet auf 4 KiB auf – oder auf 512 Bytes, wenn 4 KiB über das Laufwerksende hinausgingen."""
    for a in (ALIGN, 512):
        m = n + (-n) % a
        if device_size is None or pos + m <= device_size:
            return m
    return n


def _pad(b: bytes, pos: int = 0, device_size: int | None = None) -> bytes:
    return b + b"\x00" * (_aligned(len(b), pos, device_size) - len(b))


def _fsync(fd):
    os.fsync(fd)


def _stopped_at(pos: int, device_size: int) -> JobError:
    """Der Anfang ließ sich beschreiben, weiter hinten steigt der Stick aus: typisch für gefälschte Größen."""
    where = (T("ganz am Ende ({b})", "at the very end ({b})", b=human_size(device_size)) if pos > device_size * 0.9 else
             T("bei {a} von {b}", "at {a} of {b}", a=human_size(pos), b=human_size(device_size)))
    return JobError(T(
        "Der Stick ist beim Schreiben {w} ausgestiegen, am Anfang ging es noch. Hast du ihn nicht "
        "abgezogen, ist er defekt oder hat weniger Speicher, als er angibt. Das kann keine Software reparieren. "
        "Zur Sicherheit einmal an einem anderen USB-Anschluss direkt am PC versuchen, sonst einen anderen Stick nehmen.",
        "The drive stopped responding while writing {w}; the beginning still worked. Unless you unplugged it, "
        "it is faulty or has less storage than it claims. No software can repair that. To be sure, try once more on "
        "a different USB port directly on the PC, otherwise use another drive.", w=where))

def write_image(image_path: str, compression: str | None, device_path: str, device_size: int,
                progress, info: dict | None = None) -> tuple:
    """Schreibt das Image blockweise. Gibt (bytes, sha256) zurück."""
    total = os.path.getsize(image_path)
    if not compression and total > device_size:
        raise JobError(T("Abbild ({a}) ist größer als das Laufwerk ({b}).", "Image ({a}) is larger than the drive ({b}).", a=human_size(total), b=human_size(device_size)))
    meter = RateMeter(total)
    sha = hashlib.sha256()
    done = 0
    deferred = None
    fd = _open_device(device_path, True)
    io = DirectIO(fd)
    source = read_ahead(isoinfo.iter_image_bytes(image_path, compression, CHUNK, info))
    try:
        buf = bytearray()
        src_pos = 0
        for chunk, src_pos in source:
            progress.check()
            buf += chunk
            if len(buf) < CHUNK:
                continue
            out = bytes(buf[:len(buf) - len(buf) % ALIGN])
            del buf[:len(out)]
            if done + len(out) > device_size:
                raise JobError(T("Das entpackte Abbild passt nicht auf das Laufwerk.", "The decompressed image does not fit on the drive."))
            if IS_WINDOWS and done == 0 and deferred is None:
                deferred = out
                os.lseek(fd, len(out), os.SEEK_SET)
            else:
                io.write(out)
            sha.update(out)
            done += len(out)
            if not io.on and done % (64 * MiB) < CHUNK:
                _fsync(fd)
            pos = src_pos if compression else done
            speed, eta = meter.add(min(pos, total))
            progress.update(min(pos * 100.0 / total, 99.9), speed, eta)
        if buf:
            tail = bytes(buf)
            if done + len(tail) > device_size:
                raise JobError(T("Das entpackte Abbild passt nicht auf das Laufwerk.", "The decompressed image does not fit on the drive."))
            sha.update(tail)
            io.write(_pad(tail, done, device_size))
            done += len(tail)
        if deferred is not None:
            _fsync(fd)
            os.lseek(fd, 0, os.SEEK_SET)
            _write_all(fd, deferred)
        progress.log(T("Puffer werden auf das Laufwerk geschrieben …", "Flushing buffers to the drive …"))
        _fsync(fd)
    finally:
        source.close()
        io.close()
        os.close(fd)
    progress.update(100.0)
    return done, sha.hexdigest()


def _write_all(fd, data: bytes):
    view = memoryview(data)
    while view:
        n = os.write(fd, view)
        if n <= 0:
            raise JobError(T("Schreibfehler auf dem Laufwerk (0 Bytes geschrieben).", "Write error on the drive (0 bytes written)."))
        view = view[n:]


def verify(device_path: str, length: int, expected_sha256: str, progress, device_size: int | None = None) -> bool:
    meter = RateMeter(length)
    sha = hashlib.sha256()
    done = 0
    _drop_caches(device_path)
    fd = _open_device(device_path, False)
    io = DirectIO(fd)
    try:
        while done < length:
            progress.check()
            want = min(CHUNK, length - done)
            b = io.read(_aligned(want, done, device_size))
            if not b:
                break
            b = b[:want]
            sha.update(b)
            done += len(b)
            speed, eta = meter.add(done)
            progress.update(done * 100.0 / length, speed, eta)
    finally:
        io.close()
        os.close(fd)
    return done == length and sha.hexdigest() == expected_sha256


def read_image(device_path: str, length: int, out_path: str, progress) -> str:
    """Sichert das Laufwerk 1:1 in eine Datei (Backup). Gibt SHA-256 zurück."""
    meter = RateMeter(length)
    sha = hashlib.sha256()
    done = 0
    fd = _open_device(device_path, False)
    io = DirectIO(fd)
    try:
        with open(out_path, "wb") as out:
            while done < length:
                progress.check()
                want = min(CHUNK, length - done)
                b = io.read(_aligned(want, done, length))[:want]
                if not b:
                    break
                out.write(b)
                sha.update(b)
                done += len(b)
                speed, eta = meter.add(done)
                progress.update(done * 100.0 / length, speed, eta)
            out.flush()
            os.fsync(out.fileno())
        if done != length:
            raise JobError(T("Lesefehler: nur {a} von {b} gelesen.", "Read error: only {a} of {b} read.",
                             a=human_size(done), b=human_size(length)))
    except BaseException:
        try:
            os.remove(out_path)
        except OSError:
            pass
        raise
    finally:
        io.close()
        os.close(fd)
    return sha.hexdigest()


def file_sha256(path: str, progress) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            progress.check()
            b = f.read(CHUNK)
            if not b:
                return h.hexdigest()
            h.update(b)


def zero_device(device_path: str, device_size: int, progress):
    """Vollständiges Formatieren: überschreibt das gesamte Laufwerk mit Nullen."""
    meter = RateMeter(device_size)
    zero = b"\x00" * CHUNK
    done = 0
    fd = _open_device(device_path, True)
    io = DirectIO(fd)
    try:
        while done < device_size:
            progress.check()
            n = min(CHUNK, device_size - done)
            n -= n % 512
            if n <= 0:
                break
            io.write(zero[:n])
            done += n
            speed, eta = meter.add(done)
            progress.update(done * 100.0 / device_size, speed, eta)
        _fsync(fd)
    finally:
        io.close()
        os.close(fd)


def write_at(device_path_or_fd, offset: int, data: bytes):
    """Schreibt Daten an eine bestimmte Position des Laufwerks."""
    own = not isinstance(device_path_or_fd, int)
    fd = _open_device(device_path_or_fd, True) if own else device_path_or_fd
    try:
        os.lseek(fd, offset, os.SEEK_SET)
        _write_all(fd, _pad(data))
        _fsync(fd)
    finally:
        if own:
            os.close(fd)


def zero_head_tail(device_path: str, device_size: int, size=8 * MiB):
    """Löscht Partitionstabellen am Anfang und Ende (inkl. GPT-Backup)."""
    fd = _open_device(device_path, True)
    try:
        z = b"\x00" * size
        os.lseek(fd, 0, os.SEEK_SET)
        _write_all(fd, z)
        _fsync(fd)
        if device_size > 2 * size:
            end = (device_size - size) // ALIGN * ALIGN
            try:
                os.lseek(fd, end, os.SEEK_SET)
                _write_all(fd, z)
                _fsync(fd)
            except OSError as e:
                raise _stopped_at(end, device_size) from e
    finally:
        os.close(fd)


def swallows_writes(device_path: str) -> bool:
    """Nach dem Partitionieren: Steht die Partitionstabelle wirklich auf dem Stick?"""
    _drop_caches(device_path)
    fd = _open_device(device_path, False)
    io = DirectIO(fd)
    try:
        return io.read(ALIGN)[510:512] != b"\x55\xaa"
    finally:
        io.close()
        os.close(fd)


def fake_write_message() -> str:
    return T("Der Stick tut nur so, als würde er speichern: Er meldet das Schreiben als erledigt, aber beim Zurücklesen "
             "sind die Daten nicht da. Sein Speicher ist defekt, das kann keine Software reparieren. Bitte einen anderen "
             "Stick nehmen.",
             "The drive only pretends to store data: it reports the write as done, but the data is not there when read "
             "back. Its memory is faulty and no software can repair that. Please use another drive.")


def probe(device_path: str, device_size: int, tick=None) -> tuple[int, OSError | None]:
    """Sucht von vorne nach hinten, wie viel vom Stick wirklich speichert. Löscht vorhandene Daten.

    Gibt (brauchbare Größe, Fehler) zurück: die volle Größe, wenn alles stimmt, 0, wenn nichts hält.
    An mehreren Stellen werden Zufallsdaten geschrieben und zurückgelesen, die früheren jedes Mal mit:
    Bei gefälschter Größe landen die hinteren Daten wieder vorne. Vorne wird zuerst geprüft, weil
    kaputte Sticks hinten oft ganz aussteigen.
    """
    last = (device_size - MiB) // MiB * MiB
    spots = {0, last} | {device_size * k // 8 // MiB * MiB for k in range(1, 8)}
    pos = 64 * MiB
    while pos < device_size // 8:
        spots.add(pos)
        pos *= 2
    blocks: dict[int, bytes] = {}
    good = 0
    for n, pos in enumerate(sorted(spots)):
        if tick:
            tick(n * 100.0 / len(spots))
        data = os.urandom(MiB)
        try:
            write_at(device_path, pos, data)
            blocks[pos] = data
            if not _holds(device_path, blocks):
                return good, None
        except OSError as e:
            return good, e
        good = pos + MiB if pos else 0
    return device_size, None


def readback_report(device_path: str) -> str:
    """Fürs Protokoll: Was gibt der Stick zurück, nachdem vorne 1 MB geschrieben wurde?"""
    data = os.urandom(MiB)
    try:
        write_at(device_path, 0, data)
        _drop_caches(device_path)
        fd = _open_device(device_path, False)
        io = DirectIO(fd)
        try:
            back = io.read(MiB)
        finally:
            io.close()
            os.close(fd)
    except OSError as e:
        return repr(e)
    sectors = [(back[i:i + SECTOR], data[i:i + SECTOR]) for i in range(0, MiB, SECTOR)]
    return T("Zurückgelesen: {a} von {n} Sektoren richtig, {z} leer.", "Read back: {a} of {n} sectors correct, {z} empty.",
             a=sum(x == y for x, y in sectors), n=len(sectors), z=sum(len(set(x)) <= 1 for x, _ in sectors))


def _holds(device_path: str, blocks: dict[int, bytes]) -> bool:
    _drop_caches(device_path)
    fd = _open_device(device_path, False)
    io = DirectIO(fd)
    try:
        newest = max(blocks)
        for pos, data in blocks.items():
            os.lseek(fd, pos, os.SEEK_SET)
            n = MiB if pos == newest else 64 * 1024
            if io.read(n) != data[:n]:
                return False
        return True
    finally:
        io.close()
        os.close(fd)


PATTERNS = [0xAA, 0x55, 0xFF, 0x00]


def bad_blocks(device_path: str, device_size: int, passes: int, progress, block=CHUNK) -> list[int]:
    """Zerstörender Schreib-/Lesetest wie 'badblocks -w'. Erkennt auch gefälschte Kapazitäten.

    Jeder Block erhält zusätzlich seine eigene Position als Markierung, sodass
    Laufwerke, die Adressen umbiegen (Fake-Sticks), sicher auffallen.
    """
    bad: list[int] = []
    patterns = PATTERNS[:max(1, min(passes, 4))]
    nblocks = device_size // block
    total_ops = nblocks * 2 * len(patterns)
    ops = 0
    meter = RateMeter(total_ops)
    for pi, pat in enumerate(patterns):
        base = bytes([pat]) * block
        fd = _open_device(device_path, True)
        io = DirectIO(fd)
        try:
            progress.log(T("Durchgang {a}/{b}: Schreibe Muster 0x{c:02X} …", "Pass {a}/{b}: writing pattern 0x{c:02X} …", a=pi + 1, b=len(patterns), c=pat))
            os.lseek(fd, 0, os.SEEK_SET)
            for i in range(nblocks):
                progress.check()
                stamp = i.to_bytes(8, "little")
                io.write(stamp + base[8:])
                ops += 1
                if i % 16 == 0:
                    speed, eta = meter.add(ops)
                    progress.update(ops * 100.0 / total_ops, speed * block, eta)
            _fsync(fd)
        finally:
            io.close()
            os.close(fd)
        _drop_caches(device_path)
        fd = _open_device(device_path, False)
        io = DirectIO(fd)
        try:
            progress.log(T("Durchgang {a}/{b}: Lese und vergleiche …", "Pass {a}/{b}: reading and comparing …", a=pi + 1, b=len(patterns)))
            os.lseek(fd, 0, os.SEEK_SET)
            for i in range(nblocks):
                progress.check()
                try:
                    b = io.read(block)
                except OSError as e:
                    if e.errno != errno.EIO or len(bad) >= 16 or not os.path.exists(device_path):
                        raise
                    b = b""
                    os.lseek(fd, (i + 1) * block, os.SEEK_SET)
                if b[:8] != i.to_bytes(8, "little") or b[8:] != base[8:]:
                    bad.append(i * block)
                ops += 1
                if i % 16 == 0:
                    speed, eta = meter.add(ops)
                    progress.update(ops * 100.0 / total_ops, speed * block, eta)
        finally:
            io.close()
            os.close(fd)
        if bad:
            break
    return sorted(set(bad))


def _drop_caches(device_path: str):
    """Sorgt dafür, dass beim Lesen wirklich vom Stick gelesen wird (nicht aus dem RAM)."""
    if IS_WINDOWS:
        return
    try:
        fd = os.open(device_path, os.O_RDONLY)
        try:
            os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
        finally:
            os.close(fd)
    except (OSError, AttributeError):
        pass
    try:
        import fcntl
        fd = os.open(device_path, os.O_RDONLY)
        try:
            fcntl.ioctl(fd, 0x1261)
        finally:
            os.close(fd)
    except (OSError, ImportError):
        pass
