"""Miniaturas y vistas previas (con caché en disco)."""
from __future__ import annotations

import hashlib
import io
import os
import subprocess
import threading

from PIL import Image, ImageOps

from . import exif
from .paths import CACHE_DIR, is_remote

try:
    import pillow_heif

    pillow_heif.register_heif_opener()
    HEIF = True
except Exception:  # pragma: no cover
    HEIF = False

THUMB = 256
MID = 640       # miniaturas grandes del mosaico de la lista
PREVIEW = 2560
SIZES = {"thumb": THUMB, "mid": MID, "preview": PREVIEW}
BROWSER_IMAGE_EXT = {"jpg", "jpeg", "jpe", "png", "webp", "gif", "avif"}
BROWSER_VIDEO_EXT = {"mp4", "m4v", "webm", "mov"}

_TRANSPOSE = {
    2: [Image.Transpose.FLIP_LEFT_RIGHT],
    3: [Image.Transpose.ROTATE_180],
    4: [Image.Transpose.FLIP_TOP_BOTTOM],
    5: [Image.Transpose.TRANSPOSE],
    6: [Image.Transpose.ROTATE_270],
    7: [Image.Transpose.TRANSVERSE],
    8: [Image.Transpose.ROTATE_90],
}
# Limita el trabajo simultáneo sobre ficheros remotos (red) y locales.
_SEM = threading.BoundedSemaphore(4)
_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


def _lock_for(key: str) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(key, threading.Lock())


def _cache_path(kind: str, item: dict) -> str:
    key = f"{item['path']}|{item.get('mtime', 0)}|{kind}"  # sin tamaño: cambiar el GPS no cambia la imagen
    h = hashlib.sha1(key.encode()).hexdigest()
    d = os.path.join(CACHE_DIR, kind, h[:2])
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, h + ".jpg")


def _orient(img: Image.Image, orientation: int) -> Image.Image:
    for t in _TRANSPOSE.get(orientation, []):
        img = img.transpose(t)
    return img


def _trim_bars(img: Image.Image) -> Image.Image:
    """Quita las bandas negras simétricas de las miniaturas EXIF 4:3 de fotos 16:9."""
    g = img.convert("L").point(lambda p: 255 if p > 20 else 0)
    box = g.getbbox()
    if not box:
        return img
    w, h = img.size
    l, t, r, b = box
    if l <= 2 and r >= w - 2 and t > h * 0.04 and abs(t - (h - b)) <= 3:
        return img.crop((0, t, w, b))
    if t <= 2 and b >= h - 2 and l > w * 0.04 and abs(l - (w - r)) <= 3:
        return img.crop((l, 0, r, h))
    return img


def _to_jpeg(img: Image.Image, size: int, quality: int = 82) -> bytes:
    if img.mode not in ("RGB", "L"):
        bg = Image.new("RGB", img.size, (255, 255, 255))
        try:
            bg.paste(img, mask=img.convert("RGBA").split()[-1])
            img = bg
        except Exception:
            img = img.convert("RGB")
    img.thumbnail((size, size), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=quality, optimize=True)
    return buf.getvalue()


def _embedded(item: dict, tags: list[str], min_side: int) -> Image.Image | None:
    for tag in tags:
        data = exif.extract_binary(item["path"], tag)
        if len(data) < 500:
            continue
        try:
            img = Image.open(io.BytesIO(data))
            img.load()
        except Exception:
            continue
        if max(img.size) >= min_side:
            return _orient(img, item.get("orientation", 1))
    return None


def _open_full(item: dict, size: int) -> Image.Image:
    img = Image.open(item["path"])
    if img.format == "JPEG":
        img.draft("RGB", (size, size))
    img.load()
    return ImageOps.exif_transpose(img)


def _video_frame(item: dict, size: int) -> Image.Image | None:
    for ss in ("1", "0"):
        try:
            p = subprocess.run(
                ["ffmpeg", "-v", "error", "-ss", ss, "-i", item["path"], "-frames:v", "1",
                 "-vf", f"scale={size}:{size}:force_original_aspect_ratio=decrease",
                 "-f", "image2pipe", "-c:v", "mjpeg", "pipe:1"],
                capture_output=True, timeout=60,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        if p.returncode == 0 and len(p.stdout) > 500:
            img = Image.open(io.BytesIO(p.stdout))
            img.load()
            return img
    return None


def _render(item: dict, size: int) -> bytes | None:
    ext = item["ext"]
    if item["kind"] == "video":
        img = _video_frame(item, size)
        return _to_jpeg(img, size) if img else None
    img = None
    remote = is_remote(item["path"])
    if ext in exif.RAW_EXT:
        tags = ["ThumbnailImage", "PreviewImage", "JpgFromRaw"] if size <= THUMB else \
            ["PreviewImage", "JpgFromRaw", "ThumbnailImage"] if size <= MID else \
            ["JpgFromRaw", "PreviewImage", "OtherImage", "ThumbnailImage"]
        img = _embedded(item, tags, 120)
    elif remote and ext in ("jpg", "jpeg", "jpe", "tif", "tiff") and size <= MID:
        # En remoto, una imagen incrustada evita descargar el fichero entero
        # (la miniatura EXIF basta para 256; para 640 solo sirve una vista previa de cámara).
        if size <= THUMB:
            img = _embedded(item, ["ThumbnailImage"], 120)
        else:
            img = _embedded(item, ["PreviewImage"], int(size * 0.75))
        if img is not None:
            img = _trim_bars(img)
    if img is None:
        try:
            img = _open_full(item, size)
        except Exception:
            img = _embedded(item, ["ThumbnailImage", "PreviewImage"], 64)
    return _to_jpeg(img, size) if img is not None else None


def get_image(item: dict, kind: str) -> str | None:
    """Ruta en caché de la miniatura (`thumb`, `mid`) o vista previa (`preview`)."""
    size = SIZES[kind]
    cp = _cache_path(kind, item)
    if os.path.exists(cp):
        return cp
    with _lock_for(cp):
        if os.path.exists(cp):
            return cp
        with _SEM:
            data = _render(item, size)
        if not data:
            return None
        tmp = cp + ".tmp"
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, cp)
        return cp


def browser_can_show(item: dict) -> bool:
    if item["kind"] == "video":
        return item["ext"] in BROWSER_VIDEO_EXT
    return item["ext"] in BROWSER_IMAGE_EXT
