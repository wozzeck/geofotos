"""Cambios de ubicación: trabajos en segundo plano y registro (log) para revertir.

Cada fichero modificado deja una línea JSON en `~/.local/share/geofotos/cambios.jsonl`
con la instantánea completa de sus etiquetas de ubicación antes del cambio.
"""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from datetime import datetime

from . import exif
from .paths import CACHE_DIR, DATA_DIR, GIO, GVFS_DIR, gvfs_uri

LOG_PATH = os.path.join(DATA_DIR, "cambios.jsonl")
_log_lock = threading.Lock()
_file_locks: dict[str, threading.Lock] = {}
_file_locks_guard = threading.Lock()


def _file_lock(path: str) -> threading.Lock:
    with _file_locks_guard:
        return _file_locks.setdefault(path, threading.Lock())


def _append(entry: dict):
    with _log_lock, open(LOG_PATH, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def read_log() -> list[dict]:
    if not os.path.exists(LOG_PATH):
        return []
    out = []
    with open(LOG_PATH, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    pass
    return out


def batches(limit: int = 200) -> list[dict]:
    entries = read_log()
    by: dict[str, dict] = {}
    reverted: dict[str, str] = {}
    for e in entries:
        b = by.get(e["batch"])
        if b is None:
            b = by[e["batch"]] = {
                "batch": e["batch"], "ts": e["ts"], "action": e["action"], "reverts": e.get("reverts"),
                "count": 0, "ok": 0, "errors": 0, "files": [], "dirs": set(), "to": e.get("after"),
            }
        b["count"] += 1
        b["ok" if e.get("ok") else "errors"] += 1
        if e.get("mode"):
            b.setdefault("mode", e["mode"])
        if len(b["files"]) < 6:
            b["files"].append(os.path.basename(e["path"]))
        b["dirs"].add(os.path.dirname(e["path"]))
        if e.get("reverts") and e.get("ok"):
            reverted[e["reverts"]] = e["batch"]
    res = list(by.values())[::-1][:limit]  # orden del log: lo último primero
    for b in res:
        dirs = sorted(b.pop("dirs"))
        b["dir"] = dirs[0] if len(dirs) == 1 else f"{len(dirs)} carpetas"
        b["reverted_by"] = reverted.get(b["batch"])
        if b["action"] != "set":
            b["to"] = None
    return res


def _loc(item_or_snap) -> dict | None:
    if not item_or_snap or item_or_snap.get("lat") is None:
        return None
    return {"lat": item_or_snap["lat"], "lon": item_or_snap["lon"], "alt": item_or_snap.get("alt")}


def _same(a: dict | None, b: dict | None) -> bool:
    if a is None or b is None:
        return a is None and b is None
    return math.isclose(a["lat"], b["lat"], abs_tol=2e-6) and math.isclose(a["lon"], b["lon"], abs_tol=2e-6)


class Job:
    def __init__(self, total: int):
        self.id = uuid.uuid4().hex[:12]
        self.total = total
        self.done = 0
        self.results: list[dict] = []
        self.finished = False
        self.error: str | None = None
        self.batch = uuid.uuid4().hex[:12]
        self.created = time.time()
        self.extra: dict = {}

    def status(self, since: int = 0) -> dict:
        return {
            "id": self.id, "total": self.total, "done": self.done, "finished": self.finished,
            "error": self.error, "batch": self.batch, "results": self.results[since:], **self.extra,
        }


JOBS: dict[str, Job] = {}


def _start(job: Job, fn):
    JOBS[job.id] = job

    def run():
        try:
            fn()
        except Exception as e:  # pragma: no cover
            job.error = str(e)
        finally:
            job.finished = True
    threading.Thread(target=run, daemon=True).start()
    # Limpieza de trabajos viejos.
    for k, j in list(JOBS.items()):
        if j.finished and time.time() - j.created > 3600:
            JOBS.pop(k, None)
    return job


def _via_copy(path: str) -> str | None:
    """URI del fichero si hay que editarlo en una copia local y subirlo entero, o None.

    WebDAV por GVFS (gvfsd-dav 1.54): cada escritura de exiftool por FUSE deja una conexión
    HTTP sin liberar (al reabrir el fichero en lectura/escritura para conservar la fecha);
    hacia la 30.ª el montaje entero se bloquea. `gio copy` hace un solo GET y un solo PUT
    (atómico en el servidor) y se puede cortar con un tiempo límite.
    """
    if not path.startswith(GVFS_DIR + "/"):
        return None
    mount = path[len(GVFS_DIR) + 1:].split("/", 1)[0]
    return gvfs_uri(path) if mount.startswith(("dav:", "dav+sd:")) else None


class RemoteTimeout(RuntimeError):
    pass


def _gio(args: list[str], timeout: float) -> tuple[int, str]:
    """Ejecuta gio con un tiempo límite (un montaje GVFS colgado no debe bloquear la aplicación)."""
    try:
        p = subprocess.run([GIO, *args], capture_output=True, text=True, timeout=timeout,
                           stdin=subprocess.DEVNULL, env=dict(os.environ, LANG="C", LC_ALL="C", LANGUAGE="C"))
    except subprocess.TimeoutExpired:
        raise RemoteTimeout("El servidor remoto no responde: el montaje GVFS parece colgado. "
                            "Se puede reiniciar con gio mount -u -f <url> y volver a montar.") from None
    return p.returncode, (p.stderr or p.stdout or "").strip()


def _gio_copy(src: str, dst: str, size: int):
    rc, out = _gio(["copy", src, dst], 60 + size / 300_000)  # al menos 0,3 MB/s
    if rc != 0:
        raise RuntimeError(out or "gio copy falló")


def _apply_one(path: str, action: str, batch: str, lat=None, lon=None, restore=None, reverts=None) -> dict:
    """Aplica un cambio a un fichero y lo registra. Devuelve el estado nuevo."""
    with _file_lock(path):
        entry = {
            "ts": datetime.now().astimezone().isoformat(timespec="seconds"), "batch": batch, "action": action,
            "path": path, "uri": gvfs_uri(path), "reverts": reverts,
        }
        uri = _via_copy(path)
        tmpdir = None
        try:
            st = os.stat(path)
            work = path
            if uri:
                os.makedirs(os.path.join(CACHE_DIR, "tmp"), exist_ok=True)
                tmpdir = tempfile.mkdtemp(dir=os.path.join(CACHE_DIR, "tmp"))
                work = os.path.join(tmpdir, os.path.basename(path))  # mismo nombre: exiftool mira la extensión
                _gio_copy(uri, work, st.st_size)
            before_item = exif.read_one(work)
            tags = exif.snapshot(work)
            entry["before"] = {**(_loc(before_item) or {"lat": None, "lon": None, "alt": None}), "tags": tags}
            if action == "set":
                exif.write_location(work, lat, lon, tags)
            elif action == "remove":
                exif.remove_location(work)
            elif action == "revert":
                exif.restore_tags(work, restore or {})
            if uri:
                after = exif.read_one(work)
                _gio_copy(work, uri, os.path.getsize(work))
                after.update(path=path, name=os.path.basename(path))
            else:
                try:  # exiftool -P conserva el mtime sólo al segundo; dejarlo exacto
                    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
                except OSError:
                    pass
                after = exif.read_one(path)
            try:
                st2 = os.stat(path)
                exif.CACHE.put_many([(path, st2.st_size, st2.st_mtime, after)])
            except OSError:
                pass
            entry["after"] = _loc(after)
            entry["ok"] = True
            _append(entry)
            return {"ok": True, "item": after}
        except Exception as e:
            entry["ok"] = False
            entry["error"] = str(e)
            if "before" in entry:
                _append(entry)
            return {"ok": False, "error": str(e)}
        finally:
            if tmpdir:
                shutil.rmtree(tmpdir, ignore_errors=True)


def start_change(paths: list[str], action: str, lat=None, lon=None) -> Job:
    job = Job(len(paths))

    def work():
        for p in paths:
            r = _apply_one(p, action, job.batch, lat=lat, lon=lon)
            r["path"] = p
            job.results.append(r)
            job.done += 1
    return _start(job, work)


def start_revert(batch: str, force: bool = False) -> Job:
    # Un borrado no se revierte desde aquí: se recupera de la papelera.
    entries = [e for e in read_log() if e["batch"] == batch and e.get("ok") and e.get("action") != "delete"]
    # Si un fichero aparece varias veces en el lote, manda su primer estado.
    seen, todo = set(), []
    for e in entries:
        if e["path"] not in seen:
            seen.add(e["path"])
            todo.append(e)
    job = Job(len(todo))
    job.extra["reverts"] = batch

    def work():
        for e in todo:
            p = e["path"]
            if not os.path.exists(p):
                job.results.append({"ok": False, "path": p, "error": "No accesible (¿carpeta remota sin montar?)"})
                job.done += 1
                continue
            if not force:
                try:
                    cur = _loc(exif.read_one(p))
                except Exception as ex:
                    cur = None
                    job.results.append({"ok": False, "path": p, "error": str(ex)})
                    job.done += 1
                    continue
                if not _same(cur, e.get("after")):
                    job.results.append({"ok": False, "path": p, "conflict": True,
                                        "error": "La ubicación ha cambiado después de este lote"})
                    job.done += 1
                    continue
            r = _apply_one(p, "revert", job.batch, restore=e["before"].get("tags") or {}, reverts=batch)
            r["path"] = p
            job.results.append(r)
            job.done += 1
    return _start(job, work)


# ------------------------------------------------------------------- borrar

_NEXTCLOUD = re.compile(r"/remote\.php/(?:dav/files/[^/]+|webdav)(?:/|$)")
_NO_TRASH = re.compile(r"not supported|trash director", re.I)


def delete_mode(path: str) -> str:
    """Adónde iría el fichero al borrarlo.

    «trash»: papelera del sistema (`gio trash`; si el sistema de ficheros no la admite, se avisa).
    «nextcloud»: un DELETE por WebDAV, que Nextcloud guarda en «Archivos eliminados».
    «permanent»: otros montajes GVFS (SFTP, SMB, FTP, WebDAV genérico) no tienen papelera.
    """
    uri = gvfs_uri(path)
    if uri is None:
        return "trash"
    if _via_copy(path) and _NEXTCLOUD.search(uri):
        return "nextcloud"
    return "permanent"


def _delete_one(path: str, batch: str, hard: bool, loc: dict | None) -> dict:
    with _file_lock(path):
        mode = "permanent" if hard else delete_mode(path)
        if mode == "permanent" and not hard:
            return {"ok": False, "no_trash": True, "error": "El servidor no tiene papelera"}
        uri = gvfs_uri(path)
        entry = {"ts": datetime.now().astimezone().isoformat(timespec="seconds"), "batch": batch,
                 "action": "delete", "mode": mode, "path": path, "uri": uri, "before": loc}
        try:
            if not os.path.lexists(path):
                raise FileNotFoundError("Ya no existe")
            if mode == "trash":
                rc, out = _gio(["trash", path], 120)
                if rc != 0 and os.path.lexists(path):
                    if _NO_TRASH.search(out):
                        return {"ok": False, "no_trash": True, "error": out.splitlines()[-1]}
                    raise RuntimeError(out or "gio trash falló")
            elif uri:  # por el demonio de GVFS, no por FUSE
                rc, out = _gio(["remove", uri], 120)
                if rc != 0:
                    raise RuntimeError(out or "gio remove falló")
            else:
                os.remove(path)
            exif.CACHE.forget([path])
            entry["ok"] = True
            _append(entry)
            return {"ok": True, "deleted": True, "mode": mode}
        except Exception as e:
            entry["ok"] = False
            entry["error"] = str(e)
            _append(entry)
            return {"ok": False, "error": str(e)}


def start_delete(soft: list[tuple[str, dict | None]], hard: list[tuple[str, dict | None]] = ()) -> Job:
    """Borra ficheros. `soft`: a la papelera (o la de Nextcloud); los que no pueden ir vuelven con
    `no_trash` sin tocarse. `hard`: definitivamente (sólo los que el usuario ha confirmado)."""
    todo = [(p, loc, False) for p, loc in soft] + [(p, loc, True) for p, loc in hard]
    job = Job(len(todo))

    def work():
        for p, loc, h in todo:
            r = _delete_one(p, job.batch, h, loc)
            r["path"] = p
            job.results.append(r)
            job.done += 1
    return _start(job, work)
