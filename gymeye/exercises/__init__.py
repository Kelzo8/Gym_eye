"""Exercise registry: every Exercise subclass in this package is picked up by name."""

import pkgutil
from importlib import import_module

from .base import Context, Exercise, Rule


def _subclasses(cls):
    for sub in cls.__subclasses__():
        yield sub
        yield from _subclasses(sub)


def _discover() -> dict[str, type[Exercise]]:
    for mod in pkgutil.iter_modules(__path__):
        import_module(f"{__name__}.{mod.name}")
    return {cls.name: cls for cls in _subclasses(Exercise) if hasattr(cls, "name")}


EXERCISES = _discover()


def get(name: str) -> type[Exercise]:
    try:
        return EXERCISES[name]
    except KeyError:
        raise KeyError(f"unknown exercise {name!r}; available: {', '.join(EXERCISES)}") from None


__all__ = ["EXERCISES", "Context", "Exercise", "Rule", "get"]
