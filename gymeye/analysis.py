"""Per-frame analysis: smoothing → features → setup checks → rep counting → form rules."""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass

import numpy as np

from .exercises import Context, Exercise
from .exercises.model import Condition
from .filters import Derivative, LandmarkSmoother, OneEuroFilter
from .geometry import (FEATURE_JOINTS, body_yaw, body_yaw_3d, classify_view, extract_features, framing,
                       in_frame_visibility, pick_side, side_indices)
from .pose import Pose
from .reps import Phase, Rep, RepCounter

MIN_BODY_EXTENT = 0.35  # fraction of the frame the body should span
CALIBRATION_RATE = 0.05  # per-frame update rate for standing baselines
# Right after the person is found again the model works from a fresh detection, and joint angles
# can jump by tens of degrees for a few frames; those aren't used for counting
REACQUIRE_S = 0.2
DEPTH_HOLD_S = 0.1  # depth must be held over this long (and at least two frames) so a glitch can't make a rep "deep"
NOTE_SETTLE_S = 0.5  # a changed "can't see" note must hold this long before it replaces the shown one


@dataclass
class FilterParams:
    min_cutoff: float = 1.5  # Hz, smoothing when still
    beta: float = 5.0  # how fast the cutoff rises with landmark speed (normalised image units/s)
    velocity_cutoff: float = 3.0  # Hz, for the angular velocity used to find turning points


