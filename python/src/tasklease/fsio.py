"""Atomic publication and filesystem persistence for the local stores.

These barriers target common local filesystems that implement their platform's
flush operations. They do not promise that hardware, network filesystems, or
Windows directory creation survives every possible power failure.
"""

from __future__ import annotations

import ctypes
import errno
import json
import math
import os
import stat
import sys
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Literal, cast


def _sync_directory(path: Path) -> None:
    if sys.platform == "win32":
        return
    if os.name == "posix":
        descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


def ensure_directory(path: Path) -> None:
    """Create private directories and flush every POSIX parent entry.

    Existing directories also need a barrier: another process may have just
    created them. Start at the filesystem root rather than assuming an existing
    ancestor is already durable. The tree must not be concurrently renamed or
    removed. Existing directory permissions are preserved.
    """
    path = Path(os.path.abspath(path))
    for directory in (*reversed(path.parents), path):
        if directory.parent == directory:
            continue
        try:
            directory.mkdir(mode=0o700)
        except FileExistsError:
            if not directory.is_dir():
                raise NotADirectoryError(
                    errno.ENOTDIR, "Expected a directory", str(directory)
                ) from None
        _sync_directory(directory.parent)


TEMP_PREFIX = ".tasklease."


@contextmanager
def _prepared_file(path: Path, data: bytes) -> Iterator[Path]:
    ensure_directory(path.parent)
    # Keep staging names short even when the destination nearly fills MAX_PATH.
    descriptor, filename = tempfile.mkstemp(
        prefix=TEMP_PREFIX, suffix=".tmp", dir=path.parent
    )
    temporary = Path(filename)
    try:
        with os.fdopen(descriptor, "wb") as output:
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
        yield temporary
    finally:
        temporary.unlink(missing_ok=True)


def _move_windows(source: Path, destination: Path, *, replace: bool) -> None:
    """Move on one volume, requesting write-through and optional replacement."""
    if sys.platform != "win32":
        raise OSError(errno.ENOSYS, "Windows publication is unavailable")
    library = ctypes.WinDLL("kernel32", use_last_error=True)
    function = library.MoveFileExW
    function.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_ulong]
    function.restype = ctypes.c_int
    move = cast(Callable[[str, str, int], int], function)
    # MOVEFILE_WRITE_THROUGH; never enable the copy/delete cross-volume fallback.
    flags = 0x8 | (0x1 if replace else 0)
    if not move(str(source), str(destination), flags):
        raise ctypes.WinError(ctypes.get_last_error())


@contextmanager
def _windows_handle(path: Path, access: int) -> Iterator[int]:
    """Open without excluding readers, flushers or an in-flight rename.

    A destination can become visible before MoveFileExW releases its DELETE
    access. CRT opens omit FILE_SHARE_DELETE and can fail during that interval.
    The native handle also lets a reader coexist with publication flushers.
    """
    if sys.platform != "win32":
        raise OSError(errno.ENOSYS, "Windows file handles are unavailable")
    library = ctypes.WinDLL("kernel32", use_last_error=True)
    create = library.CreateFileW
    create.argtypes = [
        ctypes.c_wchar_p,
        ctypes.c_ulong,
        ctypes.c_ulong,
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.c_ulong,
        ctypes.c_void_p,
    ]
    create.restype = ctypes.c_void_p
    open_file = cast(
        Callable[[str, int, int, None, int, int, None], int | None], create
    )
    close = library.CloseHandle
    close.argtypes = [ctypes.c_void_p]
    close.restype = ctypes.c_int
    close_handle = cast(Callable[[int], int], close)
    # FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, OPEN_EXISTING,
    # FILE_ATTRIBUTE_NORMAL. No creation, truncation or inheritable handle.
    handle = open_file(str(path), access, 0x7, None, 3, 0x80, None)
    if handle is None or handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        yield handle
    finally:
        if not close_handle(handle):
            close_error = ctypes.WinError(ctypes.get_last_error())
            active_error = sys.exception()
            if active_error is None:
                raise close_error
            active_error.add_note(
                f"Closing the Windows file handle also failed: {close_error}"
            )


def _flush_windows_file(path: Path) -> None:
    if sys.platform != "win32":
        raise OSError(errno.ENOSYS, "Windows file flushing is unavailable")
    library = ctypes.WinDLL("kernel32", use_last_error=True)
    function = library.FlushFileBuffers
    function.argtypes = [ctypes.c_void_p]
    function.restype = ctypes.c_int
    flush = cast(Callable[[int], int], function)
    # FlushFileBuffers requires GENERIC_WRITE; no data is modified.
    with _windows_handle(path, 0x40000000) as handle:
        if not flush(handle):
            raise ctypes.WinError(ctypes.get_last_error())


