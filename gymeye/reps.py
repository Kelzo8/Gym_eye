"""Rep counting from one joint-angle signal and its time derivative."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Callable


class Phase(str, Enum):
    TOP = "top"
    DESCENDING = "descending"
    ASCENDING = "ascending"


MOVING = (Phase.DESCENDING, Phase.ASCENDING)

# Per-rep stats a rule can check once a rep has finished: (unit, description), in the rep's signal units
REP_FEATURES = {
    "top": ("°", "Signal at the start of the rep"),
    "bottom": ("°", "Lowest signal reached"),
    "end": ("°", "Highest signal reached after the rep (lockout)"),
    "rom": ("°", "Range of motion: top − bottom"),
    "descent_s": ("s", "Time from the top to the bottom"),
    "ascent_s": ("s", "Time from the bottom back to the top"),
}
ALL_PHASES = tuple(Phase)


@dataclass
class Rep:
    index: int
    t_start: float
    top: float
    bottom: float
    t_bottom: float
    t_end: float = 0.0
    end: float = 0.0  # highest angle reached after the rep, i.e. the lockout
    at_bottom: dict[str, float | None] = field(default_factory=dict)
    peaks: dict[str, float] = field(default_factory=dict)  # max of each `Exercise.personal` feature during the rep
    extremes: dict[str, float] = field(default_factory=dict)  # deepest value of a depth feature during the rep
    faults: set[str] = field(default_factory=set)

    @property
    def rom(self) -> float:
        return self.top - self.bottom

    @property
    def descent_s(self) -> float:
        return self.t_bottom - self.t_start

    @property
    def ascent_s(self) -> float:
        return self.t_end - self.t_bottom

    def summary(self) -> dict:
        return {
            "index": self.index,
            "top": round(self.top, 1),
            "bottom": round(self.bottom, 1),
            "end": round(self.end, 1),
            "descent_s": round(self.descent_s, 2),
            "ascent_s": round(self.ascent_s, 2),
            "faults": sorted(self.faults),
        }


class RepCounter:
    """TOP → DESCENDING → ASCENDING → TOP state machine.

    Turning points come from the sign of the angular velocity rather than fixed angle
    thresholds, so a shallow attempt is still recognised and reported as "shallow" instead of
    vanishing silently; it just isn't counted. Hysteresis comes from `start_drop` and `turn_velocity`.
    """

    def __init__(self, up_threshold: float, start_min: float, min_rom: float,
                 deep_enough: Callable[[Rep], bool | None] | None = None,
                 start_drop: float = 12.0,
                 turn_velocity: float = 15.0, settle_s: float = 0.4, finish_fraction: float = 0.75) -> None:
        self.up_threshold = up_threshold
        self.start_min = start_min
        self.min_rom = min_rom
        self.deep_enough = deep_enough
        self.start_drop = start_drop
        self.turn_velocity = turn_velocity
        self.settle_s = settle_s
        self.finish_fraction = finish_fraction

        self.phase = Phase.TOP
        self.count = 0
        self.top: float | None = None
        self.t_top = 0.0
        self.current: Rep | None = None
        self.pending: Rep | None = None  # counted, but lockout not yet known
        self._still_since: float | None = None
        self._ascent_peak = 0.0

    def update(self, t: float, value: float | None, velocity: float | None, can_start: bool = True,
               fast: float | None = None) -> list[tuple[str, Rep]]:
        """`fast` is an unsmoothed copy of `value`, used only to notice the top of a rep sooner.

        Returns events: ("start", rep), ("count", rep), ("shallow", rep) for an attempt that
        `deep_enough` doesn't confirm (False, or None for "can't tell"), ("abort", rep) for a twitch smaller than `min_rom`, and ("final", rep) once lockout is known."""
        events: list[tuple[str, Rep]] = []
        if value is None or velocity is None:
            return events

        if self.phase is Phase.TOP:
            if not can_start:
                self.top = None
            elif self.top is None or value > self.top:
                self.top, self.t_top = value, t
            if self.pending is not None:
                self.pending.end = max(self.pending.end, value)
                self._still_since = (self._still_since or t) if abs(velocity) < self.turn_velocity else None
                if (self._still_since is not None and t - self._still_since >= self.settle_s) or t - self.pending.t_end > 2.0:
                    events.append(self._finalize())
            if can_start and self.top is not None and self.top >= self.start_min and value < self.top - self.start_drop:
                if self.pending is not None:
                    events.append(self._finalize())
                self.current = Rep(self.count + 1, self.t_top, self.top, value, t)
                self.phase = Phase.DESCENDING
                events.append(("start", self.current))

        elif self.phase is Phase.DESCENDING:
            rep = self.current
            if value < rep.bottom:
                rep.bottom, rep.t_bottom = value, t
            if value > rep.top - self.start_drop / 2 and rep.top - rep.bottom < self.min_rom:
                # Drifted back up without real depth: a wobble while standing, not a rep
                events.append(("abort", rep))
                self._reset_top(value, t)
            elif velocity > self.turn_velocity:
                if rep.top - rep.bottom >= self.min_rom:
                    self.phase = Phase.ASCENDING
                    self._ascent_peak = value
                else:
                    events.append(("abort", rep))
                    self._reset_top(value, t)

        elif self.phase is Phase.ASCENDING:
            rep = self.current
            # The peak so far, not the current value: at low frame rates the top can fall between frames,
            # and the next frame may already be on the way down
            self._ascent_peak = max(self._ascent_peak, value, fast if fast is not None else value)
            risen = (self._ascent_peak - rep.bottom) / max(rep.top - rep.bottom, 1e-6)
            if self._ascent_peak >= self.up_threshold or (risen >= self.finish_fraction and velocity < self.turn_velocity):
                rep.t_end, rep.end = t, self._ascent_peak
                if self.deep_enough is not None and not self.deep_enough(rep):
                    events.append(("shallow", rep))
                    self._reset_top(self._ascent_peak, t)
                    return events
                self.count += 1
                self.pending = rep
                self._still_since = None
                events.append(("count", rep))
                # The next rep starts from the highest point reached, even if we're already past it
                self._reset_top(self._ascent_peak, t)
            elif velocity < -self.turn_velocity:
                self.phase = Phase.DESCENDING
        return events

    def _reset_top(self, value: float, t: float) -> None:
        self.phase = Phase.TOP
        self.current = None
        self.top, self.t_top = value, t

    def abort(self) -> Rep | None:
        """Abandons a rep in progress, e.g. when the person leaves the starting position."""
        rep = self.current
        if rep is not None:
            self.phase = Phase.TOP
            self.current = None
            self.top = None
        return rep

    def flush(self) -> Rep | None:
        """Finalizes a counted rep whose lockout hasn't settled yet, e.g. when the session ends."""
        return self._finalize()[1] if self.pending is not None else None

    def _finalize(self) -> tuple[str, Rep]:
        rep, self.pending = self.pending, None
        return ("final", rep)
