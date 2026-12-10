"""Causal temporal filters for landmark streams.

Every filter here is a first-order recursive (IIR) low-pass, y_t = a·x_t + (1 - a)·y_{t-1},
so it only uses past frames and can run live, at the cost of some lag (Foundations of CV, ch. 19).
"""

from __future__ import annotations

import math

import numpy as np

from .pose import Pose


def smoothing_factor(dt: float, cutoff):
    """Discretised RC low-pass coefficient for a given cutoff frequency (Hz); accepts arrays."""
    tau = 1.0 / (2 * math.pi * np.asarray(cutoff, dtype=float))
    return 1.0 / (1.0 + tau / dt)


class OneEuroFilter:
    """Low-pass whose cutoff rises with speed: heavy smoothing at rest, low lag when moving.

    Casiez et al., "1€ Filter", CHI 2012. For (N, D) arrays each row is a point and the
    cutoff adapts to that point's speed.
    """

    def __init__(self, min_cutoff: float = 1.0, beta: float = 0.0, d_cutoff: float = 1.0) -> None:
        self.min_cutoff = min_cutoff
        self.beta = beta
        self.d_cutoff = d_cutoff
        self.x: np.ndarray | None = None
        self.dx: np.ndarray | None = None
        self.t: float | None = None

    def __call__(self, x, t: float) -> np.ndarray:
        x = np.asarray(x, dtype=float)
        if self.x is None:
            self.x, self.dx, self.t = x.copy(), np.zeros_like(x), t
            return self.x.copy()
        dt = t - self.t
        if dt <= 0:
            return self.x.copy()
        self.t = t
        a_d = smoothing_factor(dt, self.d_cutoff)
        self.dx = a_d * (x - self.x) / dt + (1 - a_d) * self.dx
        speed = np.linalg.norm(self.dx, axis=-1, keepdims=True) if x.ndim > 1 else np.abs(self.dx)
        a = smoothing_factor(dt, self.min_cutoff + self.beta * speed)
        self.x = a * x + (1 - a) * self.x
        return self.x.copy()


class Derivative:
    """Low-pass filtered time derivative of a scalar signal (units per second)."""

    def __init__(self, cutoff: float = 3.0) -> None:
        self.cutoff = cutoff
        self.prev: tuple[float, float] | None = None
        self.value: float | None = None

    def __call__(self, x: float | None, t: float) -> float | None:
        if x is None:
            return self.value
        if self.prev is None:
            self.prev, self.value = (x, t), 0.0
            return self.value
        x0, t0 = self.prev
        dt = t - t0
        if dt <= 0:
            return self.value
        self.prev = (x, t)
        a = float(smoothing_factor(dt, self.cutoff))
        self.value = a * (x - x0) / dt + (1 - a) * self.value
        return self.value


class LandmarkSmoother:
    """One-Euro filters for image and world landmarks, gated on visibility."""

    def __init__(self, min_cutoff: float = 1.5, beta: float = 5.0, min_visibility: float = 0.5) -> None:
        self.image = OneEuroFilter(min_cutoff, beta)
        self.world = OneEuroFilter(min_cutoff, beta)
        # Visibility flickers around the threshold; a slow fixed filter stops features toggling on and off
        self.visibility = OneEuroFilter(min_cutoff=2.0)
        self.min_visibility = min_visibility

    def __call__(self, pose: Pose, t: float) -> Pose:
        visibility = self.visibility(pose.visibility, t)
        image, world = pose.image.copy(), pose.world.copy()
        if self.image.x is not None:
            # Occluded landmarks are guesses; hold the last trusted estimate instead
            hidden = visibility < self.min_visibility
            image[hidden] = self.image.x[hidden]
            world[hidden] = self.world.x[hidden]
        return Pose(self.image(image, t), self.world(world, t), visibility, pose.size)
