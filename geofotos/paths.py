"""Rutas de la aplicación, detección de sistemas de ficheros remotos y montajes GVFS."""
from __future__ import annotations

import os
import re
import subprocess
import threading
import time
import uuid
from urllib.parse import quote, unquote

HOME = os.path.expanduser("~")
CACHE_DIR = os.path.join(os.environ.get("XDG_CACHE_HOME", os.path.join(HOME, ".cache")), "geofotos")
DATA_DIR = os.path.join(os.environ.get("XDG_DATA_HOME", os.path.join(HOME, ".local", "share")), "geofotos")
os.makedirs(CACHE_DIR, exist_ok=True)
os.makedirs(DATA_DIR, exist_ok=True)
GVFS_DIR = f"/run/user/{os.getuid()}/gvfs"
GIO = os.environ.get("GEOFOTOS_GIO", "gio")

REMOTE_FS = {"cifs", "smb3", "smbfs", "nfs", "nfs4", "davfs", "sshfs", "9p", "afpfs"}


def _mounts() -> list[tuple[str, str]]:
    res = []
    try:
        with open("/proc/self/mounts") as f:
            for line in f:
                parts = line.split()
                if len(parts) >= 3:
                    mp = re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), parts[1])
                    res.append((mp, parts[2]))
    except OSError:
        pass
    res.sort(key=lambda m: len(m[0]), reverse=True)
    return res


_mount_cache: tuple[float, list] = (0.0, [])


def fs_type(path: str) -> str:
    global _mount_cache
    if time.time() - _mount_cache[0] > 10:
        _mount_cache = (time.time(), _mounts())
    for mp, t in _mount_cache[1]:
        if path == mp or path.startswith(mp.rstrip("/") + "/"):
            return t
    return ""


def is_remote(path: str) -> bool:
    t = fs_type(path)
    return t in REMOTE_FS or t.startswith("fuse")


def gvfs_uri(path: str) -> str | None:
    """Convierte una ruta FUSE de GVFS en su URI (sftp://, smb://, davs://...)."""
    if not path.startswith(GVFS_DIR + "/"):
        return None
    rest = path[len(GVFS_DIR) + 1:]
    mount, _, sub = rest.partition("/")
    scheme, _, params = mount.partition(":")
    p = {}
    for kv in params.split(","):
        k, _, v = kv.partition("=")
        p[k] = unquote(v)
    user = (p["user"] + "@") if p.get("user") else ""
    host = p.get("host") or p.get("server") or ""
    port = (":" + p["port"]) if p.get("port") else ""
    prefix = p.get("prefix", "")
    if scheme == "smb-share":
        base = f"smb://{user}{host}{port}/{p.get('share', '')}"
    elif scheme == "dav":
        base = f"{'davs' if p.get('ssl') == 'true' else 'dav'}://{user}{host}{port}{prefix}"
    else:
        base = f"{scheme}://{user}{host}{port}{prefix}"
    return base.rstrip("/") + ("/" + quote(sub) if sub else "")


def describe_gvfs(name: str) -> str:
    uri = gvfs_uri(os.path.join(GVFS_DIR, name)) or name
    return uri


def places() -> list[dict]:
    res = [{"name": "Carpeta personal", "path": HOME, "icon": "home"}]
    try:
        pics = subprocess.run(["xdg-user-dir", "PICTURES"], capture_output=True, text=True, timeout=3).stdout.strip()
    except Exception:
        pics = ""
    if pics and pics != HOME and os.path.isdir(pics):
        res.append({"name": os.path.basename(pics), "path": pics, "icon": "pictures"})
    if os.path.isdir(GVFS_DIR):
        for n in sorted(os.listdir(GVFS_DIR)):
            res.append({"name": describe_gvfs(n), "path": os.path.join(GVFS_DIR, n), "icon": "remote"})
    for mp, t in _mounts():
        if (t in REMOTE_FS or t in ("fuse.sshfs", "fuse.rclone")) and not mp.startswith(GVFS_DIR):
            res.append({"name": f"{mp} ({t})", "path": mp, "icon": "remote"})
    return res


# ---------------------------------------------------------------- gio mount

