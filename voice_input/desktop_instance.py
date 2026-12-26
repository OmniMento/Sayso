"""Guard the desktop lifetime independently of the executable and config paths."""

from contextlib import AbstractContextManager, contextmanager
import errno
import os
from pathlib import Path
import sys
from typing import Iterator

from .adapters import WorkError


WINDOWS_MUTEX_NAME = r"Local\Sayso.Desktop"
ERROR_ALREADY_EXISTS = 183


def desktop_instance() -> AbstractContextManager[bool]:
    if os.name == "nt":
        return _windows_mutex()
    return _posix_lock()


@contextmanager
def _windows_mutex() -> Iterator[bool]:
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    create_mutex = kernel32.CreateMutexW
    create_mutex.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR)
    create_mutex.restype = wintypes.HANDLE
    close_handle = kernel32.CloseHandle
    close_handle.argtypes = (wintypes.HANDLE,)
    close_handle.restype = wintypes.BOOL

    ctypes.set_last_error(0)
    handle = create_mutex(None, False, WINDOWS_MUTEX_NAME)
    error = ctypes.get_last_error()
    if not handle:
        raise WorkError(f"Cannot create the Sayso desktop mutex: {ctypes.WinError(error)}")

    # The handle keeps the name alive; no mutex ownership or wait is needed.
    try:
        yield error != ERROR_ALREADY_EXISTS
    finally:
        close_handle(handle)


@contextmanager
def _posix_lock() -> Iterator[bool]:
    import fcntl

    if sys.platform == "darwin":
        path = Path.home() / "Library" / "Application Support" / "Sayso" / "desktop.lock"
    else:
        path = Path.home() / ".local" / "state" / "sayso" / "desktop.lock"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        lock_file = path.open("a+b")
    except OSError as exc:
        raise WorkError(f"Cannot open the Sayso desktop lock at {path}: {exc.strerror}") from exc

    # Closing the handle releases the lock. Keep the file so every launch locks the same file.
    with lock_file:
        try:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            if exc.errno not in (errno.EACCES, errno.EAGAIN):
                raise WorkError(f"Cannot lock the Sayso desktop at {path}: {exc.strerror}") from exc
            yield False
        else:
            yield True
