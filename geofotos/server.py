"""API HTTP local (127.0.0.1) de GeoFotos."""
from __future__ import annotations

import hashlib
import os
import secrets
import threading
import time

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import changes, exif, media, paths

STATIC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static")
TOKEN = os.environ.get("GEOFOTOS_TOKEN") or secrets.token_urlsafe(24)
ALLOWED_HOSTS: set[str] = set()  # se rellena al arrancar con 127.0.0.1:PUERTO y localhost:PUERTO

app = FastAPI(title="GeoFotos", docs_url=None, redoc_url=None)
app.mount("/static", StaticFiles(directory=STATIC), name="static")

# Catálogo de ficheros vistos en esta sesión: id -> item
CATALOG: dict[str, dict] = {}
SCANS: dict[str, dict] = {}


@app.middleware("http")
async def guard(request: Request, call_next):
    # Evita que otras webs (o DNS rebinding) usen la API local.
    if ALLOWED_HOSTS and request.headers.get("host") not in ALLOWED_HOSTS:
        return Response("Host no permitido", status_code=403)
    if request.url.path.startswith("/api/"):
        tok = request.headers.get("x-token") or request.query_params.get("t")
        if not tok or not secrets.compare_digest(tok, TOKEN):
            return Response("Token no válido", status_code=401)
    return await call_next(request)


def _id(path: str) -> str:
    return hashlib.sha1(path.encode()).hexdigest()[:16]


def _public(item: dict) -> dict:
    return {k: v for k, v in item.items() if k not in ("path",)} | {"rel": item.get("rel")}


def _register(norm: dict, base: str | None = None, mtime: float = 0) -> dict:
    norm["id"] = _id(norm["path"])
    norm["mtime"] = mtime
    if base:
        norm["rel"] = os.path.relpath(os.path.dirname(norm["path"]), base)
    old = CATALOG.get(norm["id"])
    if old and not base:
        norm["rel"] = old.get("rel")
    CATALOG[norm["id"]] = norm
    return norm


def _item(id_: str) -> dict:
    it = CATALOG.get(id_)
    if not it:
        raise HTTPException(404, "Elemento desconocido (vuelve a abrir la carpeta)")
    return it


@app.get("/", response_class=HTMLResponse)
def index():
    with open(os.path.join(STATIC, "index.html"), encoding="utf-8") as f:
        html = f.read()
    ver = str(int(max(os.stat(os.path.join(STATIC, f)).st_mtime for f in ("app.js", "app.css"))))
    return HTMLResponse(html.replace("__TOKEN__", TOKEN).replace("__V__", ver), headers={"Cache-Control": "no-store"})


@app.get("/api/places")
def api_places():
    return {"places": paths.places(), "home": paths.HOME}


@app.get("/api/ls")
def api_ls(path: str):
    path = os.path.abspath(os.path.expanduser(path))
    if not os.path.isdir(path):
        raise HTTPException(404, f"No existe la carpeta {path}")
    dirs, media_count = [], 0
    fast = paths.gio_list(path)
    if fast is not None:
        for name, typ, _size, _mt in fast:
            if name.startswith("."):
                continue
            if typ == "directory":
                dirs.append(name)
            elif exif.kind_of(name):
                media_count += 1
        dirs.sort(key=str.casefold)
        return {"path": path, "parent": os.path.dirname(path), "dirs": dirs, "media": media_count,
                "remote": True, "uri": paths.gvfs_uri(path)}
    try:
        with os.scandir(path) as it:
            for e in it:
                if e.name.startswith("."):
                    continue
                try:
                    if e.is_dir():
                        dirs.append(e.name)
                    elif exif.kind_of(e.name):
                        media_count += 1
                except OSError:
                    pass
    except PermissionError:
        raise HTTPException(403, f"Sin permiso para leer {path}")
    except OSError as e:
        raise HTTPException(500, str(e))
    dirs.sort(key=str.casefold)
    parent = os.path.dirname(path) if path != "/" else None
    return {"path": path, "parent": parent, "dirs": dirs, "media": media_count,
            "remote": paths.is_remote(path), "uri": paths.gvfs_uri(path)}


class ScanReq(BaseModel):
    path: str
    recursive: bool = False


