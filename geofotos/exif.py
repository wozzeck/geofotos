"""Lectura y escritura de metadatos con exiftool.

- `ExifTool`: proceso persistente (-stay_open) para operaciones por fichero.
- `scan_files`: lee en bloque la información que necesita la lista.
- Escritura de ubicación en fotos (EXIF GPS, y XMP si ya lo tenían) y en
  vídeos QuickTime/MP4 (Keys + UserData GPSCoordinates).
"""
from __future__ import annotations

import json
import os
import queue
import sqlite3
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager

from .paths import CACHE_DIR

EXIFTOOL = os.environ.get("GEOFOTOS_EXIFTOOL", "exiftool")

IMAGE_EXT = {
    "jpg", "jpeg", "jpe", "png", "webp", "heic", "heif", "avif", "tif", "tiff", "gif",
    "dng", "cr2", "cr3", "nef", "nrw", "arw", "orf", "rw2", "raf", "pef", "srw",
}
VIDEO_EXT = {"mp4", "m4v", "mov", "3gp", "3g2", "avi", "mkv", "webm", "mts", "m2ts", "mpg", "mpeg", "wmv"}
# Formatos en los que exiftool sabe escribir GPS.
WRITABLE_EXT = {
    "jpg", "jpeg", "jpe", "png", "webp", "heic", "heif", "avif", "tif", "tiff",
    "dng", "cr2", "cr3", "nef", "nrw", "arw", "orf", "rw2", "raf", "pef", "srw",
    "mp4", "m4v", "mov", "3gp", "3g2",
}
RAW_EXT = {"dng", "cr2", "cr3", "nef", "nrw", "arw", "orf", "rw2", "raf", "pef", "srw"}
QUICKTIME_EXT = {"mp4", "m4v", "mov", "3gp", "3g2"}

# Etiquetas de ubicación que se guardan antes de cada cambio (para revertir).
SNAPSHOT_TAGS = [
    "-GPS:all", "-XMP-exif:GPS*", "-Keys:GPSCoordinates", "-UserData:GPSCoordinates",
    "-ItemList:GPSCoordinates",
]
# Borra la ubicación en todos los sitios donde la escribimos o la leemos.
DELETE_ARGS = [
    "-GPS:all=", "-XMP-exif:GPSLatitude=", "-XMP-exif:GPSLongitude=",
    "-XMP-exif:GPSAltitude=", "-XMP-exif:GPSAltitudeRef=",
    "-Keys:GPSCoordinates=", "-UserData:GPSCoordinates=", "-ItemList:GPSCoordinates=",
]


def ext_of(path: str) -> str:
    return os.path.splitext(path)[1].lower().lstrip(".")


def kind_of(path: str) -> str | None:
    e = ext_of(path)
    if e in IMAGE_EXT:
        return "image"
    if e in VIDEO_EXT:
        return "video"
    return None


class ExifToolError(RuntimeError):
    pass


