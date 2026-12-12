"""Direct Windows memory APIs. The only core module that talks to the operating system."""
import ctypes as C
import logging
import os
import struct
import sys
import threading
import time
import winreg
from ctypes import wintypes as W

from .models import MB, MemorySample, ProcessSample

log = logging.getLogger(__name__)

if sys.platform != "win32" or struct.calcsize("P") != 8:
    raise ImportError("MemPulse needs 64-bit Windows and 64-bit Python")

_nt = C.WinDLL("ntdll")
_k32 = C.WinDLL("kernel32", use_last_error=True)
_psapi = C.WinDLL("psapi", use_last_error=True)
_pdh = C.WinDLL("pdh")

_SIZE = C.c_size_t


class _PerformanceInfo(C.Structure):
    _fields_ = [("cb", W.DWORD)] + [
        (n, _SIZE)
        for n in ("commit", "commit_limit", "commit_peak", "phys_total", "phys_avail", "cache",
                  "kernel", "kernel_paged", "kernel_nonpaged", "page")
    ] + [("handles", W.DWORD), ("processes", W.DWORD), ("threads", W.DWORD)]


class _ProcessMemory(C.Structure):  # PROCESS_MEMORY_COUNTERS_EX2
    _fields_ = [("cb", W.DWORD), ("faults", W.DWORD)] + [
        (n, _SIZE)
        for n in ("peak_ws", "ws", "a", "b", "c", "d", "pagefile", "peak_pagefile",
                  "private_bytes", "private_ws")
    ] + [("shared_commit", C.c_uint64)]


_EX_SIZE = _ProcessMemory.private_ws.offset  # size of the older EX structure


class _ProcessEntry(C.Structure):  # PROCESSENTRY32W
    _fields_ = [("size", W.DWORD), ("usage", W.DWORD), ("pid", W.DWORD), ("heap", _SIZE),
                ("module", W.DWORD), ("threads", W.DWORD), ("ppid", W.DWORD),
                ("priority", C.c_long), ("flags", W.DWORD), ("name", W.WCHAR * 260)]


class _PdhValue(C.Structure):
    _fields_ = [("status", W.DWORD), ("value", C.c_longlong)]


def _proto(fn, restype, *argtypes):
    fn.restype, fn.argtypes = restype, argtypes


_proto(_nt.NtQuerySystemInformation, C.c_ulong, C.c_int, C.c_void_p, W.ULONG, C.POINTER(W.ULONG))
_proto(_psapi.GetPerformanceInfo, W.BOOL, C.c_void_p, W.DWORD)
_proto(_psapi.GetProcessMemoryInfo, W.BOOL, W.HANDLE, C.c_void_p, W.DWORD)
_proto(_k32.OpenProcess, W.HANDLE, W.DWORD, W.BOOL, W.DWORD)
_proto(_k32.CloseHandle, W.BOOL, W.HANDLE)
_proto(_k32.GetProcessTimes, W.BOOL, W.HANDLE, *[C.POINTER(C.c_uint64)] * 4)
_proto(_k32.QueryFullProcessImageNameW, W.BOOL, W.HANDLE, W.DWORD, W.LPWSTR, C.POINTER(W.DWORD))
_proto(_k32.CreateToolhelp32Snapshot, W.HANDLE, W.DWORD, W.DWORD)
_proto(_k32.Process32FirstW, W.BOOL, W.HANDLE, C.c_void_p)
_proto(_k32.Process32NextW, W.BOOL, W.HANDLE, C.c_void_p)
_proto(_k32.GetPhysicallyInstalledSystemMemory, W.BOOL, C.POINTER(C.c_uint64))
_proto(_k32.GetTickCount64, C.c_uint64)
_proto(_k32.GetLogicalProcessorInformationEx, W.BOOL, C.c_int, C.c_void_p, C.POINTER(W.DWORD))
_proto(_pdh.PdhOpenQueryW, C.c_ulong, C.c_void_p, _SIZE, C.POINTER(W.HANDLE))
_proto(_pdh.PdhAddEnglishCounterW, C.c_ulong, W.HANDLE, W.LPCWSTR, _SIZE, C.POINTER(W.HANDLE))
_proto(_pdh.PdhCollectQueryData, C.c_ulong, W.HANDLE)
_proto(_pdh.PdhGetFormattedCounterValue, C.c_ulong, W.HANDLE, W.DWORD, C.c_void_p, C.c_void_p)
_proto(_pdh.PdhCloseQuery, C.c_ulong, W.HANDLE)