def _list_media(base: str, recursive: bool, scan: dict) -> list[tuple[str, float, int]]:
    out = []
    stack = [base]
    while stack:
        d = stack.pop()
        fast = paths.gio_list(d)
        if fast is not None:
            for name, typ, size, mt in fast:
                if name.startswith("."):
                    continue
                full = os.path.join(d, name)
                if typ == "directory":
                    if recursive:
                        stack.append(full)
                elif exif.kind_of(name):
                    out.append((full, mt, size))
            scan["listed"] = len(out)
            continue
        try:
            with os.scandir(d) as it:
                for e in it:
                    if e.name.startswith("."):
                        continue
                    try:
                        if e.is_dir():
                            if recursive:
                                stack.append(e.path)
                        elif exif.kind_of(e.name):
                            st = e.stat()
                            out.append((e.path, st.st_mtime, st.st_size))
                    except OSError:
                        pass
        except OSError:
            pass
        scan["listed"] = len(out)
    return out


@app.post("/api/scan")
def api_scan(req: ScanReq):
    base = os.path.abspath(os.path.expanduser(req.path))
    if not os.path.isdir(base):
        raise HTTPException(404, f"No existe la carpeta {base}")
    sid = secrets.token_hex(6)
    scan = SCANS[sid] = {"id": sid, "phase": "listing", "listed": 0, "done": 0, "total": 0,
                         "finished": False, "error": None, "items": None, "path": base,
                         "remote": paths.is_remote(base), "uri": paths.gvfs_uri(base)}

    def work():
        try:
            files = _list_media(base, req.recursive, scan)
            scan["phase"] = "reading"
            scan["total"] = len(files)
            cached = exif.CACHE.get_many(files)
            scan["done"] = len(cached)
            misses = [f for f in files if f[0] not in cached]

            def prog(n, t):
                scan["done"] = len(cached) + n
            remote = scan["remote"]
            raw = exif.scan_files([f[0] for f in misses], progress=prog,
                                  chunk=25 if remote else 150, workers=8 if remote else 2)
            stat = {p: (mt, sz) for p, mt, sz in files}
            fresh, new_rows = {}, []
            for d in raw:
                p = d.get("SourceFile")
                if p in stat and exif.kind_of(p):
                    fresh[p] = exif.normalize(d)
                    new_rows.append((p, stat[p][1], stat[p][0], fresh[p]))
            exif.CACHE.put_many(new_rows)
            items = []
            for p, mt, _sz in files:
                n = cached.get(p) or fresh.get(p)
                if n:
                    items.append(_public(_register(dict(n), base, mt)))
            scan["items"] = items
        except Exception as e:  # pragma: no cover
            scan["error"] = str(e)
        finally:
            scan["finished"] = True
            scan["phase"] = "done"
    threading.Thread(target=work, daemon=True).start()
    return {"id": sid}


@app.get("/api/scan/{sid}")
def api_scan_status(sid: str):
    s = SCANS.get(sid)
    if not s:
        raise HTTPException(404)
    if s["finished"]:
        SCANS.pop(sid, None)
    return s


def _send_file(path: str, media_type: str | None = None, cache: bool = True):
    headers = {"Cache-Control": "private, max-age=86400" if cache else "no-store"}
    return FileResponse(path, media_type=media_type, headers=headers)


@app.get("/api/thumb/{id_}")
def api_thumb(id_: str, s: str = ""):
    it = _item(id_)
    cp = media.get_image(it, "mid" if s == "m" else "thumb")
    if not cp:
        raise HTTPException(415, "Sin miniatura")
    return _send_file(cp, "image/jpeg")


@app.get("/api/view/{id_}")
def api_view(id_: str):
    """Original si el navegador lo sabe mostrar; si no, una vista previa JPEG."""
    it = _item(id_)
    if media.browser_can_show(it):
        mt = {"mov": "video/mp4", "m4v": "video/mp4"}.get(it["ext"])
        return _send_file(it["path"], mt, cache=False)
    if it["kind"] == "video":
        raise HTTPException(415, "El navegador no puede reproducir este formato")
    cp = media.get_image(it, "preview")
    if not cp:
        raise HTTPException(415, "No se pudo generar la vista previa")
    return _send_file(cp, "image/jpeg")


@app.get("/api/item/{id_}")
def api_item(id_: str):
    it = _item(id_)
    out = _public(it)
    out["path"] = it["path"]
    out["uri"] = paths.gvfs_uri(it["path"])
    return out


class GeoReq(BaseModel):
    ids: list[str]
    lat: float | None = None
    lon: float | None = None
    remove: bool = False