class ExifTool:
    """Un proceso exiftool -stay_open. No es reentrante: usar a través de `ExifPool`."""

    def __init__(self):
        self.proc = subprocess.Popen(
            [EXIFTOOL, "-stay_open", "True", "-@", "-", "-common_args", "-charset", "filename=utf8"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        self.n = 0

    def alive(self) -> bool:
        return self.proc.poll() is None

    def run(self, args: list[str]) -> tuple[bytes, str]:
        for a in args:
            if "\n" in a or "\r" in a:
                raise ExifToolError("Nombre de fichero con salto de línea: no soportado")
        self.n += 1
        mark = f"{{ready{self.n}}}".encode()
        payload = "\n".join(args + [f"-echo4", f"{{ready{self.n}}}", f"-execute{self.n}"]) + "\n"
        self.proc.stdin.write(payload.encode("utf-8"))
        self.proc.stdin.flush()
        out = self._read_until(self.proc.stdout, mark + b"\n")
        err = self._read_until(self.proc.stderr, mark + b"\n")
        return out, err.decode("utf-8", "replace").strip()

    @staticmethod
    def _read_until(stream, mark: bytes) -> bytes:
        fd = stream.fileno()
        buf = bytearray()
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                raise ExifToolError("exiftool terminó inesperadamente")
            buf += chunk
            if buf.endswith(mark):
                return bytes(buf[: -len(mark)])

    def close(self):
        try:
            self.proc.stdin.write(b"-stay_open\nFalse\n")
            self.proc.stdin.flush()
            self.proc.wait(timeout=5)
        except Exception:
            self.proc.kill()


class ExifPool:
    def __init__(self, size: int = 3):
        self.size = size
        self.q: queue.Queue[ExifTool] = queue.Queue()
        self.created = 0
        self.lock = threading.Lock()

    @contextmanager
    def get(self):
        try:
            et = self.q.get_nowait()
        except queue.Empty:
            with self.lock:
                if self.created < self.size:
                    self.created += 1
                    et = ExifTool()
                else:
                    et = None
            if et is None:
                et = self.q.get()
        ok = False
        try:
            yield et
            ok = True
        finally:
            if ok and et.alive():
                self.q.put(et)
            else:
                try:
                    et.proc.kill()
                except Exception:
                    pass
                with self.lock:
                    self.created -= 1

    def run(self, args: list[str]) -> tuple[bytes, str]:
        with self.get() as et:
            return et.run(args)

    def close(self):
        while True:
            try:
                self.q.get_nowait().close()
            except queue.Empty:
                break


POOL = ExifPool()

SCAN_TAGS = [
    "-FileName", "-FileSize", "-FileModifyDate", "-MIMEType", "-FileType",
    "-DateTimeOriginal", "-CreateDate", "-OffsetTimeOriginal",
    "-GPSLatitude", "-GPSLongitude", "-GPSAltitude", "-GPSCoordinates",
    "-Orientation", "-ImageWidth", "-ImageHeight", "-Duration", "-Rotation",
]


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def parse_location(d: dict) -> tuple[float | None, float | None, float | None]:
    lat, lon, alt = _num(d.get("GPSLatitude")), _num(d.get("GPSLongitude")), _num(d.get("GPSAltitude"))
    if (lat is None or lon is None) and d.get("GPSCoordinates"):
        parts = str(d["GPSCoordinates"]).replace(",", " ").split()
        if len(parts) >= 2:
            lat, lon = _num(parts[0]), _num(parts[1])
            if len(parts) >= 3:
                alt = _num(parts[2])
    if lat is None or lon is None or (lat == 0 and lon == 0):
        return None, None, None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None, None, None
    return lat, lon, alt


def _valid_date(s) -> str | None:
    if not s or not isinstance(s, str):
        return None
    s = s.strip()
    # 0000: vacía; 1904-01-01: cero de QuickTime; 1970-01-01 00:00:00: cero Unix
    if s.startswith(("0000", "1904:01:01")) or s.startswith("1970:01:01 00:00:00") or len(s) < 10:
        return None
    return s


SCAN_BASE = ["-j", "-n", "-fast", "-q", "-q", "-charset", "filename=utf8", "-api", "QuickTimeUTC=1",
             "-api", "LargeFileSupport=1", *SCAN_TAGS]


def _run_once(args: list[str]) -> bytes:
    p = subprocess.run([EXIFTOOL, "-@", "-"], input="\n".join(args).encode("utf-8"), capture_output=True)
    return p.stdout


def _scan_parallel(paths: list[str], progress, chunk: int, workers: int) -> list[dict]:
    """Varios exiftool a la vez: en remoto el tiempo se va en esperar a la red."""
    def run(part):
        try:
            return json.loads(_run_once(SCAN_BASE + part) or b"[]")
        except json.JSONDecodeError:
            res = []
            for p in part:
                try:
                    res.extend(json.loads(_run_once(SCAN_BASE + [p]) or b"[]"))
                except json.JSONDecodeError:
                    res.append({"SourceFile": p})
            return res
    chunks = [paths[i:i + chunk] for i in range(0, len(paths), chunk)]
    result, done = [], 0
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(run, c): len(c) for c in chunks}
        for f in as_completed(futs):
            result.extend(f.result())
            done += futs[f]
            if progress:
                progress(done, len(paths))
    return result


def scan_files(paths: list[str], progress=None, chunk: int = 150, workers: int = 1) -> list[dict]:
    """Lee los metadatos de `paths`. Devuelve dicts crudos de exiftool."""
    paths = [p for p in paths if "\n" not in p and "\r" not in p]
    if workers > 1 and len(paths) > chunk:
        return _scan_parallel(paths, progress, chunk, workers)
    result: list[dict] = []
    for i in range(0, len(paths), chunk):
        part = paths[i:i + chunk]
        args = ["-j", "-n", "-fast", "-q", "-q", "-api", "QuickTimeUTC=1", "-api", "LargeFileSupport=1", *SCAN_TAGS, *part]
        with POOL.get() as et:
            out, _err = et.run(args)
        if out.strip():
            try:
                result.extend(json.loads(out))
            except json.JSONDecodeError:
                # Un fichero corrupto no debe tumbar el bloque entero: uno a uno.
                for p in part:
                    with POOL.get() as et:
                        o, _ = et.run(args[: -len(part)] + [p])
                    try:
                        result.extend(json.loads(o or b"[]"))
                    except json.JSONDecodeError:
                        result.append({"SourceFile": p})
        if progress:
            progress(min(i + chunk, len(paths)), len(paths))
    return result


def normalize(d: dict) -> dict:
    """De la salida de exiftool a los campos que usa la aplicación."""
    path = d["SourceFile"]
    lat, lon, alt = parse_location(d)
    date = _valid_date(d.get("DateTimeOriginal")) or _valid_date(d.get("CreateDate"))
    date_src = "exif" if date else "file"
    if not date:
        date = _valid_date(d.get("FileModifyDate"))
    if date:
        date = date[:19]  # sin zona horaria: "YYYY:MM:DD HH:MM:SS"
    return {
        "path": path,
        "name": os.path.basename(path),
        "kind": kind_of(path),
        "ext": ext_of(path),
        "size": int(d.get("FileSize") or 0),
        "date": date,
        "date_src": date_src,
        "lat": lat, "lon": lon, "alt": alt,
        "orientation": int(_num(d.get("Orientation")) or 1),
        "w": int(_num(d.get("ImageWidth")) or 0),
        "h": int(_num(d.get("ImageHeight")) or 0),
        "duration": _num(d.get("Duration")),
        "writable": ext_of(path) in WRITABLE_EXT,
    }


def read_one(path: str) -> dict:
    d = scan_files([path])
    if not d:
        raise ExifToolError(f"No se pudo leer {path}")
    return normalize(d[0])


def snapshot(path: str) -> dict:
    """Todas las etiquetas de ubicación actuales, con grupo y valor sin convertir."""
    out, _ = POOL.run(["-j", "-n", "-G1", "-a", *SNAPSHOT_TAGS, path])
    try:
        data = json.loads(out or b"[]")
    except json.JSONDecodeError:
        return {}
    if not data:
        return {}
    tags = {k: v for k, v in data[0].items() if k != "SourceFile"}
    return tags


def _check_write(out: bytes, err: str, path: str):
    text = out.decode("utf-8", "replace")
    if "1 image files updated" in text or "1 image files unchanged" in text:
        return
    msg = err or text.strip() or "exiftool no actualizó el fichero"
    raise ExifToolError(msg.replace(path, os.path.basename(path)))


def _fmt(v: float) -> str:
    return f"{v:.7f}".rstrip("0").rstrip(".")


def write_location(path: str, lat: float, lon: float, before_tags: dict):
    """Pone la ubicación. Quita la altitud (ya no corresponde al nuevo sitio)."""
    e = ext_of(path)
    if e not in WRITABLE_EXT:
        raise ExifToolError(f"No se puede escribir GPS en ficheros .{e}")
    args = ["-P", "-overwrite_original", "-m"]
    if e in QUICKTIME_EXT:
        coords = f"{_fmt(lat)}, {_fmt(lon)}"
        args += [
            "-XMP-exif:GPSAltitude=", "-XMP-exif:GPSAltitudeRef=",
            f"-Keys:GPSCoordinates={coords}", f"-UserData:GPSCoordinates={coords}",
        ]
        if "ItemList:GPSCoordinates" in before_tags:
            args.append(f"-ItemList:GPSCoordinates={coords}")
    else:
        args += [
            "-GPS:GPSAltitude=", "-GPS:GPSAltitudeRef=",
            "-XMP-exif:GPSAltitude=", "-XMP-exif:GPSAltitudeRef=",
            f"-GPS:GPSLatitude={_fmt(abs(lat))}", f"-GPS:GPSLatitudeRef={'N' if lat >= 0 else 'S'}",
            f"-GPS:GPSLongitude={_fmt(abs(lon))}", f"-GPS:GPSLongitudeRef={'E' if lon >= 0 else 'W'}",
        ]
    if any(k.startswith("XMP-exif:GPSL") for k in before_tags):
        args += [f"-XMP-exif:GPSLatitude={_fmt(lat)}", f"-XMP-exif:GPSLongitude={_fmt(lon)}"]
    args.append(path)
    out, err = POOL.run(args)
    _check_write(out, err, path)


def remove_location(path: str):
    e = ext_of(path)
    if e not in WRITABLE_EXT:
        raise ExifToolError(f"No se puede escribir GPS en ficheros .{e}")
    out, err = POOL.run(["-P", "-overwrite_original", "-m", *DELETE_ARGS, path])
    _check_write(out, err, path)


def restore_tags(path: str, tags: dict):
    """Deja las etiquetas de ubicación exactamente como en `tags` (instantánea previa)."""
    args = ["-P", "-overwrite_original", "-m", *DELETE_ARGS]
    for k, v in tags.items():
        if isinstance(v, str) and (v.startswith("(Binary data") or v.startswith("base64:")):
            continue
        if isinstance(v, list):
            v = ", ".join(str(x) for x in v)
        args.append(f"-{k}#={v}")
    args.append(path)
    out, err = POOL.run(args)
    _check_write(out, err, path)


def extract_binary(path: str, tag: str) -> bytes:
    out, _ = POOL.run(["-b", f"-{tag}", path])
    return out


class ScanCache:
    """Metadatos ya leídos, por ruta + tamaño + fecha de modificación (abrir de nuevo es inmediato)."""

    def __init__(self, path: str):
        self.path = path
        self.lock = threading.Lock()
        with self.lock, sqlite3.connect(self.path, timeout=30) as c:
            c.execute("CREATE TABLE IF NOT EXISTS meta_v1 (path TEXT PRIMARY KEY, size INTEGER, mtime REAL, data TEXT)")

    def get_many(self, files: list[tuple[str, float, int]]) -> dict[str, dict]:
        rows = {}
        with self.lock, sqlite3.connect(self.path, timeout=30) as c:
            for i in range(0, len(files), 500):
                part = [f[0] for f in files[i:i + 500]]
                q = f"SELECT path, size, mtime, data FROM meta_v1 WHERE path IN ({','.join('?' * len(part))})"
                for p, sz, mt, d in c.execute(q, part):
                    rows[p] = (sz, mt, d)
        out = {}
        for p, mt, sz in files:
            hit = rows.get(p)
            if hit and hit[0] == sz and abs(hit[1] - mt) < 1e-3:
                out[p] = json.loads(hit[2])
        return out

    def put_many(self, rows: list[tuple[str, int, float, dict]]):
        if not rows:
            return
        with self.lock, sqlite3.connect(self.path, timeout=30) as c:
            c.executemany("INSERT OR REPLACE INTO meta_v1 VALUES (?, ?, ?, ?)",
                          [(p, sz, mt, json.dumps(it)) for p, sz, mt, it in rows])

    def forget(self, paths: list[str]):
        with self.lock, sqlite3.connect(self.path, timeout=30) as c:
            c.executemany("DELETE FROM meta_v1 WHERE path = ?", [(p,) for p in paths])


CACHE = ScanCache(os.path.join(CACHE_DIR, "metadatos.sqlite"))
