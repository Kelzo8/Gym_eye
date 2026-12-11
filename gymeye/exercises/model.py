"""Exercises as data: parsed from plain JSON files, validated, and evaluated against the analysis."""

from __future__ import annotations

import re
import statistics
from dataclasses import dataclass, field

from ..geometry import FEATURES, JOINTS
from ..reps import ALL_PHASES, MOVING, REP_FEATURES, Phase, Rep

# Format 2 adds depth conditions on other features. Files are written with the lowest format that
# holds them, so a server too old to read one says so instead of rejecting a field
FORMAT = 2
NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
VIEWS = ("side", "front", "any")
SEVERITIES = ("warn", "tip")
# When a rule is checked: frame rules use per-frame features, "after_rep" rules use REP_FEATURES
DURING = {
    "reps": MOVING,
    "descent": (Phase.DESCENDING,),
    "ascent": (Phase.ASCENDING,),
    "always": ALL_PHASES,
    "after_rep": (),
}
ANGLE_FEATURES = tuple(name for name, (unit, _) in FEATURES.items() if unit == "°")


class ExerciseError(ValueError):
    def __init__(self, errors: list[str]) -> None:
        super().__init__("; ".join(errors))
        self.errors = errors


@dataclass
class Context:
    """What a rule sees: this frame's features, the rep (for after-rep rules) and earlier reps' peaks."""

    features: dict[str, float | None]
    phase: Phase
    velocity: float | None
    rep: Rep | None = None
    history: dict[str, list[float]] = field(default_factory=dict)

    def __getitem__(self, name: str) -> float | None:
        return self.features.get(name)

    def value(self, feature: str, after_rep: bool) -> float | None:
        if after_rep:
            return getattr(self.rep, feature) if self.rep is not None else None
        return self.features.get(feature)

    def typical(self, name: str) -> float | None:
        """This person's usual peak of a feature over their earlier reps, or None before any."""
        peaks = self.history.get(name)
        return statistics.median(peaks) if peaks else None


@dataclass(frozen=True)
class Condition:
    """`feature` above or below `limit`. With a tolerance, the limit tightens to the person's typical rep ± tolerance."""

    feature: str
    above: bool
    limit: float
    tolerance: float | None = None

    def met_by(self, value: float) -> bool:
        return value > self.limit if self.above else value < self.limit

    def holds(self, ctx: Context, after_rep: bool = False) -> bool:
        value = ctx.value(self.feature, after_rep)
        if value is None:
            return False
        limit = self.limit
        typical = ctx.typical(self.feature) if self.tolerance is not None else None
        if typical is not None:
            limit = min(limit, typical + self.tolerance) if self.above else max(limit, typical - self.tolerance)
        return value > limit if self.above else value < limit

    def to_dict(self) -> dict:
        d = {"feature": self.feature, "above" if self.above else "below": self.limit}
        if self.tolerance is not None:
            d["personal_tolerance"] = self.tolerance
        return d


@dataclass(frozen=True)
class Rule:
    id: str
    message: str
    condition: Condition
    severity: str = "warn"  # "warn" stops the rep counting as good and silences its number; "tip" doesn't
    during: str = "reps"
    joints: tuple[str, ...] = ()  # body parts highlighted while the rule is broken
    hold: float = 0.25  # seconds a frame rule must persist before it fires
    cooldown: float = 6.0  # minimum seconds between repeats; reset at the start of each rep

    @property
    def when(self) -> str:
        return "rep" if self.during == "after_rep" else "frame"

    @property
    def phases(self) -> tuple[Phase, ...]:
        return DURING[self.during]

    def violated(self, ctx: Context) -> bool:
        return self.condition.holds(ctx, after_rep=self.when == "rep")

    def to_dict(self) -> dict:
        d = {"id": self.id, "message": self.message, "severity": self.severity, "during": self.during,
             **self.condition.to_dict()}
        if self.joints:
            d["joints"] = list(self.joints)
        if self.when == "frame":
            d["hold"] = self.hold
            d["cooldown"] = self.cooldown
        return d


