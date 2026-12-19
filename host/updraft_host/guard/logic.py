"""The guard's decisions, with no Windows calls so they can be tested exhaustively.

Events the Updraft executor injects carry ``AGENT_TAG`` in ``dwExtraInfo`` and the OS's injected flag, and are
ignored. Everything else counts as the user, including input injected by other software (fail closed).
"""

from __future__ import annotations

from dataclasses import dataclass

from updraft_host.input.tag import AGENT_TAG

VK_ESCAPE = 0x1B
MOVE_THRESHOLD_PX = 4
DOUBLE_ESC_SECONDS = 1.0
TRAVEL_LIMIT_PX = (
    12  # the user's own moves, added up since arm, however slow and however often the agent moves
)
HARD_STOP_HOLD_SECONDS = 1.5  # after Esc twice, arming is refused for this long
HOOK_SILENCE_MS = 500


def hooks_missed_input(last_input_tick: int, last_hook_tick: int) -> bool:
    """True if Windows has seen input clearly later than our hooks last did. Windows removes a low-level hook
    without telling anyone if a callback is ever too slow, and then INV-1 would be silently gone. Both
    arguments are GetTickCount values, which wrap around after 49 days."""
    behind = (last_input_tick - last_hook_tick) & 0xFFFFFFFF
    return HOOK_SILENCE_MS < behind < 0x80000000


@dataclass
class GuardLogic:
    armed: bool = False
    _anchor: tuple[int, int] | None = None
    _last_escape: float | None = None
    _escape_down: bool = False
    _hard_stop: float | None = None
    _prev: tuple[int, int] | None = None  # where the last mouse event of any kind left the pointer
    _travel: int = 0  # how far the user's own moves have carried it since arm, whatever the agent did between

    def may_arm(self, now: float) -> bool:
        """False for a moment after Esc twice, so that a command already on its way cannot undo the stop."""
        return self._hard_stop is None or now - self._hard_stop > HARD_STOP_HOLD_SECONDS

    def arm(self) -> None:
        self.armed = True
        self._anchor = None
        self._prev = None
        self._travel = 0

    def disarm(self) -> None:
        self.armed = False

    def on_key(self, vk: int, down: bool, injected: bool, extra: int, now: float) -> str | None:
        """The reason to pause, or None."""
        if injected and extra == AGENT_TAG:
            return None
        if vk == VK_ESCAPE:
            if not down:
                self._escape_down = False
            elif not self._escape_down:  # auto-repeat of a held key is one press
                self._escape_down = True
                if self._last_escape is not None and now - self._last_escape <= DOUBLE_ESC_SECONDS:
                    self._last_escape = None
                    self._hard_stop = now
                    self.armed = False
                    return "esc_esc"  # a hard stop works whether or not the agent is armed (INV-3)
                self._last_escape = now
        if down and self.armed:
            self.armed = False
            return "keyboard"
        return None

    def on_mouse(self, is_move: bool, x: int, y: int, injected: bool, extra: int) -> str | None:
        before = self._prev
        self._prev = (x, y)
        if injected and extra == AGENT_TAG:
            self._anchor = (x, y)  # the user's movement is measured from where the agent left the pointer
            return None
        if not self.armed:
            return None
        if is_move:
            if before is not None:  # a slow hand during the agent's glide never passes 4 px between two steps
                self._travel += max(abs(x - before[0]), abs(y - before[1]))
                if self._travel > TRAVEL_LIMIT_PX:
                    self.armed = False
                    return "mouse"
            if self._anchor is None:
                self._anchor = (x, y)
                return None
            ax, ay = self._anchor
            if abs(x - ax) <= MOVE_THRESHOLD_PX and abs(y - ay) <= MOVE_THRESHOLD_PX:
                return None
        self.armed = False
        return "mouse"