_PROCESS_QUERY_LIMITED = 0x1000
_STATUS_INFO_LENGTH_MISMATCH = 0xC0000004


class MemoryReader:
    """System-wide totals. Holds one PDH query for the free and modified page lists.

    Windows can take seconds to load its counters, so they open in the background. Until then,
    `free` and `modified` are None.
    """

    _COUNTERS = (r"\Memory\Free & Zero Page List Bytes", r"\Memory\Modified Page List Bytes")

    def __init__(self):
        self._query = None
        self._counters = []
        self.counters_tried = threading.Event()
        threading.Thread(target=self._open_counters, name="counters", daemon=True).start()

    def _open_counters(self):
        query = W.HANDLE()
        if _pdh.PdhOpenQueryW(None, 0, C.byref(query)):
            log.warning("Performance counters unavailable; free and cached memory are hidden")
            self.counters_tried.set()
            return
        for path in self._COUNTERS:
            handle = W.HANDLE()
            failed = _pdh.PdhAddEnglishCounterW(query, path, 0, C.byref(handle))
            self._counters.append(None if failed else handle)
        self._query = query  # last: read() uses the counters as soon as this is set
        self.counters_tried.set()

    def _page_lists(self):
        if not self._query or _pdh.PdhCollectQueryData(self._query):
            return None, None
        out = []
        for handle in self._counters:
            value = _PdhValue()
            failed = handle is None or _pdh.PdhGetFormattedCounterValue(
                handle, 0x400, None, C.byref(value))
            out.append(None if failed else value.value)
        return out

    def read(self) -> MemorySample:
        info = _PerformanceInfo()
        info.cb = C.sizeof(info)
        if not _psapi.GetPerformanceInfo(C.byref(info), info.cb):
            raise C.WinError(C.get_last_error())
        free, modified = self._page_lists()
        page = info.page
        return MemorySample(
            time.time(), info.phys_total * page, info.phys_avail * page, free, modified,
            info.commit * page, info.commit_limit * page, info.commit_peak * page,
            info.kernel_paged * page, info.kernel_nonpaged * page, info.processes)

    def close(self):
        if self._query:
            _pdh.PdhCloseQuery(self._query)
            self._query = None


# SYSTEM_PROCESS_INFORMATION, 64-bit, up to PrivatePageCount. Offsets: 0 next entry,
# 8 private working set, 32 create time, 56 name length, 64 name pointer, 80 PID,
# 144 working set, 200 private bytes.
_ENTRY = struct.Struct("<I4xq16xq16xH6xQ8xQ56xQ48xQ")
assert _ENTRY.size == 208


