"""Borrar: a la papelera cuando se puede; para siempre solo si se pide expresamente."""
import os
import stat
import time

import pytest

from geofotos import changes, exif

# gio falso: «trash» mueve a $TRASH salvo los ficheros con «sinpapelera» en el nombre,
# que fallan como en un sistema de ficheros sin papelera.
FAKE_GIO = r'''#!/bin/sh
case "$1" in
  trash)
    case "$2" in *sinpapelera*) echo "gio: $2: Trashing on system internal mounts is not supported" >&2; exit 1;; esac
    mv "$2" "$TRASH/";;
  remove) echo "gio: no debería llamarse en local" >&2; exit 1;;
esac
'''


@pytest.fixture
def env(tmp_path, monkeypatch):
    gio = tmp_path / "gio"
    gio.write_text(FAKE_GIO)
    gio.chmod(gio.stat().st_mode | stat.S_IEXEC)
    trash = tmp_path / "papelera"
    trash.mkdir()
    monkeypatch.setattr(changes, "GIO", str(gio))
    monkeypatch.setenv("TRASH", str(trash))
    monkeypatch.setattr(changes, "LOG_PATH", str(tmp_path / "log.jsonl"))
    d = tmp_path / "fotos"
    d.mkdir()
    return d, trash


def _wait(job):
    for _ in range(300):
        if job.finished:
            return job
        time.sleep(0.05)
    raise AssertionError("job no terminó")


def test_trash_and_log(env):
    d, trash = env
    a = d / "a.jpg"
    a.write_bytes(b"x")
    exif.CACHE.put_many([(str(a), 1, 0.0, {"name": "a.jpg"})])
    assert changes.delete_mode(str(a)) == "trash"
    job = _wait(changes.start_delete([(str(a), {"lat": 1.0, "lon": 2.0, "alt": None})]))
    assert job.results[0]["ok"] and job.results[0]["mode"] == "trash"
    assert not a.exists() and (trash / "a.jpg").exists()
    assert exif.CACHE.get_many([(str(a), 0.0, 1)]) == {}
    b = changes.batches()[0]
    assert (b["action"], b["mode"], b["ok"]) == ("delete", "trash", 1)
    # Un borrado no se «revierte» reescribiendo etiquetas: se recupera de la papelera.
    assert changes.start_revert(job.batch).total == 0


def test_no_trash_is_not_deleted_until_confirmed(env):
    d, _ = env
    a = d / "sinpapelera.jpg"
    a.write_bytes(b"x")
    job = _wait(changes.start_delete([(str(a), None)]))
    r = job.results[0]
    assert not r["ok"] and r["no_trash"] and "not supported" in r["error"]
    assert a.exists()
    assert changes.batches() == []  # nada que registrar: no se tocó
    job = _wait(changes.start_delete([], [(str(a), None)]))
    assert job.results[0]["ok"] and job.results[0]["mode"] == "permanent"
    assert not a.exists()


def test_missing_file_is_an_error(env):
    d, _ = env
    job = _wait(changes.start_delete([(str(d / "no.jpg"), None)]))
    assert not job.results[0]["ok"] and "Ya no existe" in job.results[0]["error"]


def test_modes_by_mount():
    g = changes.GVFS_DIR
    assert changes.delete_mode(f"{g}/dav:host=nube.org,ssl=true,user=u,prefix=%2Fremote.php%2Fdav%2Ffiles%2Fu/f/a.jpg") == "nextcloud"
    assert changes.delete_mode(f"{g}/dav:host=nube.org,ssl=true,prefix=%2Fcarpeta/a.jpg") == "permanent"
    assert changes.delete_mode(f"{g}/sftp:host=nas,user=u/home/a.jpg") == "permanent"
    assert changes.delete_mode(f"{g}/smb-share:server=nas,share=fotos/a.jpg") == "permanent"
    assert changes.delete_mode(os.path.expanduser("~/Imágenes/a.jpg")) == "trash"
