"""Wi-Fi survey using the Windows Native Wifi API (wlanapi.dll).

Triggers real scans (WlanScan) and reads the BSS list, which gives each
access point's RSSI in dBm, centre frequency and raw information elements.
The information elements let us spot ASTM F3411 Wi-Fi Beacon Remote ID
broadcasts and 40 MHz-wide 2.4 GHz networks.

Windows only returns scan results when Location services is on.
"""
from __future__ import annotations

import ctypes
import sys
import threading
import time
from ctypes import wintypes
from typing import Callable, Optional

ERROR_SUCCESS = 0
ERROR_ACCESS_DENIED = 5
DOT11_BSS_TYPE_ANY = 3
IE_HT_OPERATION = 61
IE_VENDOR_SPECIFIC = 221
# ASTM F3411 Wi-Fi Beacon Remote ID: vendor IE with OUI FA:0B:BC, type 0x0D
REMOTE_ID_VENDOR_PREFIX = bytes([0xFA, 0x0B, 0xBC, 0x0D])

LOCATION_MSG = (
    "Windows blocked Wi-Fi scanning. Turn on Location services "
    "(Settings > Privacy & security > Location) and switch on "
    "'Let desktop apps access your location', then try again."
)


class WifiError(RuntimeError):
    pass


class WifiAccessDenied(WifiError):
    pass


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class WLAN_INTERFACE_INFO(ctypes.Structure):
    _fields_ = [
        ("InterfaceGuid", GUID),
        ("strInterfaceDescription", ctypes.c_wchar * 256),
        ("isState", ctypes.c_int),
    ]


class WLAN_INTERFACE_INFO_LIST(ctypes.Structure):
    _fields_ = [
        ("dwNumberOfItems", wintypes.DWORD),
        ("dwIndex", wintypes.DWORD),
        ("InterfaceInfo", WLAN_INTERFACE_INFO * 1),
    ]


class DOT11_SSID(ctypes.Structure):
    _fields_ = [("uSSIDLength", wintypes.ULONG), ("ucSSID", ctypes.c_ubyte * 32)]


class WLAN_RATE_SET(ctypes.Structure):
    _fields_ = [("uRateSetLength", wintypes.ULONG), ("usRateSet", wintypes.USHORT * 126)]


class WLAN_BSS_ENTRY(ctypes.Structure):
    _fields_ = [
        ("dot11Ssid", DOT11_SSID),
        ("uPhyId", wintypes.ULONG),
        ("dot11Bssid", ctypes.c_ubyte * 6),
        ("dot11BssType", ctypes.c_int),
        ("dot11BssPhyType", ctypes.c_int),
        ("lRssi", wintypes.LONG),
        ("uLinkQuality", wintypes.ULONG),
        ("bInRegDomain", wintypes.BOOLEAN),
        ("usBeaconPeriod", wintypes.USHORT),
        ("ullTimestamp", ctypes.c_ulonglong),
        ("ullHostTimestamp", ctypes.c_ulonglong),
        ("usCapabilityInformation", wintypes.USHORT),
        ("ulChCenterFrequency", wintypes.ULONG),
        ("wlanRateSet", WLAN_RATE_SET),
        ("ulIeOffset", wintypes.ULONG),
        ("ulIeSize", wintypes.ULONG),
    ]


class WLAN_ASSOCIATION_ATTRIBUTES(ctypes.Structure):
    _fields_ = [
        ("dot11Ssid", DOT11_SSID),
        ("dot11BssType", ctypes.c_int),
        ("dot11Bssid", ctypes.c_ubyte * 6),
        ("dot11PhyType", ctypes.c_int),
        ("uDot11PhyIndex", wintypes.ULONG),
        ("wlanSignalQuality", wintypes.ULONG),
        ("ulRxRate", wintypes.ULONG),
        ("ulTxRate", wintypes.ULONG),
    ]


