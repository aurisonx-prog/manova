"""Model files: where they live and how to fetch them from the official MediaPipe bucket."""

from __future__ import annotations

import logging
import os
import shutil
import tempfile
import urllib.request
from pathlib import Path

log = logging.getLogger(__name__)

HAND_LANDMARKER = "hand_landmarker.task"
MODEL_URLS = {
    HAND_LANDMARKER: (
        "https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/latest/hand_landmarker.task",
        "https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/1/hand_landmarker.task",
    ),
}
MIN_SIZE = 1_000_000  # bytes; the hand landmarker bundle is about 7.5 MB


def project_root() -> Path | None:
    """Repository root when running from a source checkout, else None."""
    root = Path(__file__).resolve().parents[2]
    return root if (root / "pyproject.toml").exists() else None


def models_dir() -> Path:
    env = os.environ.get("HORIZONX_MODELS_DIR")
    if env:
        return Path(env)
    root = project_root()
    return root / "models" if root else Path.home() / ".horizonx" / "models"


def default_model_path() -> Path:
    env = os.environ.get("HORIZONX_MODEL")
    return Path(env) if env else models_dir() / HAND_LANDMARKER


def download(name: str = HAND_LANDMARKER, force: bool = False, dest_dir: Path | None = None) -> Path:
    dest_dir = Path(dest_dir) if dest_dir else models_dir()
    dest = dest_dir / name
    if dest.exists() and dest.stat().st_size >= MIN_SIZE and not force:
        log.info("Model already present: %s", dest)
        return dest
    dest_dir.mkdir(parents=True, exist_ok=True)
    last_error: Exception | None = None
    for url in MODEL_URLS[name]:
        fd, tmp = tempfile.mkstemp(dir=dest_dir, suffix=".part")
        os.close(fd)
        try:
            log.info("Downloading %s", url)
            with urllib.request.urlopen(url, timeout=60) as resp, open(tmp, "wb") as out:
                shutil.copyfileobj(resp, out)
            size = os.path.getsize(tmp)
            if size < MIN_SIZE:
                raise OSError(f"downloaded file is too small ({size} bytes)")
            os.replace(tmp, dest)
            log.info("Saved %s (%.1f MB)", dest, dest.stat().st_size / 1e6)
            return dest
        except OSError as exc:  # URLError and HTTPError are OSError subclasses
            last_error = exc
            log.warning("Download failed from %s: %s", url, exc)
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)
    raise RuntimeError(f"Could not download {name}: {last_error}")