@app.post("/api/geo")
def api_geo(req: GeoReq):
    items = [_item(i) for i in req.ids]
    if not items:
        raise HTTPException(400, "Nada que cambiar")
    bad = [it["name"] for it in items if not it["writable"]]
    if bad:
        raise HTTPException(400, "Formato no editable: " + ", ".join(bad[:5]))
    if req.remove:
        job = changes.start_change([it["path"] for it in items], "remove")
    else:
        if req.lat is None or req.lon is None or not (-90 <= req.lat <= 90):
            raise HTTPException(400, "Coordenadas no válidas")
        lon = ((req.lon + 180) % 360) - 180  # el mapa puede dar longitudes fuera de ±180
        job = changes.start_change([it["path"] for it in items], "set", lat=req.lat, lon=lon)
    return {"job": job.id, "batch": job.batch}


def _job_status(jid: str, since: int):
    job = changes.JOBS.get(jid)
    if not job:
        raise HTTPException(404)
    st = job.status(since)
    res = []
    for r in st["results"]:
        o = {"ok": r["ok"], "id": _id(r["path"]), "error": r.get("error"), "conflict": r.get("conflict"),
             "name": os.path.basename(r["path"]), "no_trash": r.get("no_trash"), "deleted": r.get("deleted"), "mode": r.get("mode")}
        if r.get("deleted"):
            CATALOG.pop(o["id"], None)
        if r.get("item"):
            o["item"] = _public(_register(r["item"], None, _mtime(r["path"])))
        res.append(o)
    st["results"] = res
    return st


def _mtime(p: str) -> float:
    try:
        return os.stat(p).st_mtime
    except OSError:
        return 0


@app.get("/api/jobs/{jid}")
def api_job(jid: str, since: int = 0):
    return _job_status(jid, since)


class IdsReq(BaseModel):
    ids: list[str]


@app.post("/api/delete/plan")
def api_delete_plan(req: IdsReq):
    """Adónde iría cada fichero al borrarlo, para avisar antes: papelera, Nextcloud o para siempre."""
    return {"modes": {i: changes.delete_mode(_item(i)["path"]) for i in req.ids}}


class DeleteReq(BaseModel):
    ids: list[str] = []   # a la papelera (o a «Archivos eliminados» de Nextcloud)
    hard: list[str] = []  # definitivamente: el usuario ya lo ha confirmado


def _loc(it: dict) -> dict | None:
    return {"lat": it["lat"], "lon": it["lon"], "alt": it.get("alt")} if it.get("lat") is not None else None


@app.post("/api/delete")
def api_delete(req: DeleteReq):
    soft, hard = [_item(i) for i in req.ids], [_item(i) for i in req.hard]
    if not soft and not hard:
        raise HTTPException(400, "Nada que borrar")
    job = changes.start_delete([(it["path"], _loc(it)) for it in soft], [(it["path"], _loc(it)) for it in hard])
    return {"job": job.id, "batch": job.batch}


@app.get("/api/log")
def api_log(limit: int = 200):
    return {"batches": changes.batches(limit), "path": changes.LOG_PATH}


class RevertReq(BaseModel):
    batch: str
    force: bool = False


@app.post("/api/revert")
def api_revert(req: RevertReq):
    job = changes.start_revert(req.batch, req.force)
    if job.total == 0:
        raise HTTPException(404, "Lote sin cambios aplicados")
    return {"job": job.id, "batch": job.batch}


class MountReq(BaseModel):
    url: str


@app.post("/api/mount")
def api_mount(req: MountReq):
    url = req.url.strip()
    if "://" not in url:
        raise HTTPException(400, "Escribe una URL: sftp://usuario@servidor/ruta, smb://servidor/recurso, davs://…")
    existing = paths.local_path_of(url)
    if existing and os.path.isdir(existing):
        return {"id": None, "state": "done", "path": existing}
    job = paths.MountJob(url)
    paths.MOUNT_JOBS[job.id] = job
    time.sleep(0.4)
    return job.status()


@app.get("/api/mount/{jid}")
def api_mount_status(jid: str):
    job = paths.MOUNT_JOBS.get(jid)
    if not job:
        raise HTTPException(404)
    return job.status()


class AnswerReq(BaseModel):
    text: str


@app.post("/api/mount/{jid}/answer")
def api_mount_answer(jid: str, req: AnswerReq):
    job = paths.MOUNT_JOBS.get(jid)
    if not job:
        raise HTTPException(404)
    job.answer(req.text)
    time.sleep(0.4)
    return job.status()


@app.post("/api/mount/{jid}/cancel")
def api_mount_cancel(jid: str):
    job = paths.MOUNT_JOBS.get(jid)
    if job:
        job.cancel()
    return {"ok": True}


@app.exception_handler(exif.ExifToolError)
def _exif_err(_req, exc):
    return JSONResponse({"detail": str(exc)}, status_code=500)