class WLAN_CONNECTION_ATTRIBUTES(ctypes.Structure):
    # Only the leading fields we read; the security attributes that follow are omitted.
    _fields_ = [
        ("isState", ctypes.c_int),
        ("wlanConnectionMode", ctypes.c_int),
        ("strProfileName", ctypes.c_wchar * 256),
        ("wlanAssociationAttributes", WLAN_ASSOCIATION_ATTRIBUTES),
    ]


WLAN_INTF_OPCODE_CURRENT_CONNECTION = 7
WLAN_INTERFACE_STATE_CONNECTED = 1


class WLAN_BSS_LIST(ctypes.Structure):
    _fields_ = [
        ("dwTotalSize", wintypes.DWORD),
        ("dwNumberOfItems", wintypes.DWORD),
        ("wlanBssEntries", WLAN_BSS_ENTRY * 1),
    ]


_api = None


def _load_api():
    global _api
    if _api is not None:
        return _api
    if sys.platform != "win32":
        raise WifiError("The Wi-Fi survey needs Windows.")
    api = ctypes.WinDLL("wlanapi.dll")
    DW, H, P = wintypes.DWORD, wintypes.HANDLE, ctypes.POINTER

    api.WlanOpenHandle.argtypes = [DW, ctypes.c_void_p, P(DW), P(H)]
    api.WlanOpenHandle.restype = DW
    api.WlanCloseHandle.argtypes = [H, ctypes.c_void_p]
    api.WlanCloseHandle.restype = DW
    api.WlanEnumInterfaces.argtypes = [H, ctypes.c_void_p, P(P(WLAN_INTERFACE_INFO_LIST))]
    api.WlanEnumInterfaces.restype = DW
    api.WlanScan.argtypes = [H, P(GUID), P(DOT11_SSID), ctypes.c_void_p, ctypes.c_void_p]
    api.WlanScan.restype = DW
    api.WlanGetNetworkBssList.argtypes = [
        H, P(GUID), P(DOT11_SSID), ctypes.c_int, wintypes.BOOL, ctypes.c_void_p, P(P(WLAN_BSS_LIST)),
    ]
    api.WlanGetNetworkBssList.restype = DW
    api.WlanQueryInterface.argtypes = [
        H, P(GUID), ctypes.c_int, ctypes.c_void_p, P(DW), P(ctypes.c_void_p), ctypes.c_void_p,
    ]
    api.WlanQueryInterface.restype = DW
    api.WlanFreeMemory.argtypes = [ctypes.c_void_p]
    api.WlanFreeMemory.restype = None
    _api = api
    return api


def freq_to_channel(mhz: int) -> tuple[int, str]:
    """Return (channel, band) for a centre frequency in MHz."""
    if mhz == 2484:
        return 14, "2.4"
    if 2400 <= mhz < 2500:
        return (mhz - 2407) // 5, "2.4"
    if 5000 <= mhz < 5925:
        return (mhz - 5000) // 5, "5"
    if 5925 <= mhz < 7125:
        return (mhz - 5950) // 5, "6"
    return 0, "other"


def iter_ies(raw: bytes):
    """Yield (element_id, body) for each 802.11 information element."""
    i = 0
    while i + 2 <= len(raw):
        eid, length = raw[i], raw[i + 1]
        body = raw[i + 2 : i + 2 + length]
        if len(body) < length:
            break
        yield eid, body
        i += 2 + length


def inspect_ies(raw: bytes, freq_mhz: int) -> dict:
    """Pull Remote ID and channel-width facts out of the information elements."""
    remote_id = False
    width, centre = 20, float(freq_mhz)
    for eid, body in iter_ies(raw):
        if eid == IE_VENDOR_SPECIFIC and body.startswith(REMOTE_ID_VENDOR_PREFIX):
            remote_id = True
        elif eid == IE_HT_OPERATION and len(body) >= 2 and freq_mhz < 3000:
            offset = body[1] & 0x03
            wide = bool(body[1] & 0x04)
            if wide and offset == 1:  # secondary channel above
                width, centre = 40, freq_mhz + 10.0
            elif wide and offset == 3:  # secondary channel below
                width, centre = 40, freq_mhz - 10.0
    return {"remote_id": remote_id, "width_mhz": width, "center_mhz": centre}


