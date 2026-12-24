"""M2 tests — world package sensor boundary."""

import ast
import pathlib

from friday.events.event import FrozenDict
from friday.kernel.kernel import CognitiveKernel

ROOT = pathlib.Path(__file__).resolve().parents[2]


def test_import_boundary_world_never_touches_sensors():
    """M2 criterion: no raw sensor access outside friday/perception.

    friday/world may import friday.events and friday.perception's uniform
    types (Observation, fusion) but never concrete sensors or actions.
    """
    banned = (
        "friday.perception.screen",
        "friday.perception.ocr",
        "friday.perception.vision",
        "friday.actions",
        "mss",
        "pytesseract",
        "pyautogui",
    )
    for path in (ROOT / "friday" / "world").glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            modules = []
            if isinstance(node, ast.ImportFrom) and node.module:
                modules.append(node.module)
            elif isinstance(node, ast.Import):
                modules.extend(alias.name for alias in node.names)
            for module in modules:
                assert not any(
                    module == b or module.startswith(b + ".") for b in banned
                ), f"Illegal sensor import in {path.name}: {module}"
