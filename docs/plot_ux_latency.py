"""Plots the ten live frame round trips from docs/ux-performance-report.md for the report.

  uv run docs/plot_ux_latency.py   # writes docs/ux-latency.pdf
"""

from pathlib import Path
from statistics import median

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

SAMPLES_MS = [10.55, 12.62, 13.74, 13.72, 15.47, 16.58, 15.57, 16.64, 15.59, 14.95]
OUT = Path(__file__).with_name("ux-latency.pdf")

plt.rcParams.update({"font.family": "serif", "font.size": 8, "axes.edgecolor": "#666666",
                     "xtick.color": "#666666", "ytick.color": "#666666", "axes.labelcolor": "#191919"})
fig, ax = plt.subplots(figsize=(3.4, 1.7))
x = range(1, len(SAMPLES_MS) + 1)
ax.plot(x, SAMPLES_MS, color="#257de0", lw=1.5, marker="o", ms=4, zorder=3)
m = median(SAMPLES_MS)
ax.axhline(m, color="#666666", lw=1, ls="--", zorder=2)
ax.text(len(SAMPLES_MS) + 0.35, m, f"median {m:.1f} ms", va="center", ha="left", color="#191919")
ax.set_xlim(0.5, len(SAMPLES_MS) + 0.5)
ax.set_ylim(0, 20)
ax.set_xticks(list(x))
ax.set_xlabel("Frame (after warm-up)")
ax.set_ylabel("Round trip (ms)")
ax.grid(axis="y", color="#e5e5e5", lw=0.6)
for side in ("top", "right"):
    ax.spines[side].set_visible(False)
fig.tight_layout()
fig.savefig(OUT, bbox_inches="tight")
print(f"saved {OUT}")