class WlanClient:
    def __init__(self) -> None:
        self.api = _load_api()
        version = wintypes.DWORD()
        handle = wintypes.HANDLE()
        rc = self.api.WlanOpenHandle(2, None, ctypes.byref(version), ctypes.byref(handle))
        if rc != ERROR_SUCCESS:
            raise WifiError(f"Could not open the Wi-Fi service (WlanOpenHandle error {rc}).")
        self.handle = handle

    def close(self) -> None:
        if self.handle:
            self.api.WlanCloseHandle(self.handle, None)
            self.handle = None

    def __enter__(self) -> "WlanClient":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def interfaces(self) -> list[tuple[GUID, str]]:
        ptr = ctypes.POINTER(WLAN_INTERFACE_INFO_LIST)()
        rc = self.api.WlanEnumInterfaces(self.handle, None, ctypes.byref(ptr))
        if rc != ERROR_SUCCESS:
            raise WifiError(f"Could not list Wi-Fi adapters (error {rc}).")
        try:
            n = ptr.contents.dwNumberOfItems
            items = (WLAN_INTERFACE_INFO * n).from_address(ctypes.addressof(ptr.contents.InterfaceInfo))
            return [
                (GUID.from_buffer_copy(info.InterfaceGuid), info.strInterfaceDescription)
                for info in items
            ]
        finally:
            self.api.WlanFreeMemory(ptr)

    def connection(self, guid: GUID) -> Optional[dict]:
        """The network this PC is connected to, or None when it isn't connected."""
        size = wintypes.DWORD()
        data = ctypes.c_void_p()
        rc = self.api.WlanQueryInterface(
            self.handle, ctypes.byref(guid), WLAN_INTF_OPCODE_CURRENT_CONNECTION, None,
            ctypes.byref(size), ctypes.byref(data), None,
        )
        if rc != ERROR_SUCCESS or not data.value:
            return None  # not connected (ERROR_INVALID_STATE) or not allowed
        try:
            attrs = ctypes.cast(data, ctypes.POINTER(WLAN_CONNECTION_ATTRIBUTES)).contents
            if attrs.isState != WLAN_INTERFACE_STATE_CONNECTED:
                return None
            assoc = attrs.wlanAssociationAttributes
            n = min(assoc.dot11Ssid.uSSIDLength, 32)
            return {
                "ssid": bytes(assoc.dot11Ssid.ucSSID[:n]).decode("utf-8", "replace"),
                "bssid": ":".join(f"{b:02X}" for b in assoc.dot11Bssid),
                "profile": attrs.strProfileName,
            }
        finally:
            self.api.WlanFreeMemory(data)

    def scan(self, guid: GUID) -> None:
        """Ask the adapter for a fresh scan. Results arrive a few seconds later."""
        rc = self.api.WlanScan(self.handle, ctypes.byref(guid), None, None, None)
        if rc == ERROR_ACCESS_DENIED:
            raise WifiAccessDenied(LOCATION_MSG)
        # Other errors (e.g. busy or throttled) are not fatal: we still read the cached list.

    def bss_list(self, guid: GUID) -> list[dict]:
        ptr = ctypes.POINTER(WLAN_BSS_LIST)()
        rc = self.api.WlanGetNetworkBssList(
            self.handle, ctypes.byref(guid), None, DOT11_BSS_TYPE_ANY, False, None, ctypes.byref(ptr)
        )
        if rc == ERROR_ACCESS_DENIED:
            raise WifiAccessDenied(LOCATION_MSG)
        if rc != ERROR_SUCCESS:
            raise WifiError(f"Could not read Wi-Fi scan results (error {rc}).")
        try:
            n = ptr.contents.dwNumberOfItems
            entries = (WLAN_BSS_ENTRY * n).from_address(ctypes.addressof(ptr.contents.wlanBssEntries))
            out = []
            for e in entries:
                raw = b""
                if e.ulIeSize:
                    raw = ctypes.string_at(ctypes.addressof(e) + e.ulIeOffset, e.ulIeSize)
                freq = e.ulChCenterFrequency // 1000
                channel, band = freq_to_channel(freq)
                ssid_len = min(e.dot11Ssid.uSSIDLength, 32)
                ssid = bytes(e.dot11Ssid.ucSSID[:ssid_len]).decode("utf-8", "replace")
                out.append({
                    "bssid": ":".join(f"{b:02X}" for b in e.dot11Bssid),
                    "ssid": ssid,
                    "freq_mhz": freq,
                    "channel": channel,
                    "band": band,
                    "rssi_dbm": int(e.lRssi),
                    "link_quality": int(e.uLinkQuality),
                    **inspect_ies(raw, freq),
                })
            return out
        finally:
            self.api.WlanFreeMemory(ptr)


