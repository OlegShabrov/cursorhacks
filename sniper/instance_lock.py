"""Exclusive CLI lock: only one sniper command at a time."""

from __future__ import annotations

import ctypes
import sys
from contextlib import contextmanager
from typing import Iterator

from paths import INSTANCE_LOCK_NAME

WAIT_OBJECT_0 = 0x00000000
WAIT_TIMEOUT = 0x00000102
WAIT_ABANDONED = 0x00000080
ERROR_ALREADY_EXISTS = 183


class SniperBusyError(RuntimeError):
    pass


@contextmanager
def acquire_sniper_lock() -> Iterator[None]:
    if sys.platform != "win32":
        yield
        return

    kernel32 = ctypes.windll.kernel32
    handle = kernel32.CreateMutexW(None, False, INSTANCE_LOCK_NAME)
    if not handle:
        raise OSError("CreateMutexW failed for sniper CLI lock.")

    try:
        result = kernel32.WaitForSingleObject(handle, 0)
        if result in (WAIT_TIMEOUT, WAIT_ABANDONED):
            raise SniperBusyError("Another sniper command is already running.")
        try:
            yield
        finally:
            kernel32.ReleaseMutex(handle)
    finally:
        kernel32.CloseHandle(handle)
