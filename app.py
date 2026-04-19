from __future__ import annotations

import hashlib
import json
import logging
import mimetypes
import os
import shutil
import socket
import subprocess
import threading
import time
import traceback
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any
from urllib.parse import quote
from uuid import uuid4

from flask import Flask, abort, jsonify, render_template, request, send_file
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer, make_server
from socketserver import ThreadingMixIn

APP_DIR = Path(__file__).resolve().parent
CONFIG_PATH = APP_DIR / "config.json"
INDEX_CACHE_PATH = APP_DIR / "index_cache.json"
LOG_PATH = APP_DIR / "log.txt"
LAN_SHARE_PATH = APP_DIR / "lan_share_state.json"
CACHE_ROOT = APP_DIR / ".cache"
THUMB_ROOT = CACHE_ROOT / "thumbs"
SHARE_CACHE_ROOT = CACHE_ROOT / "share"

DEFAULT_CONFIG = {
    "host": "127.0.0.1",
    "listen_host": "0.0.0.0",
    "port": 1111,
    "albums": [
        {"id": "dcim", "name": "DCIM", "path": "/sdcard/DCIM", "type": "external"},
        {"id": "internal-picture", "name": "内部相册", "path": "/sdcard/Picture", "type": "internal"},
    ],
    "thumb_dir_name": ".cache",
    "share_cache_dir_name": ".xlce_share_cache",
    "thumb_workers": 4,
    "thumb_max_size": 360,
    "scan_interval_seconds": 5,
    "delete_to_trash": False,
    "export_dir": "/sdcard/Pictures/xlce",
    "default_internal_image_format": "avif",
    "default_internal_video_format": "mp4",
    "share_default_formats": ["copy", "avif", "webp", "jpg", "png", "gif", "mp4", "mkv", "mov", "webm"],
    "export_default_formats": ["copy", "avif", "webp", "jpg", "png", "gif", "mp4", "mkv", "mov", "webm"],
    "allowed_image_exts": [".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".heic", ".heif", ".avif", ".jxl", ".apng", ".mng"],
    "allowed_video_exts": [".mp4", ".m4v", ".mov", ".mkv", ".webm", ".avi", ".ivf", ".obu"],
}

mimetypes.add_type("image/avif", ".avif")
mimetypes.add_type("image/webp", ".webp")
mimetypes.add_type("image/gif", ".gif")
mimetypes.add_type("video/webm", ".webm")
mimetypes.add_type("video/mp4", ".mp4")
mimetypes.add_type("video/x-matroska", ".mkv")
mimetypes.add_type("video/quicktime", ".mov")
mimetypes.add_type("video/x-ivf", ".ivf")
mimetypes.add_type("video/obu", ".obu")

app = Flask(__name__)
CONFIG: dict[str, Any] = {}
INDEX_LOCK = threading.Lock()
INDEX: dict[str, Any] = {"generated_at": 0.0, "items": [], "albums": [], "by_id": {}, "by_path": {}}
INDEX_STATUS: dict[str, Any] = {"running": False, "scanned": 0, "indexed": 0, "last_error": None}
JOB_LOCK = threading.Lock()
JOBS: dict[str, dict[str, Any]] = {}
JOB_PROCS: dict[str, subprocess.Popen] = {}
THUMB_POOL: ProcessPoolExecutor | None = None
THUMB_PENDING: set[str] = set()
THUMB_VALIDATED: set[str] = set()
STOP_EVENT = threading.Event()
LOGGER = logging.getLogger("xlce")
LAN_SHARE: dict[str, Any] = {"enabled": False, "all": True, "album_ids": []}


# ---------------- logging ----------------
def setup_logging() -> None:
    LOG_PATH.write_text("", encoding="utf-8")
    LOGGER.setLevel(logging.INFO)
    LOGGER.handlers.clear()
    handler = logging.FileHandler(LOG_PATH, mode="w", encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    LOGGER.addHandler(handler)
    LOGGER.propagate = False


def log_exception(prefix: str) -> None:
    LOGGER.error("%s\n%s", prefix, traceback.format_exc())


# ---------------- config / helpers ----------------
def stable_id(value: str, length: int = 12) -> str:
    return hashlib.sha1(value.encode("utf-8")).hexdigest()[:length]


def ensure_config() -> dict[str, Any]:
    if not CONFIG_PATH.exists():
        CONFIG_PATH.write_text(json.dumps(DEFAULT_CONFIG, indent=2, ensure_ascii=False), encoding="utf-8")
    data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    merged = DEFAULT_CONFIG.copy()
    merged.update(data)
    merged["host"] = str(data.get("host") or DEFAULT_CONFIG["host"])
    merged["listen_host"] = str(data.get("listen_host") or DEFAULT_CONFIG["listen_host"])
    merged["port"] = int(data.get("port") or DEFAULT_CONFIG["port"])

    albums: list[dict[str, Any]] = []
    for album in merged.get("albums", []):
        path = str(album.get("path", "")).strip()
        if not path:
            continue
        albums.append({
            "id": album.get("id") or stable_id(path),
            "name": album.get("name") or Path(path).name or path,
            "path": path,
            "type": album.get("type") if album.get("type") in {"internal", "external"} else "external",
        })
    merged["albums"] = albums
    CONFIG_PATH.write_text(json.dumps(merged, indent=2, ensure_ascii=False), encoding="utf-8")
    return merged


def get_local_ip() -> str:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("8.8.8.8", 80))
        return sock.getsockname()[0]
    except Exception:
        return "127.0.0.1"
    finally:
        sock.close()


def load_lan_share_state() -> None:
    global LAN_SHARE
    default = {"enabled": False, "all": True, "album_ids": []}
    try:
        if LAN_SHARE_PATH.exists():
            data = json.loads(LAN_SHARE_PATH.read_text(encoding="utf-8"))
            default.update({
                "enabled": bool(data.get("enabled", False)),
                "all": bool(data.get("all", True)),
                "album_ids": [str(x) for x in data.get("album_ids", [])],
            })
    except Exception:
        log_exception("load lan share state failed")
    LAN_SHARE = default


def persist_lan_share_state() -> None:
    try:
        LAN_SHARE_PATH.write_text(json.dumps(LAN_SHARE, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        log_exception("persist lan share state failed")


def is_local_request() -> bool:
    addr = (request.remote_addr or "").strip()
    return addr in {"127.0.0.1", "::1", "localhost"}


def visible_albums_for_request() -> list[dict[str, Any]]:
    if is_local_request():
        return list(CONFIG["albums"])
    if not LAN_SHARE.get("enabled"):
        return []
    if LAN_SHARE.get("all"):
        return list(CONFIG["albums"])
    allowed_ids = set(LAN_SHARE.get("album_ids") or [])
    return [a for a in CONFIG["albums"] if a["id"] in allowed_ids]


def visible_album_ids_for_request() -> set[str]:
    return {a["id"] for a in visible_albums_for_request()}


def lan_visible_roots() -> list[Path]:
    roots = [Path(a["path"]).expanduser().resolve() for a in visible_albums_for_request()]
    roots.extend([CACHE_ROOT.resolve(), SHARE_CACHE_ROOT.resolve()])
    return roots


def ffprobe_json(path: Path) -> dict[str, Any]:
    cmd = ["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or "ffprobe failed")
    return json.loads(proc.stdout)


def media_id_for(path: Path) -> str:
    return stable_id(str(path), 16)


def is_supported_ext(path: Path) -> tuple[bool, str]:
    ext = path.suffix.lower()
    if ext in CONFIG["allowed_image_exts"]:
        return True, "image"
    if ext in CONFIG["allowed_video_exts"]:
        return True, "video"
    return False, "unknown"


def probe_media_kind(path: Path) -> tuple[str | None, dict[str, Any] | None]:
    try:
        probe = ffprobe_json(path)
    except Exception:
        return None, None
    media_type, _, _ = detect_actual_media_signature(path, probe, None)
    return media_type, probe


TEXTY_FORMATS = {"tty", "ansi", "bintext", "xbin", "idf"}
IMAGE_CODEC_MAP = {
    "mjpeg": (".jpg", "image/jpeg"),
    "jpeg": (".jpg", "image/jpeg"),
    "png": (".png", "image/png"),
    "webp": (".webp", "image/webp"),
    "bmp": (".bmp", "image/bmp"),
    "gif": (".gif", "image/gif"),
    "jpegxl": (".jxl", "image/jxl"),
    "jxl": (".jxl", "image/jxl"),
    "hevc": (".heic", "image/heic"),
}
VIDEO_MIME_MAP = {
    ".mp4": "video/mp4",
    ".mkv": "video/x-matroska",
    ".webm": "video/webm",
    ".avi": "video/x-msvideo",
    ".mov": "video/quicktime",
    ".ivf": "video/x-ivf",
    ".obu": "video/obu",
}
OUTPUT_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".avif", ".gif"}
OUTPUT_VIDEO_EXTS = {".mp4", ".mkv", ".mov", ".webm"}
OUTPUT_EXTS = OUTPUT_IMAGE_EXTS | OUTPUT_VIDEO_EXTS
VIDEO_CODEC_LABELS = {
    "auto": "auto",
    "h264": "H.264 / AVC",
    "h265": "H.265 / HEVC",
    "hevc": "H.265 / HEVC",
    "av1": "AV1",
    "vp9": "VP9",
    "vp8": "VP8",
    "prores": "Apple ProRes",
    "mpeg4": "MPEG-4 Part 2",
}
VIDEO_CODEC_ALLOWED_BY_EXT = {
    ".mp4": {"auto", "h264", "h265", "hevc", "av1", "vp9", "mpeg4"},
    ".mkv": {"auto", "h264", "h265", "hevc", "av1", "vp9", "vp8", "prores", "mpeg4"},
    ".mov": {"auto", "h264", "h265", "hevc", "av1", "prores", "mpeg4", "vp9"},
    ".webm": {"auto", "av1", "vp9", "vp8"},
}
DEFAULT_VIDEO_CODEC_BY_EXT = {
    ".mp4": "h264",
    ".mkv": "h264",
    ".mov": "h264",
    ".webm": "vp9",
}
FFMPEG_ENCODERS_CACHE: set[str] | None = None


def detect_actual_media_signature(path: Path, probe: dict[str, Any], fallback_kind: str | None = None) -> tuple[str | None, str | None, str | None]:
    format_info = probe.get("format", {}) or {}
    format_name = str(format_info.get("format_name") or "").lower()
    format_tags = {str(k).lower(): str(v).lower() for k, v in (format_info.get("tags") or {}).items()}
    codecs = [str(s.get("codec_name") or "").lower() for s in probe.get("streams", [])]
    video_streams = [s for s in probe.get("streams", []) if s.get("codec_type") == "video"]
    audio_streams = [s for s in probe.get("streams", []) if s.get("codec_type") == "audio"]

    if any(x in format_name for x in TEXTY_FORMATS) or any(c in {"ansi", "text", "bintext", "xbin", "idf"} for c in codecs):
        return None, None, None

    if "avif" in format_tags.get("major_brand", "") or "avif" in format_tags.get("compatible_brands", ""):
        return "image", ".avif", "image/avif"

    for codec in codecs:
        if codec in IMAGE_CODEC_MAP and len(video_streams) == 1 and not audio_streams:
            ext, mime = IMAGE_CODEC_MAP[codec]
            return "image", ext, mime

    if "webp" in format_name and len(video_streams) == 1 and not audio_streams:
        return "image", ".webp", "image/webp"
    if "image2" in format_name and len(video_streams) == 1 and not audio_streams:
        codec = codecs[0] if codecs else ""
        ext, mime = IMAGE_CODEC_MAP.get(codec, (path.suffix.lower() or ".img", mimetypes.guess_type(f"x{path.suffix.lower()}")[0] or "application/octet-stream"))
        return "image", ext, mime

    if len(video_streams) == 1 and not audio_streams:
        nb_frames = str(video_streams[0].get("nb_frames") or "")
        avg_rate = str(video_streams[0].get("avg_frame_rate") or "")
        if nb_frames in {"1", ""} and avg_rate in {"0/0", "1/1", ""} and fallback_kind == "image":
            codec = codecs[0] if codecs else ""
            ext, mime = IMAGE_CODEC_MAP.get(codec, (path.suffix.lower() or ".img", mimetypes.guess_type(f"x{path.suffix.lower()}")[0] or "application/octet-stream"))
            return "image", ext, mime

    if any(x in format_name for x in ["mov", "mp4", "3gp", "mj2"]):
        return "video", ".mp4", "video/mp4"
    if "matroska" in format_name:
        return "video", ".mkv", "video/x-matroska"
    if "webm" in format_name:
        return "video", ".webm", "video/webm"
    if "avi" in format_name:
        return "video", ".avi", "video/x-msvideo"
    if "ivf" in format_name:
        return "video", ".ivf", "video/x-ivf"
    if "obu" in format_name:
        return "video", ".obu", "video/obu"
    if video_streams:
        ext = path.suffix.lower() if path.suffix.lower() in VIDEO_MIME_MAP else ".mp4"
        return "video", ext, VIDEO_MIME_MAP.get(ext, "video/mp4")
    return None, None, None


def ffmpeg_available_encoders() -> set[str]:
    global FFMPEG_ENCODERS_CACHE
    if FFMPEG_ENCODERS_CACHE is not None:
        return FFMPEG_ENCODERS_CACHE
    encoders: set[str] = set()
    try:
        proc = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True)
        if proc.returncode == 0:
            for line in proc.stdout.splitlines():
                parts = line.split()
                if len(parts) >= 2 and parts[0][:1] in {"V", "A", "S"}:
                    encoders.add(parts[1])
    except Exception:
        pass
    FFMPEG_ENCODERS_CACHE = encoders
    return encoders


def probe_int(value: Any) -> int | None:
    try:
        if value in (None, "", "N/A"):
            return None
        return int(str(value).strip())
    except Exception:
        return None


def probe_float(value: Any) -> float | None:
    try:
        if value in (None, "", "N/A"):
            return None
        return float(str(value).strip())
    except Exception:
        return None


def ffprobe_fps(rate: str | None) -> float | None:
    raw = str(rate or "").strip()
    if not raw or raw == "0/0":
        return None
    if "/" in raw:
        num_s, den_s = raw.split("/", 1)
        num = probe_float(num_s)
        den = probe_float(den_s)
        if num is None or den in (None, 0):
            return None
        return num / den
    return probe_float(raw)


def detect_animated_media(probe: dict[str, Any], media_type: str) -> bool:
    if media_type != "image":
        return False
    video_streams = [s for s in probe.get("streams", []) if s.get("codec_type") == "video"]
    if not video_streams:
        return False
    stream = video_streams[0]
    nb_frames = probe_int(stream.get("nb_frames"))
    if nb_frames and nb_frames > 1:
        return True
    duration = probe_float(stream.get("duration"))
    if duration is None:
        duration = probe_float((probe.get("format", {}) or {}).get("duration"))
    fps = ffprobe_fps(stream.get("avg_frame_rate") or stream.get("r_frame_rate"))
    if duration and duration > 0.18:
        if fps is None or fps > 1.01:
            return True
    tags = {str(k).lower(): str(v).lower() for k, v in ((stream.get("tags") or {}) | ((probe.get("format", {}) or {}).get("tags") or {})).items()}
    if tags.get("animated") in {"1", "true", "yes"}:
        return True
    return False


def source_input_args(item: dict[str, Any]) -> tuple[list[str], float | None, int | None]:
    if item.get("media_type") == "image" and not item.get("animated"):
        fps = 30
        duration = 3.0
        return ([], duration, fps)
    if item.get("media_type") == "image" and item.get("animated"):
        fps = probe_int(item.get("frame_rate"))
        return ([], item.get("duration"), fps)
    fps = probe_int(item.get("frame_rate"))
    return ([], item.get("duration"), fps)


def normalize_output_ext(fmt: str) -> str:
    raw = str(fmt or "copy").strip().lower()
    if raw == "copy":
        return "copy"
    return raw if raw.startswith(".") else f".{raw}"


def normalize_video_codec(video_codec: str | None) -> str:
    raw = str(video_codec or "auto").strip().lower()
    if raw == "hevc":
        return "h265"
    return raw or "auto"


def resolve_video_codec_for_ext(ext: str, requested: str) -> str:
    codec = normalize_video_codec(requested)
    allowed = VIDEO_CODEC_ALLOWED_BY_EXT.get(ext)
    if not allowed:
        return codec
    if codec not in allowed:
        raise ValueError(f"{ext} 不支持视频编码 {codec}")
    return DEFAULT_VIDEO_CODEC_BY_EXT.get(ext, "h264") if codec == "auto" else codec


def pick_av1_encoder_args() -> list[str]:
    encoders = ffmpeg_available_encoders()
    if "libsvtav1" in encoders:
        return ["-c:v", "libsvtav1", "-crf", "30", "-preset", "8"]
    if "libaom-av1" in encoders:
        return ["-c:v", "libaom-av1", "-crf", "30", "-b:v", "0", "-cpu-used", "6"]
    if "librav1e" in encoders:
        return ["-c:v", "librav1e", "-qp", "92", "-speed", "6"]
    raise RuntimeError("ffmpeg 未启用 AV1 编码器")


def build_video_codec_args(ext: str, requested_codec: str) -> list[str]:
    codec = resolve_video_codec_for_ext(ext, requested_codec)
    if codec == "h264":
        return ["-c:v", "libx264", "-preset", "medium", "-crf", "20"]
    if codec == "h265":
        return ["-c:v", "libx265", "-preset", "medium", "-crf", "24"]
    if codec == "av1":
        return pick_av1_encoder_args()
    if codec == "vp9":
        return ["-c:v", "libvpx-vp9", "-crf", "30", "-b:v", "0"]
    if codec == "vp8":
        return ["-c:v", "libvpx", "-crf", "10", "-b:v", "1M"]
    if codec == "prores":
        return ["-c:v", "prores_ks", "-profile:v", "3"]
    if codec == "mpeg4":
        return ["-c:v", "mpeg4", "-q:v", "4"]
    raise ValueError(f"unsupported video codec: {codec}")


def build_audio_codec_args(ext: str) -> list[str]:
    if ext == ".webm":
        return ["-c:a", "libopus", "-b:a", "160k"]
    if ext == ".mkv":
        return ["-c:a", "libopus", "-b:a", "160k"]
    return ["-c:a", "aac", "-b:a", "192k"]


def build_gif_filter(item: dict[str, Any], fps: int | None = None) -> str:
    target_fps = max(1, min(24, fps or 12))
    chain: list[str] = []
    if item.get("media_type") == "image" and not item.get("animated"):
        chain.append(f"fps={target_fps}")
        chain.append("tpad=stop_mode=clone:stop_duration=3")
    else:
        chain.append(f"fps={target_fps}")
    width = probe_int(item.get("width")) or 0
    if width > 1280:
        chain.append("scale=1280:-1:flags=lanczos")
    prefix = ",".join(chain)
    return f"{prefix},split[s0][s1];[s0]palettegen=stats_mode=diff[p];[s1][p]paletteuse=dither=sierra2_4a"


def relative_folder(path: Path, root: Path) -> str:
    parent = path.parent.relative_to(root).as_posix()
    return "" if parent == "." else parent


def direct_child_name(folder_rel: str, child_folder_rel: str) -> str | None:
    if folder_rel:
        prefix = folder_rel + "/"
        if not child_folder_rel.startswith(prefix):
            return None
        rest = child_folder_rel[len(prefix):]
    else:
        rest = child_folder_rel
    rest = rest.strip("/")
    if not rest:
        return None
    return rest.split("/")[0]


def allowed_roots(include_export: bool = True) -> list[Path]:
    roots = [Path(album["path"]).expanduser().resolve() for album in CONFIG["albums"]]
    roots.extend([CACHE_ROOT.resolve(), SHARE_CACHE_ROOT.resolve()])
    if include_export:
        roots.append(Path(CONFIG["export_dir"]).expanduser().resolve())
    return roots


def safe_path_under_allowed(raw: str, *, include_export: bool = True) -> Path:
    p = Path(raw)
    if not p.exists():
        abort(404, description="path not found")
    resolved = p.resolve()
    roots = allowed_roots(include_export) if is_local_request() else lan_visible_roots()
    if include_export and is_local_request():
        roots = allowed_roots(include_export=True)
    for root in roots:
        try:
            resolved.relative_to(root)
            return p
        except Exception:
            continue
    abort(403, description="path outside configured albums")


def summarize_codecs(probe: dict[str, Any]) -> tuple[str | None, int | None, int | None, float | None, bool, int | None, bool]:
    parts: list[str] = []
    width = None
    height = None
    frame_rate = None
    has_audio = False
    for stream in probe.get("streams", []):
        ctype = stream.get("codec_type")
        name = stream.get("codec_name")
        if ctype == "video":
            seg = name or "video"
            width = stream.get("width")
            height = stream.get("height")
            frame_rate = round(ffprobe_fps(stream.get("avg_frame_rate") or stream.get("r_frame_rate")) or 0) or frame_rate
            if width and height:
                seg += f" {width}x{height}"
            parts.append(seg)
        elif ctype == "audio":
            has_audio = True
            parts.append(name or "audio")
    duration = probe_float((probe.get("format", {}) or {}).get("duration"))
    has_video = any(stream.get("codec_type") == "video" for stream in probe.get("streams", []))
    return (" / ".join(parts) or None, width, height, duration, has_audio, frame_rate, has_video)


# ---------------- thumbnail generation ----------------
def thumb_target_size(width: int | None, height: int | None) -> int:
    if not width or not height:
        return CONFIG.get("thumb_max_size", 360)
    return max(1, min(int(CONFIG.get("thumb_max_size", 360)), int(width), int(height)))


def thumb_path_for(src: Path) -> Path:
    mid = media_id_for(src)
    return THUMB_ROOT / mid[:2] / f"{mid}.webp"


def read_media_size(path: Path) -> tuple[int | None, int | None]:
    try:
        probe = ffprobe_json(path)
        for stream in probe.get("streams", []):
            if stream.get("codec_type") == "video":
                return stream.get("width"), stream.get("height")
    except Exception:
        return None, None
    return None, None


def check_thumb_valid(thumb_path: Path, expected: int) -> bool:
    if not thumb_path.exists():
        return False
    width, height = read_media_size(thumb_path)
    return width == expected and height == expected


def generate_square_thumbnail_task(src_path: str, dst_path: str, expected_size: int) -> tuple[str, bool]:
    src = Path(src_path)
    dst = Path(dst_path)
    try:
        dst.parent.mkdir(parents=True, exist_ok=True)
        filt = (
            "crop='min(iw,ih)':'min(iw,ih)',"
            f"scale={expected_size}:{expected_size}:flags=lanczos"
        )
        cmd = [
            "ffmpeg", "-y", "-v", "error", "-i", str(src),
            "-frames:v", "1",
            "-vf", filt,
            "-c:v", "libwebp", "-quality", "85",
            str(dst),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        return (str(src), proc.returncode == 0)
    except Exception:
        return (str(src), False)


def queue_thumb_generation(item: dict[str, Any], *, validate: bool = False) -> None:
    global THUMB_POOL
    src = Path(item["path"])
    dst = thumb_path_for(src)
    expected = thumb_target_size(item.get("width"), item.get("height"))
    key = str(src)
    if dst.exists():
        if (not validate) or key in THUMB_VALIDATED:
            item["thumb_rel"] = str(dst)
            item["thumb_ready"] = True
            return
        if check_thumb_valid(dst, expected):
            THUMB_VALIDATED.add(key)
            item["thumb_rel"] = str(dst)
            item["thumb_ready"] = True
            return
    item["thumb_rel"] = None
    item["thumb_ready"] = False
    if key in THUMB_PENDING or THUMB_POOL is None:
        return
    THUMB_PENDING.add(key)
    future = THUMB_POOL.submit(generate_square_thumbnail_task, str(src), str(dst), expected)

    def done_cb(fut: Any) -> None:
        try:
            src_key, ok = fut.result()
            THUMB_PENDING.discard(src_key)
            if ok:
                THUMB_VALIDATED.add(src_key)
                with INDEX_LOCK:
                    cached = INDEX["by_path"].get(src_key)
                    if cached:
                        cached["thumb_rel"] = str(thumb_path_for(Path(src_key)))
                        cached["thumb_ready"] = True
                persist_index_cache()
        except Exception:
            THUMB_PENDING.discard(key)
            log_exception("thumbnail worker failed")

    future.add_done_callback(done_cb)


# ---------------- cache / indexing ----------------
def persist_index_cache() -> None:
    try:
        with INDEX_LOCK:
            payload = {
                "generated_at": INDEX["generated_at"],
                "items": INDEX["items"],
                "albums": INDEX["albums"],
            }
        INDEX_CACHE_PATH.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    except Exception:
        log_exception("persist index cache failed")


def load_index_cache() -> None:
    if not INDEX_CACHE_PATH.exists():
        return
    try:
        data = json.loads(INDEX_CACHE_PATH.read_text(encoding="utf-8"))
        items = data.get("items", [])
        albums = data.get("albums", [])
        with INDEX_LOCK:
            INDEX["generated_at"] = data.get("generated_at", 0.0)
            INDEX["items"] = items
            INDEX["albums"] = albums
            INDEX["by_id"] = {item["id"]: item for item in items}
            INDEX["by_path"] = {item["path"]: item for item in items}
    except Exception:
        log_exception("load index cache failed")


def build_album_stats(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result = []
    for album in CONFIG["albums"]:
        folder_set = set()
        item_count = 0
        for item in items:
            if item["root_id"] != album["id"]:
                continue
            item_count += 1
            folder_rel = item.get("folder_rel") or ""
            if folder_rel:
                cur = []
                for part in folder_rel.split("/"):
                    cur.append(part)
                    folder_set.add("/".join(cur))
        result.append({**album, "item_count": item_count, "folder_count": len(folder_set)})
    return result


def fallback_media_metadata(album: dict[str, Any], root: Path, path: Path, st: os.stat_result, media_type: str) -> dict[str, Any]:
    ext = path.suffix.lower()
    mime = mimetypes.guess_type(path.name)[0] or ("image/*" if media_type == "image" else "video/*")
    return {
        "id": media_id_for(path),
        "name": path.name,
        "path": str(path),
        "root_id": album["id"],
        "album_name": album["name"],
        "album_type": album["type"],
        "album_root": str(root),
        "rel_path": str(path.relative_to(root)).replace("\\", "/"),
        "folder_rel": relative_folder(path, root),
        "media_type": media_type,
        "orig_ext": ext,
        "ext": ext,
        "mime": mime,
        "serve_name": f"{path.stem}{ext}",
        "size": st.st_size,
        "mtime": st.st_mtime,
        "codec_summary": None,
        "width": None,
        "height": None,
        "duration": None,
        "animated": False,
        "has_audio": False,
        "has_video": media_type == "video",
        "frame_rate": None,
        "thumb_rel": None,
        "thumb_ready": False,
    }


def create_item_metadata(album: dict[str, Any], root: Path, path: Path, st: os.stat_result | None = None, *, media_type_hint: str | None = None, probe: dict[str, Any] | None = None) -> dict[str, Any] | None:
    try:
        ok, media_type = is_supported_ext(path)
        if media_type_hint in {"image", "video"}:
            media_type = media_type_hint
            ok = True
        if not ok:
            return None
        st = st or path.stat()
        if probe is None:
            try:
                probe = ffprobe_json(path)
            except Exception:
                if media_type == "image" or path.suffix.lower() in CONFIG.get("allowed_image_exts", []):
                    LOGGER.warning("ffprobe failed for image, using extension fallback: %s", path)
                    return fallback_media_metadata(album, root, path, st, "image")
                raise
        codec_summary, width, height, duration, has_audio, frame_rate, has_video = summarize_codecs(probe)
        actual_media_type, actual_ext, actual_mime = detect_actual_media_signature(path, probe, media_type)
        animated = detect_animated_media(probe, actual_media_type) if actual_media_type in {"image", "video"} else False
        if actual_media_type not in {"image", "video"}:
            return None
        item = {
            "id": media_id_for(path),
            "name": path.name,
            "path": str(path),
            "root_id": album["id"],
            "album_name": album["name"],
            "album_type": album["type"],
            "album_root": str(root),
            "rel_path": str(path.relative_to(root)).replace("\\", "/"),
            "folder_rel": relative_folder(path, root),
            "media_type": actual_media_type,
            "orig_ext": path.suffix.lower(),
            "ext": actual_ext or path.suffix.lower(),
            "mime": actual_mime or mimetypes.guess_type(path.name)[0] or ("image/*" if actual_media_type == "image" else "video/*"),
            "serve_name": f"{path.stem}{actual_ext or path.suffix.lower()}",
            "size": st.st_size,
            "mtime": st.st_mtime,
            "codec_summary": codec_summary,
            "width": width,
            "height": height,
            "duration": duration,
            "animated": animated,
            "has_audio": has_audio,
            "has_video": has_video,
            "frame_rate": frame_rate,
            "thumb_rel": None,
            "thumb_ready": False,
        }
        return item
    except Exception:
        log_exception(f"create metadata failed: {path}")
        return None



def iter_media_files(root: Path):
    ignored = {".xlce_trash", ".thumbnails"}
    stack = [root]
    while stack:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                dirs = []
                for entry in it:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            if entry.name in ignored:
                                continue
                            dirs.append(entry.path)
                        elif entry.is_file(follow_symlinks=False):
                            try:
                                yield Path(entry.path), entry.stat(follow_symlinks=False)
                            except OSError:
                                continue
                    except OSError:
                        continue
                stack.extend(reversed(dirs))
        except OSError:
            continue


def publish_partial_index(items: list[dict[str, Any]]) -> None:
    ordered = sorted(items, key=lambda x: x["mtime"], reverse=True)
    albums = build_album_stats(ordered)
    with INDEX_LOCK:
        INDEX["generated_at"] = time.time()
        INDEX["items"] = ordered
        INDEX["albums"] = albums
        INDEX["by_id"] = {item["id"]: item for item in ordered}
        INDEX["by_path"] = {item["path"]: item for item in ordered}



def prioritize_thumb_generation(items: list[dict[str, Any]]) -> None:
    if not items:
        return
    ordered = sorted(items, key=lambda x: x.get("mtime", 0), reverse=True)
    priority_count = max(96, int(CONFIG.get("thumb_workers", 4)) * 24)
    for item in ordered[:priority_count]:
        queue_thumb_generation(item, validate=False)
    for item in ordered[priority_count:]:
        queue_thumb_generation(item, validate=False)

def refresh_index_once() -> None:
    INDEX_STATUS.update({"running": True, "scanned": 0, "indexed": 0, "last_error": None})
    try:
        with INDEX_LOCK:
            cached_by_path = dict(INDEX["by_path"])
        new_items: list[dict[str, Any]] = []
        unknown_files: list[tuple[dict[str, Any], Path, Path, os.stat_result]] = []

        for album in CONFIG["albums"]:
            root = Path(album["path"]).expanduser()
            if not root.exists():
                continue
            for path, st in iter_media_files(root):
                if STOP_EVENT.is_set():
                    return
                INDEX_STATUS["scanned"] += 1
                pstr = str(path)
                cached = cached_by_path.get(pstr)
                ok, media_kind = is_supported_ext(path)
                if ok:
                    if cached and cached.get("mtime") == st.st_mtime and cached.get("size") == st.st_size:
                        item = dict(cached)
                        queue_thumb_generation(item)
                        new_items.append(item)
                        INDEX_STATUS["indexed"] += 1
                    else:
                        item = create_item_metadata(album, root, path, st, media_type_hint=media_kind)
                        if item:
                            new_items.append(item)
                            INDEX_STATUS["indexed"] += 1
                else:
                    if cached and cached.get("mtime") == st.st_mtime and cached.get("size") == st.st_size and cached.get("media_type") in {"image", "video"}:
                        item = dict(cached)
                        queue_thumb_generation(item)
                        new_items.append(item)
                        INDEX_STATUS["indexed"] += 1
                    else:
                        unknown_files.append((album, root, path, st))
                if INDEX_STATUS["indexed"] % 64 == 0:
                    publish_partial_index(new_items)

        for album, root, path, st in unknown_files:
            if STOP_EVENT.is_set():
                return
            media_kind, probe = probe_media_kind(path)
            if media_kind not in {"image", "video"}:
                continue
            item = create_item_metadata(album, root, path, st, media_type_hint=media_kind, probe=probe)
            if item:
                new_items.append(item)
                INDEX_STATUS["indexed"] += 1
            if INDEX_STATUS["indexed"] % 32 == 0:
                publish_partial_index(new_items)

        publish_partial_index(new_items)
        prioritize_thumb_generation(new_items)
        persist_index_cache()

        for idx, item in enumerate(sorted(new_items, key=lambda x: x.get("mtime", 0), reverse=True), 1):
            if STOP_EVENT.is_set():
                return
            if item.get("thumb_ready"):
                if item["path"] not in THUMB_VALIDATED:
                    queue_thumb_generation(item, validate=True)
            else:
                queue_thumb_generation(item, validate=False)
            if idx % 256 == 0:
                publish_partial_index(new_items)
        publish_partial_index(new_items)
        persist_index_cache()
    except Exception as exc:
        INDEX_STATUS["last_error"] = str(exc)
        log_exception("refresh index failed")
    finally:
        INDEX_STATUS["running"] = False


def monitor_loop() -> None:
    while not STOP_EVENT.is_set():
        refresh_index_once()
        STOP_EVENT.wait(int(CONFIG.get("scan_interval_seconds", 5)))


# ---------------- media filtering ----------------
def list_internal_targets() -> list[dict[str, str]]:
    targets: list[dict[str, str]] = []
    for album in CONFIG["albums"]:
        if album["type"] != "internal":
            continue
        root = Path(album["path"])
        if not root.exists():
            continue
        targets.append({"album_id": album["id"], "path": str(root), "label": f"{album['name']} /"})
        for subdir in sorted([p for p in root.rglob("*") if p.is_dir()]):
            if CONFIG["thumb_dir_name"] in subdir.parts or CONFIG["share_cache_dir_name"] in subdir.parts or ".xlce_trash" in subdir.parts:
                continue
            rel = subdir.relative_to(root).as_posix()
            targets.append({"album_id": album["id"], "path": str(subdir), "label": f"{album['name']} / {rel}"})
    return targets


def folder_breadcrumb(folder_rel: str) -> list[dict[str, str]]:
    crumbs = [{"name": "全部", "folder_rel": ""}]
    if not folder_rel:
        return crumbs
    cur = []
    for part in folder_rel.split("/"):
        cur.append(part)
        crumbs.append({"name": part, "folder_rel": "/".join(cur)})
    return crumbs


def query_media(root_id: str | None, folder_rel: str, recursive: bool, q: str, sort_key: str = "time", sort_dir: str = "desc") -> dict[str, Any]:
    allowed_ids = visible_album_ids_for_request()
    with INDEX_LOCK:
        all_items = [i for i in INDEX["items"] if (not allowed_ids or i["root_id"] in allowed_ids)]
        albums = [a for a in INDEX["albums"] if (not allowed_ids or a["id"] in allowed_ids)]
    current_album = next((a for a in albums if a["id"] == root_id), None) if root_id else None
    items = [i for i in all_items if (not root_id or i["root_id"] == root_id)]
    if q:
        ql = q.lower()
        items = [i for i in items if ql in i["name"].lower() or ql in i["rel_path"].lower()]

    filtered: list[dict[str, Any]] = []
    folders: dict[str, dict[str, Any]] = {}
    for item in items:
        item_folder = item.get("folder_rel") or ""
        if root_id:
            if recursive:
                if folder_rel:
                    if item_folder == folder_rel or item_folder.startswith(folder_rel + "/"):
                        filtered.append(item)
                else:
                    filtered.append(item)
            else:
                if item_folder == folder_rel:
                    filtered.append(item)
                child = direct_child_name(folder_rel, item_folder)
                if child:
                    child_rel = f"{folder_rel}/{child}".strip("/")
                    folders.setdefault(child_rel, {"name": child, "folder_rel": child_rel, "item_count": 0})
                    folders[child_rel]["item_count"] += 1
        else:
            filtered.append(item)

    reverse = sort_dir != "asc"
    if sort_key == "name":
        filtered.sort(key=lambda x: x["name"].lower(), reverse=reverse)
        subfolders = sorted(folders.values(), key=lambda x: x["name"].lower(), reverse=reverse)
    else:
        filtered.sort(key=lambda x: x["mtime"], reverse=reverse)
        subfolders = sorted(folders.values(), key=lambda x: x["name"].lower())
    for item in filtered[:120]:
        if not item.get("thumb_ready"):
            queue_thumb_generation(item, validate=False)
    return {
        "items": filtered,
        "albums": albums,
        "subfolders": subfolders,
        "current_album": current_album,
        "folder_rel": folder_rel,
        "breadcrumb": folder_breadcrumb(folder_rel),
    }


# ---------------- jobs ----------------
def create_job(job_type: str, message: str) -> dict[str, Any]:
    job = {
        "id": uuid4().hex,
        "type": job_type,
        "status": "running",
        "progress": 0,
        "message": message,
        "error": None,
        "result_path": None,
        "mime": None,
        "filename": None,
    }
    with JOB_LOCK:
        JOBS[job["id"]] = job
    return job


def set_job(job_id: str, **updates: Any) -> None:
    with JOB_LOCK:
        job = JOBS.get(job_id)
        if job:
            job.update(updates)


def get_job(job_id: str) -> dict[str, Any] | None:
    with JOB_LOCK:
        job = JOBS.get(job_id)
        return dict(job) if job else None


def cancel_job(job_id: str) -> None:
    with JOB_LOCK:
        job = JOBS.get(job_id)
        if job:
            job["cancel_requested"] = True
        proc = JOB_PROCS.get(job_id)
    if proc and proc.poll() is None:
        try:
            proc.terminate()
        except Exception:
            pass


def copy_with_progress(src: Path, dst: Path, job_id: str) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    total = max(1, src.stat().st_size)
    copied = 0
    with src.open("rb") as fin, dst.open("wb") as fout:
        while True:
            if get_job(job_id) and get_job(job_id).get("cancel_requested"):
                raise RuntimeError("conversion cancelled")
            chunk = fin.read(1024 * 1024)
            if not chunk:
                break
            fout.write(chunk)
            copied += len(chunk)
            set_job(job_id, progress=min(99, int(copied * 100 / total)))
    shutil.copystat(src, dst)
    set_job(job_id, progress=100)


def ffmpeg_convert_with_progress(src: Path, dst: Path, job_id: str, *, item: dict[str, Any], video_codec: str = "auto") -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    ext = dst.suffix.lower()
    if ext not in OUTPUT_EXTS:
        raise ValueError(f"unsupported output format: {ext}")
    input_args, progress_duration, source_fps = source_input_args(item)
    cmd = ["ffmpeg", "-y", "-v", "error", *input_args, "-i", str(src), "-map", "0:v:0"]
    if ext in OUTPUT_VIDEO_EXTS:
        if item.get("media_type") == "image" and not item.get("animated"):
            cmd += ["-vf", f"fps={source_fps or 30},tpad=stop_mode=clone:stop_duration={progress_duration or 3}", "-t", f"{progress_duration or 3}"]
        cmd += ["-map", "0:a?", *build_video_codec_args(ext, video_codec), *build_audio_codec_args(ext)]
        if ext == ".mp4":
            cmd += ["-movflags", "+faststart"]
        elif ext == ".mov":
            cmd += ["-movflags", "+faststart", "-brand", "qt  "]
    elif ext in {".jpg", ".jpeg"}:
        cmd += ["-frames:v", "1", "-q:v", "2"]
    elif ext == ".png":
        cmd += ["-frames:v", "1"]
    elif ext == ".webp":
        if item.get("animated") or item.get("media_type") == "video":
            loop = "0"
            cmd += ["-c:v", "libwebp", "-quality", "92", "-loop", loop]
        else:
            cmd += ["-frames:v", "1", "-c:v", "libwebp", "-quality", "95"]
    elif ext == ".gif":
        cmd += ["-an", "-vf", build_gif_filter(item, source_fps)]
    elif ext == ".avif":
        if item.get("animated") or item.get("media_type") == "video":
            cmd += ["-an", "-c:v", "libaom-av1", "-still-picture", "0", "-crf", "28", "-cpu-used", "6"]
        else:
            cmd += ["-frames:v", "1", "-an", "-c:v", "libaom-av1", "-still-picture", "1", "-crf", "18", "-cpu-used", "6"]
    cmd += ["-progress", "pipe:1", "-nostats", str(dst)]

    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
    with JOB_LOCK:
        JOB_PROCS[job_id] = proc
    while True:
        if get_job(job_id) and get_job(job_id).get("cancel_requested") and proc.poll() is None:
            proc.terminate()
        line = proc.stdout.readline() if proc.stdout else ""
        if not line:
            if proc.poll() is not None:
                break
            continue
        line = line.strip()
        if line.startswith("out_time_ms=") and progress_duration and progress_duration > 0:
            out_time_raw = (line.split("=", 1)[1] or "").strip()
            if out_time_raw.isdigit():
                out_time_ms = int(out_time_raw)
                progress = min(99, int((out_time_ms / 1_000_000) * 100 / progress_duration))
                set_job(job_id, progress=progress)
        elif line == "progress=end":
            set_job(job_id, progress=100)
    rc = proc.wait()
    with JOB_LOCK:
        JOB_PROCS.pop(job_id, None)
    if get_job(job_id) and get_job(job_id).get("cancel_requested"):
        raise RuntimeError("conversion cancelled")
    if rc != 0:
        raise RuntimeError(f"ffmpeg convert failed: {src}")
    set_job(job_id, progress=100)


def start_async(target, *args) -> str:
    job = create_job(args[0] if args else "job", "处理中")

    def run() -> None:
        try:
            target(job["id"], *args)
            set_job(job["id"], status="done", progress=100)
        except Exception as exc:
            set_job(job["id"], status="error", error=str(exc), message=str(exc))
            log_exception(f"job failed: {job['id']}")

    threading.Thread(target=run, daemon=True).start()
    return job["id"]


def prepare_converted_file(job_id: str, item: dict[str, Any], fmt: str, *, purpose: str, video_codec: str = "auto") -> Path:
    src = Path(item["path"])
    cache_root = SHARE_CACHE_ROOT
    cache_root.mkdir(parents=True, exist_ok=True)
    ext = src.suffix if fmt == "copy" else normalize_output_ext(fmt)
    dst = cache_root / f"{src.stem}{ext}"
    if dst.exists():
        dst = cache_root / f"{src.stem}_{int(time.time())}{ext}"
    set_job(job_id, message=f"{purpose}处理中")
    if fmt == "copy":
        copy_with_progress(src, dst, job_id)
    else:
        ffmpeg_convert_with_progress(src, dst, job_id, item=item, video_codec=video_codec)
    set_job(job_id, result_path=str(dst), filename=dst.name, mime=mimetypes.guess_type(str(dst))[0] or "application/octet-stream")
    return dst


def termux_share_file(path: Path) -> None:
    if shutil.which("termux-open"):
        proc = subprocess.run(["termux-open", "--send", str(path)], capture_output=True, text=True)
        if proc.returncode == 0:
            return
        raise RuntimeError(proc.stderr.strip() or "termux-open --send failed")
    raise RuntimeError("termux-open 不存在，无法调用 Termux 分享")


def share_job(job_id: str, item: dict[str, Any], fmt: str, video_codec: str = "auto") -> None:
    dst = prepare_converted_file(job_id, item, fmt, purpose="分享", video_codec=video_codec)
    termux_share_file(dst)
    set_job(job_id, type="share", message="已调用 Termux 分享")


def export_job(job_id: str, item: dict[str, Any], fmt: str, video_codec: str = "auto") -> None:
    src = Path(item["path"])
    export_dir = Path(CONFIG["export_dir"]).expanduser()
    export_dir.mkdir(parents=True, exist_ok=True)
    ext = src.suffix if fmt == "copy" else normalize_output_ext(fmt)
    dst = export_dir / f"{src.stem}{ext}"
    if dst.exists():
        dst = export_dir / f"{src.stem}_{int(time.time())}{ext}"
    set_job(job_id, type="export", message="导出中")
    if fmt == "copy":
        copy_with_progress(src, dst, job_id)
    else:
        ffmpeg_convert_with_progress(src, dst, job_id, item=item, video_codec=video_codec)
    set_job(job_id, result_path=str(dst), filename=dst.name, mime=mimetypes.guess_type(str(dst))[0] or "application/octet-stream")


def import_job(job_id: str, item: dict[str, Any], fmt: str, target_dir: str, video_codec: str = "auto") -> None:
    src = Path(item["path"])
    dst_dir = Path(target_dir)
    dst_dir.mkdir(parents=True, exist_ok=True)
    ext = src.suffix if fmt == "copy" else normalize_output_ext(fmt)
    dst = dst_dir / f"{src.stem}{ext}"
    if dst.exists():
        dst = dst_dir / f"{src.stem}_{int(time.time())}{ext}"
    set_job(job_id, type="import", message="导入中")
    if fmt == "copy":
        copy_with_progress(src, dst, job_id)
    else:
        ffmpeg_convert_with_progress(src, dst, job_id, item=item, video_codec=video_codec)
    set_job(job_id, result_path=str(dst), filename=dst.name, mime=mimetypes.guess_type(str(dst))[0] or "application/octet-stream")


def download_job(job_id: str, item: dict[str, Any], fmt: str, video_codec: str = "auto") -> None:
    prepare_converted_file(job_id, item, fmt, purpose="下载", video_codec=video_codec)
    set_job(job_id, type="download", message="下载文件已准备好")


def convert_job(job_id: str, item: dict[str, Any], fmt: str, action: str, video_codec: str = "auto") -> None:
    if action == "share":
        share_job(job_id, item, fmt, video_codec=video_codec)
    elif action == "download":
        download_job(job_id, item, fmt, video_codec=video_codec)
    else:
        raise ValueError("invalid convert action")

# ---------------- routes ----------------
@app.before_request
def enforce_lan_share_access():
    if is_local_request():
        return None
    if request.path.startswith('/static/'):
        if LAN_SHARE.get('enabled'):
            return None
        abort(403)
    if not LAN_SHARE.get('enabled'):
        abort(403, description='LAN share disabled')
    return None


@app.route("/api/lan-share")
def api_lan_share_get():
    if not is_local_request():
        abort(403, description="LAN share config is local only")
    return jsonify({
        "enabled": bool(LAN_SHARE.get("enabled")),
        "all": bool(LAN_SHARE.get("all")),
        "album_ids": list(LAN_SHARE.get("album_ids") or []),
        "url": f"http://{get_local_ip()}:{CONFIG['port']}",
        "albums": CONFIG["albums"],
    })


@app.post("/api/lan-share")
def api_lan_share_set():
    if not is_local_request():
        abort(403, description="LAN share config is local only")
    data = request.json or {}
    all_album_ids = {a['id'] for a in CONFIG['albums']}
    selected = [str(x) for x in data.get('album_ids', []) if str(x) in all_album_ids]
    LAN_SHARE['enabled'] = bool(data.get('enabled', False))
    LAN_SHARE['all'] = bool(data.get('all', True))
    LAN_SHARE['album_ids'] = selected
    persist_lan_share_state()
    return jsonify({
        "ok": True,
        "enabled": bool(LAN_SHARE.get("enabled")),
        "all": bool(LAN_SHARE.get("all")),
        "album_ids": list(LAN_SHARE.get("album_ids") or []),
        "url": f"http://{get_local_ip()}:{CONFIG['port']}",
    })


@app.route("/")
def index_page():
    return render_template("index.html")


@app.route("/api/config")
def api_config():
    allowed_ids = visible_album_ids_for_request()
    with INDEX_LOCK:
        count = len([x for x in INDEX["items"] if not allowed_ids or x["root_id"] in allowed_ids])
    return jsonify({
        "albums": visible_albums_for_request(),
        "export_dir": CONFIG["export_dir"],
        "share_formats": CONFIG["share_default_formats"],
        "export_formats": CONFIG["export_default_formats"],
        "thumb_workers": CONFIG["thumb_workers"],
        "thumb_dir_name": str(CACHE_ROOT),
        "default_internal_image_format": CONFIG["default_internal_image_format"],
        "default_internal_video_format": CONFIG["default_internal_video_format"],
        "video_codec_options": [{"value": key, "label": value} for key, value in VIDEO_CODEC_LABELS.items()],
        "item_count": count,
        "internal_targets": list_internal_targets(),
        "local_url": f"http://127.0.0.1:{CONFIG['port']}",
        "can_manage_lan_share": is_local_request(),
        "lan_share": {
            "enabled": bool(LAN_SHARE.get("enabled")),
            "all": bool(LAN_SHARE.get("all")),
            "album_ids": list(LAN_SHARE.get("album_ids") or []),
            "url": f"http://{get_local_ip()}:{CONFIG['port']}",
        },
    })


@app.route("/api/status")
def api_status():
    allowed_ids = visible_album_ids_for_request()
    with INDEX_LOCK:
        item_count = len([x for x in INDEX["items"] if not allowed_ids or x["root_id"] in allowed_ids])
        generated_at = INDEX.get("generated_at", 0.0)
    return jsonify({**INDEX_STATUS, "item_count": item_count, "generated_at": generated_at})


@app.route("/api/media")
def api_media():
    root_id = request.args.get("root_id") or None
    folder_rel = (request.args.get("folder") or "").strip("/")
    recursive = request.args.get("recursive", "1") != "0"
    q = (request.args.get("q") or "").strip()
    sort_key = (request.args.get("sort") or "time").strip().lower()
    sort_dir = (request.args.get("order") or "desc").strip().lower()
    return jsonify(query_media(root_id, folder_rel, recursive, q, sort_key, sort_dir))


@app.route("/api/media/<item_id>/info")
def api_media_info(item_id: str):
    item = get_item_or_404(item_id)
    return jsonify({"item": item, "probe": ffprobe_json(Path(item["path"]))})


@app.route("/api/media/<item_id>/delete", methods=["POST"])
def api_media_delete(item_id: str):
    item = get_item_or_404(item_id)
    path = safe_path_under_allowed(item["path"], include_export=False)
    try:
        if CONFIG.get("delete_to_trash"):
            trash = path.parent / ".xlce_trash"
            trash.mkdir(parents=True, exist_ok=True)
            shutil.move(str(path), str(trash / path.name))
        else:
            path.unlink(missing_ok=False)
    except OSError as exc:
        LOGGER.warning("delete failed for %s: %s", path, exc)
        abort(409, description=f"delete failed: {exc}")
    refresh_index_once()
    return jsonify({"ok": True})


@app.route("/api/jobs/<job_id>")
def api_job_status(job_id: str):
    job = get_job(job_id)
    if not job:
        abort(404, description="job not found")
    if job.get("result_path"):
        job["download_url"] = f"/download?path={quote(job['result_path'])}"
    return jsonify(job)


@app.route("/api/media/<item_id>/convert", methods=["POST"])
def api_convert_start(item_id: str):
    item = get_item_or_404(item_id)
    data = request.json or {}
    fmt = str(data.get("format", "copy"))
    video_codec = str(data.get("video_codec") or "auto")
    job_id = create_job("convert", "准备转换")["id"]

    def run() -> None:
        try:
            dst = prepare_converted_file(job_id, item, fmt, purpose="转换", video_codec=video_codec)
            set_job(job_id, status="done", progress=100, message="转换完成", result_path=str(dst), filename=dst.name, mime=mimetypes.guess_type(str(dst))[0] or "application/octet-stream")
        except Exception as exc:
            set_job(job_id, status="error", error=str(exc))
            log_exception("convert job failed")

    threading.Thread(target=run, daemon=True).start()
    return jsonify({"job_id": job_id})


@app.route("/api/media/<item_id>/share", methods=["POST"])
def api_share_start(item_id: str):
    item = get_item_or_404(item_id)
    data = request.json or {}
    fmt = str(data.get("format", "copy"))
    video_codec = str(data.get("video_codec") or "auto")
    job_id = create_job("share", "分享中")["id"]

    def run() -> None:
        try:
            share_job(job_id, item, fmt, video_codec=video_codec)
            set_job(job_id, status="done", progress=100)
        except Exception as exc:
            set_job(job_id, status="error", error=str(exc))
            log_exception("share job failed")

    threading.Thread(target=run, daemon=True).start()
    return jsonify({"job_id": job_id})


@app.post("/api/jobs/<job_id>/cancel")
def api_cancel_job(job_id: str):
    cancel_job(job_id)
    return jsonify({"ok": True})


@app.post("/api/jobs/<job_id>/share")
def api_share_job_result(job_id: str):
    job = get_job(job_id)
    if not job or not job.get("result_path"):
        abort(404, description="job result not found")
    p = safe_path_under_allowed(job["result_path"], include_export=True)
    termux_share_file(p)
    return jsonify({"ok": True})

@app.route("/api/media/<item_id>/export", methods=["POST"])
def api_export_start(item_id: str):
    item = get_item_or_404(item_id)
    if item["album_type"] != "internal":
        abort(400, description="export is only available for internal albums")
    data = request.json or {}
    fmt = str(data.get("format", "copy"))
    video_codec = str(data.get("video_codec") or "auto")
    job_id = create_job("export", "导出中")["id"]

    def run() -> None:
        try:
            export_job(job_id, item, fmt, video_codec=video_codec)
            set_job(job_id, status="done", progress=100)
        except Exception as exc:
            set_job(job_id, status="error", error=str(exc))
            log_exception("export job failed")

    threading.Thread(target=run, daemon=True).start()
    return jsonify({"job_id": job_id})


@app.route("/api/media/<item_id>/import", methods=["POST"])
def api_import_start(item_id: str):
    item = get_item_or_404(item_id)
    if item["album_type"] != "external":
        abort(400, description="import is only available for external albums")
    data = request.json or {}
    target_dir = str(data.get("target_dir", "")).strip()
    fmt = str(data.get("format") or (CONFIG["default_internal_video_format"] if item["media_type"] == "video" else CONFIG["default_internal_image_format"]))
    video_codec = str(data.get("video_codec") or "auto")
    allowed_targets = {x["path"] for x in list_internal_targets()}
    if target_dir not in allowed_targets:
        abort(403, description="invalid internal target")
    job_id = create_job("import", "导入中")["id"]

    def run() -> None:
        try:
            import_job(job_id, item, fmt, target_dir, video_codec=video_codec)
            set_job(job_id, status="done", progress=100)
            refresh_index_once()
        except Exception as exc:
            set_job(job_id, status="error", error=str(exc))
            log_exception("import job failed")

    threading.Thread(target=run, daemon=True).start()
    return jsonify({"job_id": job_id})


@app.route("/api/media/<item_id>/download", methods=["POST"])
def api_download_start(item_id: str):
    item = get_item_or_404(item_id)
    data = request.json or {}
    fmt = str(data.get("format", "copy"))
    video_codec = str(data.get("video_codec") or "auto")
    job_id = create_job("download", "准备下载") ["id"]

    def run() -> None:
        try:
            download_job(job_id, item, fmt, video_codec=video_codec)
            set_job(job_id, status="done", progress=100)
        except Exception as exc:
            set_job(job_id, status="error", error=str(exc))
            log_exception("download job failed")

    threading.Thread(target=run, daemon=True).start()
    return jsonify({"job_id": job_id})


@app.route("/thumb")
def thumb_file():
    raw = request.args.get("path")
    if not raw:
        abort(400, description="missing path")
    p = safe_path_under_allowed(raw, include_export=False)
    return send_file(p, mimetype="image/webp", conditional=True)


@app.route("/media")
def media_file():
    raw = request.args.get("path")
    if not raw:
        abort(400, description="missing path")
    p = safe_path_under_allowed(raw, include_export=False)
    with INDEX_LOCK:
        item = INDEX["by_path"].get(str(p))
    mime = (item or {}).get("mime") or mimetypes.guess_type(str(p))[0] or "application/octet-stream"
    return send_file(p, mimetype=mime, conditional=True)


@app.route("/download")
def download_file():
    raw = request.args.get("path")
    if not raw:
        abort(400, description="missing path")
    p = safe_path_under_allowed(raw, include_export=True)
    with INDEX_LOCK:
        item = INDEX["by_path"].get(str(p))
    mime = (item or {}).get("mime") or mimetypes.guess_type(str(p))[0] or "application/octet-stream"
    download_name = (item or {}).get("serve_name") or p.name
    return send_file(p, mimetype=mime, as_attachment=True, download_name=download_name)


@app.post("/api/reindex")
def api_reindex():
    refresh_index_once()
    return jsonify({"ok": True})


# ---------------- server ----------------
class QuietHandler(WSGIRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        return


class ThreadingWSGIServer(ThreadingMixIn, WSGIServer):
    daemon_threads = True


def get_item_or_404(item_id: str) -> dict[str, Any]:
    with INDEX_LOCK:
        item = INDEX["by_id"].get(item_id)
    if not item:
        abort(404, description="item not found")
    allowed_ids = visible_album_ids_for_request()
    if allowed_ids and item.get("root_id") not in allowed_ids:
        abort(403, description="item outside shared albums")
    return item


def check_runtime() -> None:
    missing = [b for b in ("ffmpeg", "ffprobe") if shutil.which(b) is None]
    if missing:
        raise RuntimeError(f"missing required binaries: {', '.join(missing)}")


def main() -> None:
    global CONFIG, THUMB_POOL
    setup_logging()
    CONFIG = ensure_config()
    load_lan_share_state()
    check_runtime()
    CACHE_ROOT.mkdir(parents=True, exist_ok=True)
    THUMB_ROOT.mkdir(parents=True, exist_ok=True)
    SHARE_CACHE_ROOT.mkdir(parents=True, exist_ok=True)
    logging.getLogger("werkzeug").disabled = True
    load_index_cache()
    THUMB_POOL = ProcessPoolExecutor(max_workers=max(1, int(CONFIG.get("thumb_workers", 4))))

    monitor = threading.Thread(target=monitor_loop, daemon=True)
    monitor.start()

    print(f"http://127.0.0.1:{CONFIG['port']}")

    try:
        server = make_server(CONFIG.get("listen_host", "0.0.0.0"), int(CONFIG["port"]), app, server_class=ThreadingWSGIServer, handler_class=QuietHandler)
        server.serve_forever()
    except Exception:
        log_exception("server crashed")
        raise
    finally:
        STOP_EVENT.set()
        if THUMB_POOL is not None:
            THUMB_POOL.shutdown(cancel_futures=True)


if __name__ == "__main__":
    main()