@dataclass(frozen=True)
class Exercise:
    name: str
    label: str
    signal: str
    up_threshold: float  # reaching this on the way up completes a rep early
    start_min: float  # a rep can only start from above this
    min_rom: float = 30.0  # a movement smaller than this is a wobble, not a rep
    # A rep only counts if it gets deep enough: the signal below this angle, or a condition on another
    # feature met at the rep's deepest point (e.g. hip within reach of knee height)
    depth: float | Condition | None = None
    shallow_message: str = "Go lower: that rep didn't count"
    description: str = ""
    setup_hint: str = ""
    preferred_view: str = "side"
    required: tuple[str, ...] = ()  # body parts that must be in frame
    calibrated: tuple[str, ...] = ()  # features measured relative to their standing value
    ready_condition: Condition | None = None  # the starting position, e.g. lying horizontal for push-ups
    ready_hint: str = ""
    rules: tuple[Rule, ...] = ()

    @property
    def personal(self) -> tuple[str, ...]:
        """Features whose per-rep peak is tracked, for rules judged against the person's typical rep."""
        return tuple(dict.fromkeys(r.condition.feature for r in self.rules if r.condition.tolerance is not None))

    def ready(self, features: dict[str, float | None]) -> bool:
        if self.ready_condition is None:
            return True
        return self.ready_condition.holds(Context(features, Phase.TOP, None))

    def info(self) -> dict:
        return {
            "name": self.name,
            "label": self.label,
            "description": self.description,
            "setup_hint": self.setup_hint,
            "preferred_view": self.preferred_view,
            "signal": self.signal,
            "shallow_message": self.shallow_message,
            "rules": [{"id": r.id, "message": r.message, "severity": r.severity} for r in self.rules],
        }

    def to_dict(self) -> dict:
        reps = {"signal": self.signal, "top": self.up_threshold, "start_above": self.start_min, "min_range": self.min_rom}
        if self.depth is not None:
            reps["depth"] = self.depth.to_dict() if isinstance(self.depth, Condition) else self.depth
            reps["shallow_message"] = self.shallow_message
        d = {
            "format": 2 if isinstance(self.depth, Condition) else 1,
            "name": self.name,
            "label": self.label,
            "description": self.description,
            "setup_hint": self.setup_hint,
            "view": self.preferred_view,
            "reps": reps,
            "required": list(self.required),
            "calibrated": list(self.calibrated),
        }
        if self.ready_condition is not None:
            d["ready"] = {**self.ready_condition.to_dict(), "hint": self.ready_hint}
        d["rules"] = [r.to_dict() for r in self.rules]
        return d


def parse(data: object) -> Exercise:
    """Builds an Exercise from its JSON form, raising ExerciseError listing every problem found."""
    errors: list[str] = []
    v = _Validator(errors)
    if not isinstance(data, dict):
        raise ExerciseError(["the file must contain a JSON object"])

    if data.get("format", 1) not in range(1, FORMAT + 1):
        errors.append(f"format: this version of GymEye reads formats up to {FORMAT}; update it to load this file")
    name = v.text(data, "name", "name")
    if name and not NAME.match(name):
        errors.append("name: use 1–40 lowercase letters, digits, - or _, starting with a letter or digit")
    label = v.text(data, "label", "label")
    view = v.choice(data, "view", "view", VIEWS, default="side")
    required = v.names(data, "required", "required", JOINTS)
    calibrated = v.names(data, "calibrated", "calibrated", FEATURES)

    reps = data.get("reps")
    if not isinstance(reps, dict):
        errors.append("reps: required, with signal, top, start_above and min_range")
        reps = {}
    signal = v.choice(reps, "signal", "reps.signal", ANGLE_FEATURES)
    top = v.number(reps, "top", "reps.top", 0, 180)
    start = v.number(reps, "start_above", "reps.start_above", 0, 180)
    min_rom = v.number(reps, "min_range", "reps.min_range", 1, 180, default=30.0)
    if isinstance(reps.get("depth"), dict):
        depth = v.condition(reps["depth"], "reps.depth", FEATURES, allow_personal=False)
    else:
        depth = v.number(reps, "depth", "reps.depth", 0, 180, optional=True)
    if top is not None and start is not None and start > top:
        errors.append("reps.start_above: must not be above reps.top")
    if isinstance(depth, float) and start is not None and depth >= start:
        errors.append("reps.depth: must be below reps.start_above")

    ready, ready_hint = None, ""
    if data.get("ready") is not None:
        if isinstance(data["ready"], dict):
            ready = v.condition(data["ready"], "ready", FEATURES, allow_personal=False)
            ready_hint = v.text(data["ready"], "hint", "ready.hint", optional=True) or ""
        else:
            errors.append("ready: must be an object like {\"feature\": ..., \"above\": ...}")

    rules = []
    raw_rules = data.get("rules", [])
    if not isinstance(raw_rules, list):
        errors.append("rules: must be a list")
        raw_rules = []
    seen = set()
    for i, raw in enumerate(raw_rules):
        rule = v.rule(raw, f"rules[{i}]")
        if rule is None:
            continue
        if rule.id in seen:
            errors.append(f"rules[{i}].id: \"{rule.id}\" is used by another rule")
        seen.add(rule.id)
        rules.append(rule)

    if errors:
        raise ExerciseError(errors)
    return Exercise(
        name=name, label=label, signal=signal, up_threshold=top, start_min=start, min_rom=min_rom, depth=depth,
        shallow_message=v.text(reps, "shallow_message", "reps.shallow_message", optional=True)
        or "Go lower: that rep didn't count",
        description=v.text(data, "description", "description", optional=True) or "",
        setup_hint=v.text(data, "setup_hint", "setup_hint", optional=True) or "",
        preferred_view=view, required=required, calibrated=calibrated,
        ready_condition=ready, ready_hint=ready_hint, rules=tuple(rules),
    )


