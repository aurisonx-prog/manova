"""The Tauri app (ui/) embeds a copy of the engine's reference viewer: keep them identical."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8").replace("\r\n", "\n")


def test_tauri_main_window_is_the_engine_viewer():
    viewer = ROOT / "src" / "horizonx" / "server" / "viewer.html"
    app_page = ROOT / "ui" / "index.html"
    assert _text(app_page) == _text(viewer), (
        "ui/index.html differs from src/horizonx/server/viewer.html: "
        "edit the viewer, then copy it over ui/index.html"
    )
