"""Arranque: servidor local + ventana de Chrome en modo aplicación.

    python -m geofotos [--port N] [--no-browser]
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request

import uvicorn

from . import exif, paths, server

STATE = os.path.join(paths.CACHE_DIR, "server.json")
PROFILE = os.path.join(paths.CACHE_DIR, "chrome-profile")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _running() -> dict | None:
    """Si ya hay una instancia, devuelve su puerto y token."""
    try:
        with open(STATE) as f:
            st = json.load(f)
        os.kill(st["pid"], 0)
        req = urllib.request.Request(f"http://127.0.0.1:{st['port']}/api/places", headers={"X-Token": st["token"]})
        urllib.request.urlopen(req, timeout=2).read()
        return st
    except Exception:
        return None


def _browser() -> list[str] | None:
    for b in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge", "brave-browser"):
        if shutil.which(b):
            return [b]
    return None


def _profile_alive() -> bool:
    flag = f"--user-data-dir={PROFILE}".encode()
    for pid in os.listdir("/proc"):
        if pid.isdigit():
            try:
                with open(f"/proc/{pid}/cmdline", "rb") as f:
                    if flag in f.read():
                        return True
            except OSError:
                pass
    return False


def open_window(url: str) -> subprocess.Popen | None:
    b = _browser()
    if not b:
        subprocess.Popen(["xdg-open", url])
        return None
    return subprocess.Popen(
        b + [f"--app={url}", f"--user-data-dir={PROFILE}", "--no-first-run", "--no-default-browser-check",
             "--class=GeoFotos", "--window-size=1500,950"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


def main():
    ap = argparse.ArgumentParser(prog="geofotos", description="Editar la ubicación de fotos y vídeos sobre un mapa")
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--no-browser", action="store_true", help="sólo el servidor (abre tú la URL)")
    ap.add_argument("carpeta", nargs="?", help="carpeta que abrir al arrancar")
    ap.add_argument("-r", "--subcarpetas", action="store_true", help="incluir subcarpetas")
    args = ap.parse_args()

    for tool in ("exiftool", "ffmpeg", "gio"):
        if not shutil.which(tool):
            print(f"Aviso: falta «{tool}» ({'imprescindible' if tool == 'exiftool' else 'opcional'})", file=sys.stderr)
    if not shutil.which("exiftool"):
        sys.exit("Instala exiftool: sudo apt install libimage-exiftool-perl")

    query = ""
    if args.carpeta:
        query = "?dir=" + urllib.parse.quote(os.path.abspath(args.carpeta)) + ("&rec=1" if args.subcarpetas else "")
    st = _running()
    if st and not args.no_browser:
        open_window(f"http://127.0.0.1:{st['port']}/{query}")
        return

    port = args.port or _free_port()
    server.ALLOWED_HOSTS.update({f"127.0.0.1:{port}", f"localhost:{port}"})
    with open(STATE, "w") as f:
        json.dump({"pid": os.getpid(), "port": port, "token": server.TOKEN}, f)
    os.chmod(STATE, 0o600)

    cfg = uvicorn.Config(server.app, host="127.0.0.1", port=port, log_level="warning", access_log=False)
    srv = uvicorn.Server(cfg)
    t = threading.Thread(target=srv.run, daemon=True)
    t.start()
    while not srv.started:
        if not t.is_alive():
            sys.exit(f"No se pudo abrir el puerto {port}")
        time.sleep(0.05)
    url = f"http://127.0.0.1:{port}/"
    print(f"GeoFotos en {url}", flush=True)

    # exiftool -stay_open no termina al morir su padre: cerrar el pool también con kill o al cerrar sesión.
    def _stop(signum, frame):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGHUP, _stop)
    try:
        if args.no_browser:
            t.join()
        else:
            win = open_window(url + query)
            if win is None:
                t.join()
            else:
                win.wait()
                # Si Chrome ya tenía abierto nuestro perfil, el proceso lanzado sale enseguida:
                # el servidor sigue mientras quede alguna ventana de GeoFotos.
                while _profile_alive():
                    time.sleep(3)
    except KeyboardInterrupt:
        pass
    finally:
        srv.should_exit = True
        exif.POOL.close()
        try:
            os.remove(STATE)
        except OSError:
            pass


if __name__ == "__main__":
    main()
