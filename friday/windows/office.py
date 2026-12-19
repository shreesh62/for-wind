"""Office COM private-instance adapter, macros force-disabled.

File libraries first (python-docx/openpyxl), Office COM only when
installed and needed, app GUI as the human fallback. Never Quit()
the user's instance. Outlook COM is not a mail-connector
workaround: mail stays Gmail-in-Chrome.
"""

from __future__ import annotations

from typing import Any, Callable, Optional

from friday.windows.probes import is_windows
from friday.windows.sta import StaPool
from friday.windows.uia import SurfaceUnavailable

APPS = {"word": "Word.Application", "excel": "Excel.Application",
        "powerpoint": "PowerPoint.Application"}


class OfficeAdapter:
    def __init__(self, factory: Optional[Callable[[str], Any]] = None,
                 sta: Optional[StaPool] = None):
        self._factory = factory
        self._sta = sta or StaPool()

    def open_private_instance(self, app: str) -> Any:
        if app not in APPS:
            raise KeyError(f"unknown Office app: {app!r}")
        def _open():
            if self._factory is not None:
                instance = self._factory(APPS[app])
            elif is_windows():
                import win32com.client  # lazy pywin32
                instance = win32com.client.DispatchEx(APPS[app])
            else:
                raise SurfaceUnavailable(
                    "Office COM requires Windows + MS Office")
            # Macros force-disabled on JARVIS's private instance.
            try:
                instance.AutomationSecurity = 3  # msoAutomationSecurityForceDisable
            except Exception:
                pass
            return instance
        return self._sta.call("office", _open, timeout=30.0)
