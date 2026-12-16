"""A Windows job object around one terminal command, so that stopping it stops everything it started.

``taskkill /T`` follows parent process ids and loses a child whose parent has already exited. Every process
started from inside a job belongs to the job, so ``TerminateJobObject`` reaches all of them.
https://learn.microsoft.com/windows/win32/procthread/job-objects
"""

from __future__ import annotations

import ctypes
import subprocess
import sys
from ctypes import wintypes
from typing import Any


def _kernel32() -> Any:
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    k.CreateJobObjectW.restype = wintypes.HANDLE
    k.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    k.AssignProcessToJobObject.restype = wintypes.BOOL
    k.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
    k.TerminateJobObject.restype = wintypes.BOOL
    k.CloseHandle.argtypes = [wintypes.HANDLE]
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

    def kill(self) -> None:
        if self._handle:
            _kernel32().TerminateJobObject(self._handle, 1)

    def close(self) -> None:
        if self._handle:
            _kernel32().CloseHandle(self._handle)
            self._handle = None
