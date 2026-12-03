"""Mode registry. A mode decides *what* the user wants; outputs decide *how* to do it."""

from __future__ import annotations

from horizonx.config import Config, ConfigError
from horizonx.gestures.bindings import parse_bindings
from horizonx.interaction.modes.base import Mode
from horizonx.interaction.modes.desktop import DesktopMode
from horizonx.interaction.modes.tv import TvMode


class PresentationMode(Mode):
    """Slides and media: swipes and pinch from bindings only, no pointer."""

    name = "presentation"


MODE_CLASSES: dict[str, type[Mode]] = {
    "desktop": DesktopMode,
    "tv": TvMode,
    "presentation": PresentationMode,
}


def create_mode(name: str, cfg: Config) -> Mode:
    if name not in MODE_CLASSES:
        raise ConfigError(f"Unknown mode '{name}' (known: {', '.join(MODE_CLASSES)})")
    return MODE_CLASSES[name](cfg, parse_bindings(cfg.bindings_for(name)))


__all__ = ["MODE_CLASSES", "DesktopMode", "Mode", "PresentationMode", "TvMode", "create_mode"]
