"""TV mode: D-pad navigation for 10-foot interfaces (Android TV, Roku, Tizen, webOS, Kodi...).

Point (index finger) and move = joystick with auto-repeat. Swipes, pinch,
fist, victory, rock and thumbs come from the bindings.
"""

from __future__ import annotations

from horizonx.config import Config
from horizonx.core.types import GestureEvent, Intent, Pose
from horizonx.gestures.bindings import Binding
from horizonx.gestures.recognizer import HandState
from horizonx.interaction.joystick import Joystick
from horizonx.interaction.modes.base import Mode


class TvMode(Mode):
    name = "tv"

    def __init__(self, cfg: Config, bindings: list[Binding]) -> None:
        super().__init__(cfg, bindings)
        self.joystick = Joystick(cfg.joystick)
        self._pose = Pose(cfg.joystick.pose)

    def continuous(self, st: HandState, events: list[GestureEvent]) -> list[Intent]:
        if st.pose is not self._pose or st.anchor is None:
            self.joystick.reset()
            return []
        if not st.visible:  # short dropout: hold the joystick state
            return []
        command = self.joystick.update(st.t, *st.offset())
        return [Intent.cmd(command, repeat=self.joystick.repeating)] if command else []

    def release(self) -> list[Intent]:
        self.joystick.reset()
        return super().release()
