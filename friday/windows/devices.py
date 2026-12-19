"""Devices: wifi/bluetooth/printers/PnP via WinRT + CIM reads.

Reads are free; connecting/pairing/printing to physical hardware
is consequential and governed. Pairing confirmation on-device is
a human lane by design.
"""

from __future__ import annotations

from typing import Any, Callable, List, Optional

from friday.windows.system import PowerShellWorker
from friday.windows.uia import SurfaceUnavailable


class DevicesAdapter:
    def __init__(self, powershell: Optional[PowerShellWorker] = None,
                 winrt: Optional[Callable[[str], Any]] = None):
        self._ps = powershell or PowerShellWorker()
        self._winrt = winrt

    def printers(self) -> Any:
        return self._ps.query("printers")

    def adapters(self) -> Any:
        return self._ps.query("adapters")

    def problem_devices(self) -> Any:
        return self._ps.query("pnp_problems")

    def wifi_scan(self) -> Any:
        if self._winrt is not None:
            return self._winrt("wifi_scan")
        raise SurfaceUnavailable(
            "WinRT WiFi (winsdk) binds on PC; Settings GUI fallback")

    def bluetooth_paired(self) -> Any:
        if self._winrt is not None:
            return self._winrt("bluetooth_paired")
        raise SurfaceUnavailable(
            "WinRT Bluetooth (winsdk) binds on PC; Settings fallback")

    def pair_device(self, name: str) -> str:
        raise SurfaceUnavailable(
            f"pairing {name} needs on-device confirmation: human lane")
