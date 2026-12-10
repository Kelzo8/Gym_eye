"""Declarative exercise definitions: a primary signal for rep counting plus form rules."""

from __future__ import annotations

import statistics
from dataclasses import dataclass, field
from typing import Callable, ClassVar

from ..reps import MOVING, Phase, Rep


@dataclass
class Context:
    """What a rule's check sees. Index it with a feature name, e.g. `c["knee_angle"]`."""

    features: dict[str, float | None]
    phase: Phase
    velocity: float | None
    rep: Rep | None = None
    history: dict[str, list[float]] = field(default_factory=dict)

    def __getitem__(self, name: str) -> float | None:
        return self.features.get(name)

    def typical(self, name: str) -> float | None:
        """This person's usual peak of an `Exercise.personal` feature over their earlier reps, or None before any."""
        peaks = self.history.get(name)
        return statistics.median(peaks) if peaks else None


@dataclass(frozen=True)
class Rule:
    """A form check. `check` returns True when form is wrong.

    A check that compares a missing (None) feature raises TypeError and is treated as "can't tell".
    """

    id: str
    message: str
    check: Callable[[Context], bool]
    severity: str = "warn"  # "warn" stops the rep counting as good; "tip" doesn't
    # "frame": checked every frame in `phases`, but only reported once a rep is under way (see Analyzer);
    # "rep": once per finished rep
    when: str = "frame"
    phases: tuple[Phase, ...] = MOVING
    joints: tuple[str, ...] = ()  # body parts to highlight: ear, shoulder, elbow, wrist, hip, knee, ankle, heel, toe
    hold: float = 0.25  # seconds a frame rule must persist before firing
    cooldown: float = 6.0  # minimum seconds between repeats; reset at the start of each rep

    def violated(self, ctx: Context) -> bool:
        try:
            return bool(self.check(ctx))
        except TypeError:
            return False


class Exercise:
    """Subclass this in a new module in this package; it is discovered automatically."""

    name: ClassVar[str]
    label: ClassVar[str]
    description: ClassVar[str] = ""
    setup_hint: ClassVar[str] = ""
    preferred_view: ClassVar[str] = "side"  # "side" | "front" | "any"

    # Rep counting runs on this feature (degrees). A movement starting above `start_min` that drops by
    # at least `min_rom` is an attempt; it only counts as a rep if it gets below `depth`.
    # Reaching `up_threshold` on the way back up completes it early.
    signal: ClassVar[str]
    up_threshold: ClassVar[float]
    start_min: ClassVar[float]
    min_rom: ClassVar[float] = 30.0
    depth: ClassVar[float | None] = None
    shallow_message: ClassVar[str] = "Go lower: that rep didn't count"

    required: ClassVar[tuple[str, ...]] = ()  # body parts that must be in frame
    calibrated: ClassVar[tuple[str, ...]] = ()  # features measured relative to their standing value
    personal: ClassVar[tuple[str, ...]] = ()  # features whose per-rep peak is tracked for `Context.typical`
    ready_hint: ClassVar[str] = ""
    rules: ClassVar[tuple[Rule, ...]] = ()

    @classmethod
    def ready(cls, features: dict[str, float | None]) -> bool:
        """Whether the body is in the starting position, so reps may begin."""
        return True

    @classmethod
    def info(cls) -> dict:
        return {
            "name": cls.name,
            "label": cls.label,
            "description": cls.description,
            "setup_hint": cls.setup_hint,
            "preferred_view": cls.preferred_view,
            "signal": cls.signal,
            "shallow_message": cls.shallow_message,
            "rules": [{"id": r.id, "message": r.message, "severity": r.severity} for r in cls.rules],
        }
