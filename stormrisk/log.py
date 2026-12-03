"""Tiny logging helper: timestamps, step headers, no dependencies."""
from __future__ import annotations

import sys
import time

_T0 = time.time()


def info(msg: str) -> None:
    print(f"[{time.time() - _T0:7.1f}s] {msg}", flush=True)


def warn(msg: str) -> None:
    print(f"[{time.time() - _T0:7.1f}s] WARNING: {msg}", file=sys.stderr, flush=True)


def step(title: str) -> None:
    bar = "=" * max(10, len(title) + 4)
    print(f"\n{bar}\n  {title}\n{bar}", flush=True)


class Timer:
    """with Timer("terrain"): ...  -> prints how long the block took."""

    def __init__(self, label: str):
        self.label = label

    def __enter__(self):
        self.t = time.time()
        return self

    def __exit__(self, *exc):
        info(f"{self.label} done in {time.time() - self.t:.1f}s")
        return False
