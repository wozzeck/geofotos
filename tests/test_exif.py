"""Pruebas de escritura/lectura/reversión de ubicación sobre ficheros generados."""
import json
import os
import subprocess
import time

import pytest
from PIL import Image


from geofotos import changes, exif  # noqa: E402


def _jpeg(path, gps=None, xmp=False):
    Image.new("RGB", (640, 360), (40, 120, 200)).save(path, "JPEG")
    args = ["exiftool", "-q", "-overwrite_original", "-DateTimeOriginal=2024:05:01 10:00:00"]
    if gps:
        lat, lon, alt = gps
        args += [f"-GPSLatitude={abs(lat)}", f"-GPSLatitudeRef={'N' if lat >= 0 else 'S'}",
                 f"-GPSLongitude={abs(lon)}", f"-GPSLongitudeRef={'E' if lon >= 0 else 'W'}",
                 f"-GPSAltitude={alt}", "-GPSAltitudeRef=0", "-GPSImgDirection=123.5"]
        if xmp:
            args += [f"-XMP-exif:GPSLatitude={lat}", f"-XMP-exif:GPSLongitude={lon}"]
    subprocess.run(args + [str(path)], check=True)


def _video(path):
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=duration=2:size=320x240:rate=10",
                    "-pix_fmt", "yuv420p", str(path)], check=True)


@pytest.fixture(autouse=True)
def _log(tmp_path, monkeypatch):
    monkeypatch.setattr(changes, "LOG_PATH", str(tmp_path / "log.jsonl"))


def _wait(job):
    for _ in range(300):
        if job.finished:
            return job
        time.sleep(0.05)
    raise AssertionError("job no terminó")


def test_scan_and_set_remove_revert_jpeg(tmp_path):
    a, b = tmp_path / "a.jpg", tmp_path / "b.jpg"
    _jpeg(a)
    _jpeg(b, gps=(40.4168, -3.7038, 667), xmp=True)
    items = {i["name"]: i for i in map(exif.normalize, exif.scan_files([str(a), str(b)]))}
    assert items["a.jpg"]["lat"] is None
    assert items["b.jpg"]["lat"] == pytest.approx(40.4168, abs=1e-6)
    assert items["b.jpg"]["lon"] == pytest.approx(-3.7038, abs=1e-6)
    assert items["a.jpg"]["date"] == "2024:05:01 10:00:00"
    mtime = os.stat(b).st_mtime

    # Mover b (con XMP) a Buenos Aires: hemisferio sur y oeste.
    job = _wait(changes.start_change([str(b)], "set", lat=-34.6037, lon=-58.3816))
    assert job.results[0]["ok"], job.results
    it = exif.read_one(str(b))
    assert (it["lat"], it["lon"]) == (pytest.approx(-34.6037, abs=1e-6), pytest.approx(-58.3816, abs=1e-6))
    assert it["alt"] is None
    snap = exif.snapshot(str(b))
    assert snap["XMP-exif:GPSLatitude"] == pytest.approx(-34.6037, abs=1e-6)
    assert snap["GPS:GPSImgDirection"] == pytest.approx(123.5)
    assert os.stat(b).st_mtime == mtime  # -P conserva la fecha de modificación

    # Revertir: vuelve todo, incluida la altitud.
    rj = _wait(changes.start_revert(job.batch))
    assert rj.results[0]["ok"], rj.results
    it = exif.read_one(str(b))
    assert it["lat"] == pytest.approx(40.4168, abs=1e-6) and it["alt"] == pytest.approx(667)
    assert exif.snapshot(str(b))["XMP-exif:GPSLongitude"] == pytest.approx(-3.7038, abs=1e-6)

    # Quitar ubicación y revertir la quita.
    job2 = _wait(changes.start_change([str(b)], "remove"))
    assert job2.results[0]["ok"]
    assert exif.read_one(str(b))["lat"] is None
    assert exif.snapshot(str(b)) == {}
    _wait(changes.start_revert(job2.batch))
    assert exif.read_one(str(b))["lat"] == pytest.approx(40.4168, abs=1e-6)

    # Poner ubicación a una sin ubicación.
    job3 = _wait(changes.start_change([str(a)], "set", lat=43.2630, lon=-2.9350))
    assert job3.results[0]["ok"]
    assert exif.read_one(str(a))["lat"] == pytest.approx(43.263, abs=1e-6)


def test_revert_conflict(tmp_path):
    a = tmp_path / "a.jpg"
    _jpeg(a)
    j1 = _wait(changes.start_change([str(a)], "set", lat=1.5, lon=2.5))
    _wait(changes.start_change([str(a)], "set", lat=3.5, lon=4.5))
    rj = _wait(changes.start_revert(j1.batch))
    assert rj.results[0].get("conflict")
    rj = _wait(changes.start_revert(j1.batch, force=True))
    assert rj.results[0]["ok"]
    assert exif.read_one(str(a))["lat"] is None
    bs = changes.batches()
    assert bs[0]["action"] == "revert" and bs[-1]["reverted_by"]


@pytest.mark.parametrize("ext", ["mp4", "mov"])
def test_video(tmp_path, ext):
    v = tmp_path / f"v.{ext}"
    _video(v)
    assert exif.read_one(str(v))["lat"] is None
    j = _wait(changes.start_change([str(v)], "set", lat=-33.8688, lon=151.2093))
    assert j.results[0]["ok"], j.results
    it = exif.read_one(str(v))
    assert it["lat"] == pytest.approx(-33.8688, abs=1e-4) and it["lon"] == pytest.approx(151.2093, abs=1e-4)
    snap = exif.snapshot(str(v))
    assert "Keys:GPSCoordinates" in snap and "UserData:GPSCoordinates" in snap
    j2 = _wait(changes.start_change([str(v)], "set", lat=10, lon=20))
    _wait(changes.start_revert(j2.batch))
    assert exif.read_one(str(v))["lat"] == pytest.approx(-33.8688, abs=1e-4)
    j3 = _wait(changes.start_change([str(v)], "remove"))
    assert j3.results[0]["ok"]
    assert exif.read_one(str(v))["lat"] is None


def test_png_heic(tmp_path):
    import pillow_heif  # noqa: F401
    p, h = tmp_path / "p.png", tmp_path / "h.heic"
    Image.new("RGB", (100, 80), (200, 10, 10)).save(p)
    pillow_heif.register_heif_opener()
    Image.new("RGB", (100, 80), (10, 200, 10)).save(h)
    j = _wait(changes.start_change([str(p), str(h)], "set", lat=48.8566, lon=2.3522))
    assert all(r["ok"] for r in j.results), j.results
    for f in (p, h):
        assert exif.read_one(str(f))["lat"] == pytest.approx(48.8566, abs=1e-6)


def test_log_is_jsonl(tmp_path):
    a = tmp_path / "a.jpg"
    _jpeg(a)
    _wait(changes.start_change([str(a)], "set", lat=1, lon=1))
    lines = open(changes.LOG_PATH).read().splitlines()
    e = json.loads(lines[0])
    assert e["action"] == "set" and e["before"]["lat"] is None and e["after"]["lat"] == 1