def _read_windows_file(path: Path) -> bytes:
    if sys.platform != "win32":
        raise OSError(errno.ENOSYS, "Windows file reading is unavailable")
    library = ctypes.WinDLL("kernel32", use_last_error=True)
    function = library.ReadFile
    function.argtypes = [
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.POINTER(ctypes.c_ulong),
        ctypes.c_void_p,
    ]
    function.restype = ctypes.c_int
    buffer = ctypes.create_string_buffer(64 * 1024)
    read_count = ctypes.c_ulong()
    data = bytearray()
    # GENERIC_READ, with the same sharing contract as publication flushes.
    with _windows_handle(path, 0x80000000) as handle:
        while True:
            if not function(
                handle, buffer, len(buffer), ctypes.byref(read_count), None
            ):
                raise ctypes.WinError(ctypes.get_last_error())
            if read_count.value == 0:
                return bytes(data)
            data.extend(buffer.raw[: read_count.value])


def _sync_publication(path: Path) -> None:
    # A second publisher can observe the name before the first publisher gets
    # here. It must finish the same barrier before returning "exists".
    if sys.platform == "win32":
        _flush_windows_file(path)
        return
    _sync_directory(path.parent)
    # Darwin's full flush follows the directory flush so its drive-cache barrier
    # covers the new namespace entry. Opening also refuses an existing directory.
    with path.open("rb") as source:
        os.fsync(source.fileno())
        if sys.platform == "darwin":
            import fcntl

            fcntl.fcntl(source.fileno(), fcntl.F_FULLFSYNC)


def publish_new(path: Path, data: bytes) -> Literal["created", "exists"]:
    """Publish complete bytes once, flushing before either successful result.

    Published files must be immutable, and callers must not concurrently remove
    or rename their directories. The "exists" barrier makes duplicate reply
    acknowledgement safe when another publisher has not yet finished flushing.
    Windows uses its documented file flush and write-through move operations;
    these do not establish a universal ancestor-namespace power-loss guarantee.
    """
    with _prepared_file(path, data) as temporary:
        result: Literal["created", "exists"] = "created"
        try:
            if os.name == "nt":
                _move_windows(temporary, path, replace=False)
            else:
                os.link(temporary, path)
        except FileExistsError:
            result = "exists"
        _sync_publication(path)
        return result


def atomic_replace(path: Path, data: bytes) -> None:
    """Atomically replace a file using the same persistence barriers."""
    with _prepared_file(path, data) as temporary:
        if os.name == "nt":
            _move_windows(temporary, path, replace=True)
        else:
            os.replace(temporary, path)
        _sync_publication(path)


def _finite_float(value: str) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("Stored JSON must contain finite numbers")
    return number


def read_json(path: Path) -> object | None:
    """Read UTF-8 JSON; missing files return None and JSON null is rejected."""
    try:
        contents = (
            _read_windows_file(path).decode("utf-8")
            if sys.platform == "win32"
            else path.read_text(encoding="utf-8")
        )
    except FileNotFoundError:
        return None
    value: object = json.loads(
        contents, parse_float=_finite_float, parse_constant=_finite_float
    )
    if value is None:
        raise ValueError(f"Stored JSON must not be null: {path}")
    return value


def cleanup_temporary_files(
    directory: Path, *, before: float, prefix: str = "."
) -> int:
    """Nonrecursively remove regular ``prefix`` + ``.tmp`` files older than ``before``.

    A process killed while writing may leave these behind. A live publication
    whose old temp is removed fails safely without acknowledging a server task.
    """
    if not prefix.startswith("."):
        raise ValueError("Temporary file prefix must start with '.'")
    removed = 0
    try:
        with os.scandir(directory) as entries:
            candidates = [
                entry
                for entry in entries
                if entry.name.startswith(prefix) and entry.name.endswith(".tmp")
            ]
    except FileNotFoundError:
        return removed
    for entry in candidates:
        try:
            metadata = entry.stat(follow_symlinks=False)
            if stat.S_ISREG(metadata.st_mode) and metadata.st_mtime < before:
                os.unlink(entry.path)
                removed += 1
        except FileNotFoundError:
            continue
    if removed:
        _sync_directory(directory)
    return removed
