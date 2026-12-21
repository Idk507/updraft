"""A Windows job object around one terminal command, so that stopping it stops everything it started.

``taskkill /T`` follows parent process ids and loses a child whose parent has already exited. Every process
started from inside a job belongs to the job, so ``TerminateJobObject`` reaches all of them.
https://learn.microsoft.com/windows/win32/procthread/job-objects
"""

from __future__ import annotations

import ctypes
import functools
import subprocess
import sys
from ctypes import wintypes
from typing import Any


class _IoCounters(ctypes.Structure):  # IO_COUNTERS in winnt.h
    _fields_ = [
        (name, ctypes.c_uint64)
        for name in ("read_ops", "write_ops", "other_ops", "read_bytes", "write_bytes", "other_bytes")
    ]


class _Accounting(ctypes.Structure):  # JOBOBJECT_BASIC_AND_IO_ACCOUNTING_INFORMATION
    _fields_ = [
        ("times", ctypes.c_int64 * 4),  # the "basic" half: CPU times and process counts, unused here
        ("processes", wintypes.DWORD * 4),
        ("io", _IoCounters),
    ]


_ACCOUNTING_CLASS = 8  # JobObjectBasicAndIoAccountingInformation


@functools.cache
def _kernel32() -> Any:
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    k.CreateJobObjectW.restype = wintypes.HANDLE
    k.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    k.AssignProcessToJobObject.restype = wintypes.BOOL
    k.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
    k.TerminateJobObject.restype = wintypes.BOOL
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    k.QueryInformationJobObject.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.c_void_p,
    ]
    k.QueryInformationJobObject.restype = wintypes.BOOL
    return k


class Job:
    def __init__(self, handle: int | None) -> None:
        self._handle = handle

    @classmethod
    def around(cls, process: subprocess.Popen[bytes]) -> Job:
        """A job holding ``process``. If Windows refuses, an empty job: the caller still kills by pid."""
        if sys.platform != "win32":
            return cls(None)
        k = _kernel32()
        handle = k.CreateJobObjectW(None, None)
        if not handle:
            return cls(None)
        process_handle = int(process._handle)  # type: ignore[attr-defined]
        if not k.AssignProcessToJobObject(handle, process_handle):
            k.CloseHandle(handle)
            return cls(None)
        return cls(int(handle))

    def written(self) -> int:
        """Bytes written so far by every process in the job, ended ones included: files, redirected output
        and copies, but also pipes. Memory-mapped writes are not counted. 0 if Windows will not say."""
        if not self._handle:
            return 0
        info = _Accounting()
        if not _kernel32().QueryInformationJobObject(
            self._handle, _ACCOUNTING_CLASS, ctypes.byref(info), ctypes.sizeof(info), None
        ):
            return 0
        return int(info.io.write_bytes)

    def kill(self) -> None:
        if self._handle:
            _kernel32().TerminateJobObject(self._handle, 1)

    def close(self) -> None:
        if self._handle:
            _kernel32().CloseHandle(self._handle)
            self._handle = None