class Analyzer:
    def __init__(self, exercise: Exercise, params: FilterParams | None = None) -> None:
        self.ex = exercise
        self.params = params or FilterParams()
        self.smoother = LandmarkSmoother(self.params.min_cutoff, self.params.beta)
        self.derivative = Derivative(self.params.velocity_cutoff)
        self.yaw_filter = OneEuroFilter(min_cutoff=1.0)
        self.counter = RepCounter(exercise.up_threshold, exercise.start_min, exercise.min_rom,
                                  self._deep_enough if exercise.depth is not None else None)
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
        # Rep counting only needs the joints of its own angle and of the starting-position check;
        # other required parts are nice to have
        ready_feature = exercise.ready_condition.feature if exercise.ready_condition else None
        self.signal_joints = tuple(dict.fromkeys(FEATURE_JOINTS.get(exercise.signal, ()) + FEATURE_JOINTS.get(ready_feature, ())))
        self._stance_messages: list[str] = []
        self._lost_at: float | None = None
        self._depth_window: list[tuple[float, float]] = []
        self._found_at = -math.inf
        self._lost_this_rep = False
        self._note: str | None = None
        self._next_note: tuple[str | None, float] | None = None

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
            self._lost_at = self._lost_at if self._lost_at is not None else t
            if self.counter.current is not None:
                self._lost_this_rep = True
            out["setup"] = {"ok": False, "messages": ["No person detected"]}
            return out
        if self._lost_at is not None:
            self._lost_at, self._found_at = None, t

        pose = Pose(pose.image, pose.world, in_frame_visibility(pose.image, pose.visibility), pose.size)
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

        messages, limited = self._setup_messages(smooth, joints, view)
        limited = self._settle_note(limited, t)
        in_position = self.ex.ready(features)
        ready = not messages and in_position
        if not messages and not ready:
            messages.append(self.ex.ready_hint)
        ready_feature = self.ex.ready_condition.feature if self.ex.ready_condition else None
        if self.counter.current is not None and not in_position and features.get(ready_feature) is not None:
            # Leaving the starting position mid-rep (e.g. getting up off the floor) isn't a rep;
            # a position that briefly can't be measured is not the same as leaving it
            self.counter.abort()

        value = features.get(self.ex.signal)
        fast = raw.get(self.ex.signal)
        reacquiring = t - self._found_at < REACQUIRE_S
        if reacquiring:
            value = fast = None
            if self.counter.current is not None:
                self._lost_this_rep = True
        velocity = self.derivative(value, t)
        self._calibrate(features, velocity)
        events = []
        for kind, rep in self.counter.update(t, value, velocity, can_start=ready, fast=fast):
            if kind == "count":
                events.append(self._announce(rep))
            elif kind == "start":
                self._lost_this_rep = False
                self._depth_window = []
                # Cooldowns stop a cue repeating within a rep; a fault in a new rep should always be heard
                self._last_fired.clear()
            elif kind == "final":
                events += self._finish_rep(rep, features, velocity)
            elif kind == "shallow" and not self._lost_this_rep and self._deep_enough(rep) is not None:
                # If tracking dropped or the depth was never measured, "go lower" would be a guess; the rep
                # just isn't counted
                self.shallow += 1
                events.append({"id": "shallow", "message": self.ex.shallow_message, "severity": "warn"})
        if self.counter.current is not None and not reacquiring:
            rep = self.counter.current
            if rep.t_bottom == t:
                rep.at_bottom = dict(features)
            for name in self.ex.personal:
                if features.get(name) is not None:
                    rep.peaks[name] = max(rep.peaks.get(name, features[name]), features[name])
            depth = self.ex.depth
            if isinstance(depth, Condition) and features.get(depth.feature) is not None:
                # The last DEPTH_HOLD_S of frames, but always at least the previous one, so it works at low frame rates
                recent = [(wt, v) for wt, v in self._depth_window if t - wt <= DEPTH_HOLD_S]
                self._depth_window = (recent or self._depth_window[-1:]) + [(t, features[depth.feature])]
                if len(self._depth_window) >= 2:
                    # The least extreme value over the window is the depth that was actually held
                    values = [v for _, v in self._depth_window]
                    held = min(values) if depth.above else max(values)
                    deepest = rep.extremes.get(depth.feature)
                    if deepest is None or (held > deepest if depth.above else held < deepest):
                        rep.extremes[depth.feature] = held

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
            setup={"ok": not messages, "messages": messages, "limited": limited},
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

    def _setup_messages(self, pose: Pose, joints: dict[str, int], view: str) -> tuple[list[str], str | None]:
        """Problems that stop reps being counted, and a note when only some form checks can run.

        Only the joints of the rep-counting angle are essential. Setup is only judged between reps:
        crouching shrinks the body in the frame, and a joint briefly hidden mid-rep (knees behind a bag
        at the bottom of a squat) just skips those frames rather than stopping the rep.
        """
        messages = []
        missing, _ = framing(pose.image, pose.visibility, [joints[j] for j in self.signal_joints])
        if self.counter.phase is Phase.TOP:
            stance = []
            if missing:
                names = sorted({name for name, i in joints.items() if i in missing})
                stance.append(f"Get your {', '.join(names)} in frame")
            # Every in-frame landmark counts: a body partly behind an object is still that size
            _, extent = framing(pose.image, (pose.visibility > 0).astype(float), [])
            if extent < MIN_BODY_EXTENT:
                stance.append("Move closer to the camera")
            if self.ex.preferred_view == "side" and view != "side":
                stance.append("Turn side-on to the camera")
            elif self.ex.preferred_view == "front" and view != "front":
                stance.append("Face the camera")
            self._stance_messages = stance
        messages += self._stance_messages

        limited = None
        optional = [joints[j] for j in self.ex.required if j not in self.signal_joints]
        hidden, _ = framing(pose.image, pose.visibility, optional)
        if hidden and not missing:
            names = sorted({name for name, i in joints.items() if i in hidden})
            off = [r for r in self.ex.rules if r.when == "frame" and _needs(r.condition.feature, names) & set(names)]
            limited = f"Can't see your {', '.join(names)}"
            if off:
                limited += f": {len(off)} form check{'s' if len(off) > 1 else ''} off"
        return messages, limited

    def _settle_note(self, note: str | None, t: float) -> str | None:
        """Visibility hovering around the threshold would make the note flicker; only switch once it holds."""
        if note == self._note:
            self._next_note = None
        elif self._next_note is None or self._next_note[0] != note:
            self._next_note = (note, t)
        elif t - self._next_note[1] >= NOTE_SETTLE_S:
            self._note, self._next_note = note, None
        return self._note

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
            # Getting into or out of position can look like the start of a rep (e.g. piking up to stand after
            # push-ups). Faults are only reported once the rep is deep enough to count; anything still wrong
            # at that point fires immediately
            if rep is None or not (self._deep_enough(rep) if self.ex.depth is not None
                                   else rep.top - rep.bottom >= self.ex.min_rom):
                continue
            rep.faults.add(rule.id)
            if t - self._last_fired.get(rule.id, -math.inf) >= rule.cooldown:
                self._last_fired[rule.id] = t
                events.append(_event(rule))
        return active

    def _deep_enough(self, rep: Rep) -> bool | None:
        """Whether the rep has reached the exercise's depth so far; None if its depth feature was never seen."""
        depth = self.ex.depth
        if isinstance(depth, Condition):
            deepest = rep.extremes.get(depth.feature)
            return None if deepest is None else depth.met_by(deepest)
        return rep.bottom <= depth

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


def _needs(feature: str, hidden: list[str]) -> set[str]:
    """Joints a feature is measured from, given which are hidden; body line and hip sag can do without the ankle."""
    joints = set(FEATURE_JOINTS.get(feature, ()))
    if feature.startswith(("body_line", "hip_sag")) and "ankle" in hidden:
        joints = joints - {"ankle"} | {"knee"}
    return joints


def _event(rule) -> dict:
    return {"id": rule.id, "message": rule.message, "severity": rule.severity}


def _round(v: float | None, digits: int = 1) -> float | None:
    return None if v is None else round(float(v), digits)