class WifiCollector:
    """Scans repeatedly and aggregates every access point seen.

    ``snapshot()`` may be called from another thread at any time (the live view
    does this) and returns the same shape as the final result.
    """

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.seen: dict[str, dict] = {}
        self.scans = 0
        self.adapter = ""
        self.connection: Optional[dict] = None
        self.ever_connected: Optional[dict] = None
        self.start: Optional[float] = None

    def merge(self, sightings: list[dict]) -> None:
        with self.lock:
            for bss in sightings:
                rec = self.seen.get(bss["bssid"])
                if rec is None:
                    rec = self.seen[bss["bssid"]] = {k: v for k, v in bss.items() if k != "rssi_dbm"}
                    rec["rssi_samples"] = []
                rec["rssi_samples"].append(bss["rssi_dbm"])
                rec["remote_id"] = rec["remote_id"] or bss["remote_id"]
                if bss["ssid"]:
                    rec["ssid"] = bss["ssid"]
            self.scans += 1

    def run(
        self,
        duration_s: Optional[float],
        stop: Optional[threading.Event] = None,
        interval_s: float = 8.0,
        progress: Optional[Callable[[str], None]] = None,
    ) -> None:
        """Scan until ``duration_s`` passes (None = no limit) or ``stop`` is set."""
        say = progress or (lambda _msg: None)
        stop = stop or threading.Event()
        with WlanClient() as client:
            ifaces = client.interfaces()
            if not ifaces:
                raise WifiError("No Wi-Fi adapter found.")
            guid, self.adapter = ifaces[0]
            self.start = time.monotonic()
            deadline = None if duration_s is None else self.start + duration_s

            def remaining() -> float:
                return float("inf") if deadline is None else deadline - time.monotonic()

            while True:
                client.scan(guid)
                stop.wait(min(4.0, max(remaining(), 0.5)))  # let the adapter sweep all channels
                self.merge(client.bss_list(guid))
                self.connection = client.connection(guid)
                if self.connection:
                    self.ever_connected = self.connection
                say(f"Wi-Fi: scan {self.scans}, {len(self.seen)} access points so far")
                if stop.is_set() or remaining() <= 0:
                    break
                if stop.wait(min(max(interval_s - 4.0, 0.0), remaining())) or remaining() <= 0:
                    break

    def snapshot(self) -> dict:
        with self.lock:
            records = [dict(r, rssi_samples=list(r["rssi_samples"])) for r in self.seen.values()]
            scans = self.scans
        for rec in records:
            samples = rec["rssi_samples"]
            rec["rssi_max"] = max(samples)
            rec["rssi_avg"] = round(sum(samples) / len(samples), 1)
            rec["seen_in_scans"] = len(samples)
        elapsed = 0.0 if self.start is None else time.monotonic() - self.start
        return {
            "adapter": self.adapter,
            "connection": self.connection,
            "was_connected": self.ever_connected,
            "scans": scans,
            "elapsed_s": round(elapsed, 1),
            "bss": sorted(records, key=lambda r: -r["rssi_max"]),
        }


def survey_wifi(
    duration_s: float,
    interval_s: float = 8.0,
    progress: Optional[Callable[[str], None]] = None,
) -> dict:
    """Scan repeatedly for ``duration_s`` seconds and aggregate every access point seen."""
    collector = WifiCollector()
    collector.run(duration_s, interval_s=interval_s, progress=progress)
    return collector.snapshot()