class _Validator:
    def __init__(self, errors: list[str]) -> None:
        self.errors = errors

    def text(self, d: dict, key: str, path: str, optional: bool = False) -> str | None:
        value = d.get(key)
        if value is None or value == "":
            if not optional:
                self.errors.append(f"{path}: required")
            return None
        if not isinstance(value, str):
            self.errors.append(f"{path}: must be text")
            return None
        return value.strip()

    def number(self, d: dict, key: str, path: str, lo: float, hi: float,
               default: float | None = None, optional: bool = False) -> float | None:
        value = d.get(key)
        if value is None:
            if default is None and not optional:
                self.errors.append(f"{path}: required")
            return default
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            self.errors.append(f"{path}: must be a number")
            return None
        if not lo <= value <= hi:
            self.errors.append(f"{path}: must be between {lo:g} and {hi:g}")
            return None
        return float(value)

    def choice(self, d: dict, key: str, path: str, options, default: str | None = None) -> str | None:
        value = d.get(key, default)
        if value not in options:
            self.errors.append(f"{path}: must be one of {', '.join(options)}")
            return None
        return value

    def names(self, d: dict, key: str, path: str, options) -> tuple[str, ...]:
        value = d.get(key, [])
        if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
            self.errors.append(f"{path}: must be a list of names")
            return ()
        unknown = [x for x in value if x not in options]
        if unknown:
            self.errors.append(f"{path}: unknown {', '.join(unknown)} (choose from {', '.join(options)})")
        return tuple(x for x in value if x in options)

    def condition(self, d: dict, path: str, features, allow_personal: bool) -> Condition | None:
        feature = self.choice(d, "feature", f"{path}.feature", tuple(features))
        has_above, has_below = "above" in d, "below" in d
        if has_above == has_below:
            self.errors.append(f"{path}: give exactly one of \"above\" or \"below\"")
            return None
        limit = self.number(d, "above" if has_above else "below", f"{path}.{'above' if has_above else 'below'}",
                            -1000, 1000)
        tolerance = None
        if d.get("personal_tolerance") is not None:
            if allow_personal:
                tolerance = self.number(d, "personal_tolerance", f"{path}.personal_tolerance", 0, 180)
            else:
                self.errors.append(f"{path}.personal_tolerance: only allowed on rules checked during reps")
        if feature is None or limit is None:
            return None
        return Condition(feature, has_above, limit, tolerance)

    def rule(self, raw: object, path: str) -> Rule | None:
        if not isinstance(raw, dict):
            self.errors.append(f"{path}: must be an object")
            return None
        before = len(self.errors)
        rule_id = self.text(raw, "id", f"{path}.id")
        if rule_id and not NAME.match(rule_id):
            self.errors.append(f"{path}.id: use lowercase letters, digits, - or _")
        message = self.text(raw, "message", f"{path}.message")
        severity = self.choice(raw, "severity", f"{path}.severity", SEVERITIES, default="warn")
        during = self.choice(raw, "during", f"{path}.during", tuple(DURING), default="reps")
        after_rep = during == "after_rep"
        condition = self.condition(raw, path, REP_FEATURES if after_rep else FEATURES, allow_personal=not after_rep)
        joints = self.names(raw, "joints", f"{path}.joints", JOINTS)
        hold = self.number(raw, "hold", f"{path}.hold", 0, 10, default=0.25)
        cooldown = self.number(raw, "cooldown", f"{path}.cooldown", 0, 120, default=6.0)
        if len(self.errors) > before:
            return None
        return Rule(rule_id, message, condition, severity, during, joints, hold, cooldown)
