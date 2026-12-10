"""Per-frame analysis: smoothing → features → setup checks → rep counting → form rules."""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass

import numpy as np

from .exercises import Context, Exercise
from .filters import Derivative, LandmarkSmoother, OneEuroFilter
from .geometry import body_yaw, body_yaw_3d, classify_view, extract_features, framing, pick_side, side_indices
from .pose import Pose
from .reps import Phase, Rep, RepCounter

MIN_BODY_EXTENT = 0.35  # fraction of the frame the body should span
CALIBRATION_RATE = 0.05  # per-frame update rate for standing baselines


@dataclass
class FilterParams:
    min_cutoff: float = 1.5  # Hz, smoothing when still
    beta: float = 5.0  # how fast the cutoff rises with landmark speed (normalised image units/s)
    velocity_cutoff: float = 3.0  # Hz, for the angular velocity used to find turning points


class Analyzer:
    def __init__(self, exercise: type[Exercise], params: FilterParams | None = None) -> None:
        self.ex = exercise
        self.params = params or FilterParams()
        self.smoother = LandmarkSmoother(self.params.min_cutoff, self.params.beta)
        self.derivative = Derivative(self.params.velocity_cutoff)
        self.yaw_filter = OneEuroFilter(min_cutoff=1.0)
        self.counter = RepCounter(exercise.up_threshold, exercise.start_min, exercise.min_rom, exercise.depth)
        self.side: str | None = None
        self.view: str | None = None
        self.baseline: dict[str, float] = {}
        self.good_reps = 0
        self.shallow = 0
        self.last_rep: Rep | None = None
        self._held: dict[str, float] = {}
        self._last_fired: dict[str, float] = {}
        self.rep_log: list[Rep] = []
        self.shown: Counter[str] = Counter()
        self._severity = {r.id: r.severity for r in exercise.rules}
        self.history: dict[str, list[float]] = {name: [] for name in exercise.personal}

    def update(self, pose: Pose | None, t: float) -> dict:
        out = {
            "phase": self.counter.phase.value,
            "reps": self.counter.count,
            "good_reps": self.good_reps,
            "events": [],
            "active": [],
            "highlight": [],
            "landmarks": None,
            "last_rep": self.last_rep.summary() if self.last_rep else None,
        }
        if pose is None:
            self._held.clear()
            out["setup"] = {"ok": False, "messages": ["No person detected"]}
            return out

        smooth = self.smoother(pose, t)
        side = pick_side(smooth.visibility, self.side)
        if side != self.side:
            # Standing baselines were measured on the other foot
            self.baseline.clear()
        self.side = side
        joints = side_indices(self.side)
        features = extract_features(smooth.pixels(), smooth.world, smooth.visibility, self.side)
        raw = extract_features(pose.pixels(), pose.world, pose.visibility, self.side)
        # Raw landmarks: the smoother holds hidden ones (the far shoulder when side-on) at stale positions
        yaw = float(self.yaw_filter(body_yaw(pose.pixels()), t))
        # Stance can't change mid-rep, but squatting spreads the hip landmarks and lowers apparent yaw
        if self.counter.phase is Phase.TOP or self.view is None:
            self.view = classify_view(yaw, self.view)
        view = self.view

        messages = self._setup_messages(smooth, joints, view)
        ready = not messages and self.ex.ready(features)
        if not messages and not ready:
            messages.append(self.ex.ready_hint)

        value = features.get(self.ex.signal)
        velocity = self.derivative(value, t)
        self._calibrate(features, velocity)
        events = []
        for kind, rep in self.counter.update(t, value, velocity, can_start=ready, fast=raw.get(self.ex.signal)):
            if kind == "count":
                events.append(self._announce(rep))
            elif kind == "start":
                # Cooldowns stop a cue repeating within a rep; a fault in a new rep should always be heard
                self._last_fired.clear()
            elif kind == "final":
                events += self._finish_rep(rep, features, velocity)
            elif kind == "shallow":
                self.shallow += 1
                events.append({"id": "shallow", "message": self.ex.shallow_message, "severity": "warn"})
        if self.counter.current is not None:
            rep = self.counter.current
            if rep.t_bottom == t:
                rep.at_bottom = dict(features)
            for name in self.ex.personal:
                if features.get(name) is not None:
                    rep.peaks[name] = max(rep.peaks.get(name, features[name]), features[name])

        active = []
        if not messages or self.counter.phase is not Phase.TOP:
            ctx = Context(features, self.counter.phase, velocity, history=self.history)
            active = self._frame_rules(ctx, t, events)

        self.shown.update(e["id"] for e in events)
        out.update(
            phase=self.counter.phase.value,
            reps=self.counter.count,
            good_reps=self.good_reps,
            events=events,
            active=[r.id for r in active],
            highlight=sorted({joints[j] for r in active for j in r.joints}),
            landmarks=np.round(smooth.image, 4).tolist(),
            visibility=np.round(smooth.visibility, 2).tolist(),
            side=self.side,
            view={"yaw": round(yaw, 1), "yaw_3d": round(body_yaw_3d(smooth.world), 1), "label": view},
            setup={"ok": not messages, "messages": messages},
            signal={
                "name": self.ex.signal,
                "value": _round(value),
                "raw": _round(raw.get(self.ex.signal)),
                "value_3d": _round(features.get(f"{self.ex.signal}_3d")),
                "velocity": _round(velocity),
            },
            features={k: _round(v, 3) for k, v in features.items()},
            last_rep=self.last_rep.summary() if self.last_rep else None,
        )
        return out

    def _setup_messages(self, pose: Pose, joints: dict[str, int], view: str) -> list[str]:
        messages = []
        missing, extent = framing(pose.image, pose.visibility, [joints[j] for j in self.ex.required])
        if missing:
            names = sorted({name for name, i in joints.items() if i in missing})
            messages.append(f"Get your whole body in frame (can't see: {', '.join(names)})")
        elif extent < MIN_BODY_EXTENT:
            messages.append("Move closer to the camera")
        if self.ex.preferred_view == "side" and view != "side":
            messages.append("Turn side-on to the camera")
        elif self.ex.preferred_view == "front" and view != "front":
            messages.append("Face the camera")
        return messages

    def _calibrate(self, features: dict[str, float | None], velocity: float | None) -> None:
        """Makes `Exercise.calibrated` features relative to their value while standing still at the top.

        Cancels fixed offsets such as camera tilt, and landmark placement (the heel landmark sits above the sole).
        """
        still = self.counter.phase is Phase.TOP and velocity is not None and abs(velocity) < self.counter.turn_velocity
        for name in self.ex.calibrated:
            value = features.get(name)
            if value is None:
                continue
            if still:
                base = self.baseline.get(name, value)
                self.baseline[name] = base + CALIBRATION_RATE * (value - base)
            features[name] = value - self.baseline[name] if name in self.baseline else None

    def _frame_rules(self, ctx: Context, t: float, events: list[dict]) -> list:
        active = []
        for rule in self.ex.rules:
            if rule.when != "frame":
                continue
            if ctx.phase not in rule.phases or not rule.violated(ctx):
                self._held.pop(rule.id, None)
                continue
            if t - self._held.setdefault(rule.id, t) < rule.hold:
                continue
            active.append(rule)
            rep = self.counter.current
            # Getting into or out of position can look like the start of a rep. Faults are only reported once
            # the movement is deep enough to be a real one; anything still wrong at that point fires immediately
            if rep is None or rep.top - rep.bottom < self.ex.min_rom:
                continue
            rep.faults.add(rule.id)
            if t - self._last_fired.get(rule.id, -math.inf) >= rule.cooldown:
                self._last_fired[rule.id] = t
                events.append(_event(rule))
        return active

    def _finish_rep(self, rep: Rep, features: dict, velocity: float | None) -> list[dict]:
        events = []
        ctx = Context(features, Phase.TOP, velocity, rep, self.history)
        for rule in self.ex.rules:
            if rule.when == "rep" and rule.violated(ctx):
                rep.faults.add(rule.id)
                events.append(_event(rule))
        if not self._has_warning(rep):
            self.good_reps += 1
        self.last_rep = rep
        self.rep_log.append(rep)
        for name, peak in rep.peaks.items():
            self.history[name].append(peak)
        return events

    def _has_warning(self, rep: Rep) -> bool:
        return any(self._severity.get(f) == "warn" for f in rep.faults)

    def _announce(self, rep: Rep) -> dict:
        """Announced as soon as the rep is counted. The number is only spoken if no warning fired during it;
        rep-level rules (lockout, tempo) are judged a moment later, once the person has settled."""
        clean = not self._has_warning(rep)
        event = {"id": "count", "message": f"Rep {rep.index}", "severity": "good" if clean else "info"}
        if clean:
            event["say"] = str(rep.index)
        return event

    def summary(self) -> dict:
        """Every issue seen this session, warnings first, then by how many reps they affected."""
        rep = self.counter.flush()
        if rep is not None:
            self.shown.update(e["id"] for e in self._finish_rep(rep, {}, None))
        issues = [
            {
                "id": rule.id,
                "message": rule.message,
                "severity": rule.severity,
                "reps": sum(rule.id in r.faults for r in self.rep_log),
                "shown": self.shown[rule.id],
            }
            for rule in self.ex.rules
        ]
        issues = [i for i in issues if i["reps"] or i["shown"]]
        if self.shallow:
            issues.append({"id": "shallow", "message": self.ex.shallow_message.split(". ")[0],
                           "severity": "warn", "reps": 0, "shown": self.shallow, "not_counted": self.shallow})
        issues.sort(key=lambda i: (i["severity"] != "warn", -i.get("not_counted", 0), -i["reps"], -i["shown"]))
        return {
            "exercise": self.ex.label,
            "reps": self.counter.count,
            "good_reps": self.good_reps,
            "not_counted": self.shallow,
            "issues": issues,
            "rep_log": [r.summary() for r in self.rep_log],
        }


def _event(rule) -> dict:
    return {"id": rule.id, "message": rule.message, "severity": rule.severity}


def _round(v: float | None, digits: int = 1) -> float | None:
    return None if v is None else round(float(v), digits)