class ProcessReader:
    """Every process in one kernel call; falls back to documented APIs if its layout looks wrong."""

    def __init__(self):
        self._buffer = C.create_string_buffer(2 * MB)
        self._names = {}
        self.reduced = not self._bulk_is_valid()
        if self.reduced:
            log.warning("Bulk process query failed validation; using reduced coverage")

    def read(self) -> list[ProcessSample]:
        return self._read_documented() if self.reduced else self._read_bulk()

    def _bulk_is_valid(self) -> bool:
        try:
            me = next(p for p in self._read_bulk() if p.pid == os.getpid())
            real = _process_memory(me.pid)
            return (real is not None and abs(me.working_set - real.ws) < 32 * MB
                    and abs(me.private_bytes - real.private_bytes) < 32 * MB
                    and 0 < me.private_ws <= me.working_set
                    and me.name.lower() == os.path.basename(image_path(me.pid)).lower())
        except Exception:
            log.exception("Bulk process query check failed")
            return False

    def _query(self) -> int:
        needed = W.ULONG()
        for _ in range(6):
            status = _nt.NtQuerySystemInformation(5, self._buffer, len(self._buffer), C.byref(needed))
            if status == 0:
                return needed.value
            if status != _STATUS_INFO_LENGTH_MISMATCH:
                break
            self._buffer = C.create_string_buffer(max(needed.value, len(self._buffer)) + MB)
        raise OSError(f"NtQuerySystemInformation failed: 0x{status:08X}")

    def _read_bulk(self) -> list[ProcessSample]:
        length = self._query()
        buffer, unpack, known, names, out = self._buffer, _ENTRY.unpack_from, self._names, {}, []
        offset = 0
        while offset + _ENTRY.size <= length:
            step, private_ws, created, name_len, name_ptr, pid, ws, private = unpack(buffer, offset)
            if pid:  # PID 0 is the idle pseudo-process
                key = (pid, created)
                name = known.get(key)
                if name is None:
                    name = C.wstring_at(name_ptr, name_len // 2) if name_ptr else f"PID {pid}"
                names[key] = name
                out.append(ProcessSample(pid, created, name, private_ws, ws, private))
            if not step:
                break
            offset += step
        self._names = names
        return out

    def _read_documented(self) -> list[ProcessSample]:
        snapshot = _k32.CreateToolhelp32Snapshot(2, 0)
        if snapshot in (None, C.c_void_p(-1).value):
            raise C.WinError(C.get_last_error())
        out, entry = [], _ProcessEntry()
        entry.size = C.sizeof(entry)
        try:
            more = _k32.Process32FirstW(snapshot, C.byref(entry))
            while more:
                memory = _process_memory(entry.pid) if entry.pid else None
                if memory:
                    out.append(ProcessSample(entry.pid, memory.created, entry.name,
                                             memory.private_ws or memory.ws, memory.ws,
                                             memory.private_bytes))
                more = _k32.Process32NextW(snapshot, C.byref(entry))
        finally:
            _k32.CloseHandle(snapshot)
        return out


def _process_memory(pid: int):
    handle = _k32.OpenProcess(_PROCESS_QUERY_LIMITED, False, pid)
    if not handle:
        return None
    try:
        info = _ProcessMemory()
        for size in (C.sizeof(info), _EX_SIZE):  # EX2 needs a recent Windows 10 or 11
            info.cb = size
            if _psapi.GetProcessMemoryInfo(handle, C.byref(info), size):
                break
        else:
            return None
        times = [C.c_uint64() for _ in range(4)]
        _k32.GetProcessTimes(handle, *map(C.byref, times))
        info.created = times[0].value
        return info
    finally:
        _k32.CloseHandle(handle)


def image_path(pid: int) -> str:
    """Full executable path, or an empty string when Windows denies access."""
    handle = _k32.OpenProcess(_PROCESS_QUERY_LIMITED, False, pid)
    if not handle:
        return ""
    try:
        size = W.DWORD(32768)
        text = C.create_unicode_buffer(size.value)
        return text.value if _k32.QueryFullProcessImageNameW(handle, 0, text, C.byref(size)) else ""
    finally:
        _k32.CloseHandle(handle)


def uptime_seconds() -> float:
    return _k32.GetTickCount64() / 1000


def installed_memory() -> int | None:
    kilobytes = C.c_uint64()
    ok = _k32.GetPhysicallyInstalledSystemMemory(C.byref(kilobytes))
    return kilobytes.value * 1024 if ok else None


def _physical_cores() -> int | None:
    size = W.DWORD()
    _k32.GetLogicalProcessorInformationEx(0, None, C.byref(size))
    if not size.value:
        return None
    buffer = C.create_string_buffer(size.value)
    if not _k32.GetLogicalProcessorInformationEx(0, buffer, C.byref(size)):
        return None
    count = offset = 0
    while offset < size.value:
        offset += struct.unpack_from("<I", buffer, offset + 4)[0]
        count += 1
    return count


def _registry(path: str) -> dict:
    values = {}
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as key:
            for i in range(winreg.QueryInfoKey(key)[1]):
                name, value, _ = winreg.EnumValue(key, i)
                values[name] = value
    except OSError:
        log.warning("Could not read registry key %s", path)
    return values


def system_info() -> dict:
    version = _registry(r"SOFTWARE\Microsoft\Windows NT\CurrentVersion")
    cpu = _registry(r"HARDWARE\DESCRIPTION\System\CentralProcessor\0")
    build = sys.getwindowsversion().build
    product = version.get("ProductName", "Windows")
    if build >= 22000:  # Windows 11 still calls itself Windows 10 in the registry
        product = product.replace("Windows 10", "Windows 11")
    return {
        "hostname": os.environ.get("COMPUTERNAME", ""),
        "os": product,
        "version": f"{version.get('DisplayVersion', '')} (build {build}.{version.get('UBR', 0)})".strip(),
        "cpu": cpu.get("ProcessorNameString", "Unknown").strip(),
        "cores": _physical_cores(),
        "threads": os.cpu_count(),
        "installed": installed_memory(),
    }