class MountJob:
    """`gio mount URL` con las preguntas (usuario, contraseña, huella...) reenviadas a la interfaz."""

    def __init__(self, url: str):
        self.id = uuid.uuid4().hex[:12]
        self.url = url
        self.output = ""
        self.state = "running"  # running | prompt | done | error
        self.path: str | None = None
        self.error: str | None = None
        self.last_output = time.time()
        env = dict(os.environ, LANG="C", LC_ALL="C", LANGUAGE="C")
        self.proc = subprocess.Popen(
            [GIO, "mount", url], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, env=env,
        )
        threading.Thread(target=self._reader, daemon=True).start()

    def _reader(self):
        fd = self.proc.stdout.fileno()
        while True:
            chunk = os.read(fd, 4096)
            if not chunk:
                break
            self.output += chunk.decode("utf-8", "replace")
            self.last_output = time.time()
        rc = self.proc.wait()
        already = "already mounted" in self.output.lower()
        if rc == 0 or already:
            self.path = local_path_of(self.url)
            if self.path:
                self.state = "done"
            else:
                self.state = "error"
                self.error = "Montado, pero GVFS no ofrece ruta local (¿falta gvfs-fuse?)"
        else:
            self.state = "error"
            self.error = self.output.strip().splitlines()[-1] if self.output.strip() else f"gio mount salió con {rc}"

    def status(self) -> dict:
        prompt = None
        if self.state == "running" and time.time() - self.last_output > 0.3:
            tail = self.output.rstrip(" ")
            if tail.endswith(":") or tail.endswith("?") or tail.endswith("]"):
                # Última pregunta pendiente (con sus opciones si las hay).
                block = self.output.split("\n\n")[-1].strip()
                prompt = block[-600:]
        return {
            "id": self.id, "state": "prompt" if prompt else self.state, "prompt": prompt,
            "secret": bool(prompt and re.search(r"password|passphrase|contraseña", prompt.splitlines()[-1], re.I)),
            "path": self.path, "error": self.error,
        }

    def answer(self, text: str):
        self.output += "\n"
        self.last_output = time.time()
        self.proc.stdin.write((text + "\n").encode())
        self.proc.stdin.flush()

    def cancel(self):
        if self.proc.poll() is None:
            self.proc.kill()
        self.state = "error"
        self.error = "Cancelado"


MOUNT_JOBS: dict[str, MountJob] = {}


def local_path_of(url: str) -> str | None:
    try:
        out = subprocess.run([GIO, "info", url], capture_output=True, text=True, timeout=20,
                             env=dict(os.environ, LANG="C", LC_ALL="C", LANGUAGE="C")).stdout
    except Exception:
        return None
    for line in out.splitlines():
        if line.startswith("local path:"):
            return line.split(":", 1)[1].strip()
    return None


def gio_list(path: str) -> list[tuple[str, str, int, float]] | None:
    """Listado de una carpeta GVFS con tipo, tamaño y fecha en una sola petición.

    Por FUSE, saber si cada entrada es carpeta cuesta un viaje de red (~70 ms) y GVFS los
    atiende de uno en uno; `gio list` pide todo de golpe (1.200 entradas en 0,2 s por WebDAV).
    Devuelve [(nombre, "regular"|"directory"|..., tamaño, mtime)] o None si falla.
    """
    if not path.startswith(GVFS_DIR + "/"):
        return None
    try:
        p = subprocess.run([GIO, "list", "-a", "standard::type,standard::size,time::modified,time::modified-usec", path],
                           capture_output=True, timeout=120, env=dict(os.environ, LANG="C", LC_ALL="C", LANGUAGE="C"))
    except (OSError, subprocess.TimeoutExpired):
        return None
    if p.returncode != 0:
        return None
    out = []
    for line in p.stdout.decode("utf-8", "surrogateescape").splitlines():
        parts = line.split("\t")
        if len(parts) < 3:
            continue
        name, size, typ = parts[0], parts[1], parts[2].strip("()")
        attrs = dict(a.split("=", 1) for a in " ".join(parts[3:]).split() if "=" in a)
        try:
            mt = int(attrs.get("time::modified", 0)) + int(attrs.get("time::modified-usec", 0)) / 1e6
            out.append((name, typ, int(size), mt))
        except ValueError:
            continue
    return out
