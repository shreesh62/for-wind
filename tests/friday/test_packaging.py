"""Tests for packaging/first_run.py setup wizard."""

import builtins
import importlib.util
import tempfile
from pathlib import Path
from types import SimpleNamespace


# Load the first_run module
ROOT = Path(__file__).resolve().parent.parent.parent
spec = importlib.util.spec_from_file_location(
    "first_run", ROOT / "packaging" / "first_run.py"
)
first_run = importlib.util.module_from_spec(spec)
spec.loader.exec_module(first_run)


def _fake_imports(monkeypatch, missing=()):
    """Hermetic dependency surface for check_dependencies.

    The check itself is the contract under test, not
    whether this machine happens to have every required
    package installed (a VM without uvicorn correctly
    reports it missing; that proved nothing about the
    code).  Every required module imports with its probed
    attribute callable, except names in ``missing``.
    A new required dep whose probed attribute is not
    listed here fails the present-case, forcing an update.
    """
    attrs = {name: (lambda: None) for name in (
        "FastAPI", "run", "BaseModel", "Client",
        "load_dotenv")}
    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name in missing:
            raise ModuleNotFoundError(name)
        if name in ("fastapi", "uvicorn", "pydantic",
                    "httpx", "dotenv"):
            return SimpleNamespace(**attrs)
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)


class TestDependencyCheck:
    def test_check_dependencies_returns_tuple(self, monkeypatch):
        _fake_imports(monkeypatch)
        ok, missing = first_run.check_dependencies()
        # Exact contract, not just types: a broken check
        # reporting missing deps fails.
        assert ok is True
        assert missing == []

    def test_required_deps_present(self, monkeypatch):
        _fake_imports(monkeypatch)
        ok, missing = first_run.check_dependencies()
        assert ok is True
        assert len(missing) == 0
        # And the absent branch is exact too: one missing
        # required dep is reported by name, never ok.
        _fake_imports(monkeypatch, missing=("uvicorn",))
        ok, missing = first_run.check_dependencies()
        assert ok is False
        assert [name for name, _desc in missing] == ["uvicorn"]

    def test_check_optional_returns_dict(self):
        status = first_run.check_optional()
        assert set(status) == {"mss", "pytesseract",
                               "pyautogui", "uiautomation"}
        assert all(isinstance(v, bool) for v in status.values())
        assert "groq" not in status


class TestEnvHandling:
    def test_ensure_env_creates_file(self, monkeypatch):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            monkeypatch.setattr(first_run, "ROOT", tmp_root)

            env_path = first_run.ensure_env()
            assert env_path.exists()
            content = env_path.read_text(encoding="utf-8")
            assert "REMOTE_API_KEY" in content

    def test_ensure_env_preserves_existing(self, monkeypatch):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            monkeypatch.setattr(first_run, "ROOT", tmp_root)

            existing = tmp_root / ".env"
            existing.write_text("REMOTE_API_KEY=my-existing-key\n", encoding="utf-8")

            env_path = first_run.ensure_env()
            assert "my-existing-key" in env_path.read_text(encoding="utf-8")


class TestConnectivity:
    def test_test_connectivity_returns_dict(self):
        result = first_run.test_connectivity()
        assert set(result) == {"nvidia_configured",
                               "openrouter_configured",
                               "any_provider"}
        assert all(isinstance(v, bool) for v in result.values())
        assert result["any_provider"] is (
            result["nvidia_configured"]
            or result["openrouter_configured"])


class TestWizard:
    def test_wizard_runs_non_interactive(self):
        # conftest forces FRIDAY_DRY_RUN=1, under which the
        # wizard must refuse (it writes .env and probes ports)
        # and return False. isinstance(bool) would pass on
        # either outcome, including a wizard that ran anyway.
        result = first_run.run_wizard(interactive=False)
        assert result is False
