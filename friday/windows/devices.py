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
        return _winrt_wifi_scan()

    def bluetooth_paired(self) -> Any:
        if self._winrt is not None:
            return self._winrt("bluetooth_paired")
        return _winrt_bluetooth_paired()

    def pair_device(self, name: str) -> str:
        raise SurfaceUnavailable(
            f"pairing {name} needs on-device confirmation: human lane")


def _winrt_wifi_scan() -> Any:
    """Real WinRT WiFi scan via winsdk; honest failure elsewhere."""
    import sys
    if sys.platform != "win32":
        raise SurfaceUnavailable(
            "WinRT WiFi requires Windows; Settings GUI fallback")
    try:
        import asyncio
        from winsdk.windows.devices.wifi import WiFiAdapter
    except ImportError as exc:
        raise SurfaceUnavailable(
            "winsdk not installed; Settings GUI fallback") from exc
    async def scan():
        adapters = await WiFiAdapter.find_all_adapters_async()
        out = []
        for adapter in adapters:
            await adapter.scan_async()
            for network in adapter.network_report.available_networks:
                out.append({"ssid": network.ssid,
                            "signal_bars": network.signal_bars})
        return out
    return asyncio.run(scan())


def _winrt_bluetooth_paired() -> Any:
    import sys
    if sys.platform != "win32":
        raise SurfaceUnavailable(
            "WinRT Bluetooth requires Windows; Settings fallback")
    try:
        import asyncio
        from winsdk.windows.devices.bluetooth import BluetoothDevice
        from winsdk.windows.devices.enumeration import DeviceInformation
    except ImportError as exc:
        raise SurfaceUnavailable(
            "winsdk not installed; Settings fallback") from exc
    async def paired():
        selector = BluetoothDevice.get_device_selector_from_pairing_state(True)
        devices = await DeviceInformation.find_all_async(selector)
        return [{"name": d.name, "id": d.id} for d in devices]
    return asyncio.run(paired())
