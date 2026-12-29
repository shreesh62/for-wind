"""Shared surface errors: one definition for every lane.

``SurfaceUnavailable`` used to be defined twice -- once in
``friday.human.surfaces`` and once in ``friday.windows.uia`` --
so a windows-lane failure (audio session, UIA, shell) was not
an instance of the human-lane class and slipped past the human
lane's cleanup/fallback ``except SurfaceUnavailable`` handlers
(and vice versa).  The canonical definition lives in this leaf
module (no friday imports, so neither lane drags the other in
at import time); both old homes re-export it, so existing
``from friday.human.surfaces import SurfaceUnavailable`` and
``from friday.windows.uia import SurfaceUnavailable`` keep
working and now name the same class.
"""
from __future__ import annotations


class SurfaceUnavailable(RuntimeError):
    """Adapter cannot run here (wrong OS / dependency not
    installed) or the surface refused/unavailable mid-step."""


__all__ = ["SurfaceUnavailable"]
