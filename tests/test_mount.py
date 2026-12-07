"""El montaje remoto reenvía a la interfaz las preguntas de gio (usuario, contraseña...)."""
import importlib
import os
import stat
import time

FAKE_GIO = r'''#!/bin/sh
if [ "$1" = info ]; then
  [ -f "$STATE" ] && echo "local path: /run/fake/$(basename "$2")"
  exit 0
fi
printf 'Authentication Required\nEnter user and password for share "fotos":\nUser [x]: '
read user
printf 'Password: '
read pass
[ "$user" = ana ] && [ "$pass" = secreto ] && touch "$STATE" && exit 0
echo "gio: Permission denied"; exit 2
'''


def _setup(tmp_path, monkeypatch):
    gio = tmp_path / "gio"
    gio.write_text(FAKE_GIO)
    gio.chmod(gio.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("GEOFOTOS_GIO", str(gio))
    monkeypatch.setenv("STATE", str(tmp_path / "mounted"))
    from geofotos import paths
    return importlib.reload(paths)


def _wait(job, state, secs=5):
    for _ in range(int(secs / 0.05)):
        st = job.status()
        if st["state"] == state:
            return st
        time.sleep(0.05)
    raise AssertionError(f"esperaba {state}, está {job.status()}")


def test_prompts_ok(tmp_path, monkeypatch):
    paths = _setup(tmp_path, monkeypatch)
    job = paths.MountJob("smb://nas/fotos")
    st = _wait(job, "prompt")
    assert st["prompt"].endswith("User [x]:") and not st["secret"]
    job.answer("ana")
    st = _wait(job, "prompt")
    assert st["prompt"].endswith("Password:") and st["secret"]
    job.answer("secreto")
    st = _wait(job, "done")
    assert st["path"] == "/run/fake/fotos"


def test_prompts_wrong_password(tmp_path, monkeypatch):
    paths = _setup(tmp_path, monkeypatch)
    job = paths.MountJob("smb://nas/fotos")
    _wait(job, "prompt"); job.answer("ana")
    _wait(job, "prompt"); job.answer("mal")
    st = _wait(job, "error")
    assert "Permission denied" in st["error"]


def test_gvfs_uri():
    from geofotos import paths
    g = paths.GVFS_DIR
    assert paths.gvfs_uri(f"{g}/dav:host=n.example.org,ssl=true,prefix=%2Fremote.php%2Fdav/fotos/a b.jpg") == \
        "davs://n.example.org/remote.php/dav/fotos/a%20b.jpg"
    assert paths.gvfs_uri(f"{g}/sftp:host=nas,user=ana/home/x.jpg") == "sftp://ana@nas/home/x.jpg"
    assert paths.gvfs_uri(f"{g}/smb-share:server=nas,share=fotos/2024/x.jpg") == "smb://nas/fotos/2024/x.jpg"
    assert paths.gvfs_uri("/home/x.jpg") is None
