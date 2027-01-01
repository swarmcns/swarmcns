"""Crash-safe atomic file writers for EOS Markdown, YAML, JSON, and HTML outputs.

Every write streams into a temporary file in the same directory as the target,
flushes and calls ``os.fsync()``, and then atomically replaces the destination
via ``os.replace()``. If a process is killed mid-write (``SIGKILL``, OOM, power
loss, or unhandled exception), the prior good file remains intact on disk and
any partial temp file is cleaned up on exception.
"""

from __future__ import annotations

import contextlib
import errno
import json
import os
import stat
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Iterator

try:
    import yaml
except ModuleNotFoundError:
    import sys as _sys
    try:
        import cns_yaml_fallback as yaml  # type: ignore[no-redef]
    except ImportError:  # pragma: no cover - package-relative fallback
        from . import cns_yaml_fallback as yaml  # type: ignore[no-redef]

    _sys.modules.setdefault("yaml", yaml)

try:
    import fcntl as _fcntl
except ImportError:  # pragma: no cover - Windows fallback
    _fcntl = None  # type: ignore[assignment]

_WINDOWS_REPLACE_ATTEMPTS = 5


def _capture_default_file_mode() -> int:
    """Capture the process default file creation mode once at module import time."""
    try:
        umask = os.umask(0o022)
        os.umask(umask)
    except OSError:
        umask = 0o022
    return 0o666 & ~umask


_DEFAULT_FILE_MODE = _capture_default_file_mode()


def _replace_with_retry(temp_path: Path, target_path: Path) -> None:
    """Atomically replace ``target_path`` with ``temp_path``."""
    for attempt in range(_WINDOWS_REPLACE_ATTEMPTS):
        try:
            os.replace(temp_path, target_path)
            return
        except PermissionError:
            if os.name != "nt" or attempt == _WINDOWS_REPLACE_ATTEMPTS - 1:
                raise
            time.sleep(0.01 * (attempt + 1))


def _fsync_parent_dir(directory: Path) -> None:
    """Best-effort fsync of the parent directory on POSIX filesystems."""
    if os.name == "nt":
        return
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    try:
        dir_fd = os.open(str(directory), flags)
    except OSError:
        return
    try:
        os.fsync(dir_fd)
    except OSError:
        pass
    finally:
        try:
            os.close(dir_fd)
        except OSError:
            pass


def _atomic_write(
    path: Path | str,
    mode: str,
    writer: Callable[[Any], None],
    *,
    encoding: str | None = None,
    file_mode: int | None = None,
) -> Path:
    target = Path(path)
    directory = target.parent if str(target.parent) else Path(".")
    directory.mkdir(parents=True, exist_ok=True)

    existing_mode: int | None = None
    if file_mode is None:
        try:
            existing_mode = stat.S_IMODE(target.stat().st_mode)
        except OSError:
            existing_mode = None

    fd, raw_temp = tempfile.mkstemp(prefix=".eos-atomic.", suffix=".tmp", dir=str(directory))
    temp_path = Path(raw_temp)
    try:
        open_kwargs: dict[str, Any] = {}
        if encoding is not None:
            open_kwargs["encoding"] = encoding
        with os.fdopen(fd, mode, **open_kwargs) as handle:
            writer(handle)
            handle.flush()
            try:
                os.fsync(handle.fileno())
            except OSError:
                pass
        if file_mode is not None:
            os.chmod(temp_path, file_mode)
        elif existing_mode is not None:
            try:
                os.chmod(temp_path, existing_mode)
            except OSError:
                pass
        else:
            # Apply the import-time default umask permissions rather than mkstemp's 0o600
            # so generated Markdown/HTML remains readable by collaborators/browsers.
            try:
                os.chmod(temp_path, _DEFAULT_FILE_MODE)
            except OSError:
                pass
        _replace_with_retry(temp_path, target)
        _fsync_parent_dir(directory)
        return target
    except BaseException:
        try:
            temp_path.unlink()
        except OSError:
            pass
        raise


def atomic_write_text(
    path: Path | str,
    text: str,
    *,
    encoding: str = "utf-8",
    mode: int | None = None,
) -> Path:
    """Atomically write UTF-8 text to ``path`` with optional explicit POSIX ``mode``."""
    return _atomic_write(path, "w", lambda fh: fh.write(text), encoding=encoding, file_mode=mode)


def atomic_write_bytes(path: Path | str, data: bytes, *, mode: int | None = None) -> Path:
    """Atomically write raw bytes to ``path`` with optional explicit POSIX ``mode``."""
    return _atomic_write(path, "wb", lambda fh: fh.write(data), file_mode=mode)


def atomic_write_json(
    path: Path | str,
    data: Any,
    *,
    indent: int | None = 2,
    ensure_ascii: bool = False,
    encoding: str = "utf-8",
    mode: int | None = None,
) -> Path:
    """Atomically write JSON (with trailing newline) to ``path`` with optional explicit ``mode``."""
    def _dump(fh: Any) -> None:
        json.dump(data, fh, indent=indent, ensure_ascii=ensure_ascii)
        fh.write("\n")

    return _atomic_write(path, "w", _dump, encoding=encoding, file_mode=mode)


def atomic_write_yaml(
    path: Path | str,
    data: Any,
    *,
    sort_keys: bool = False,
    encoding: str = "utf-8",
    mode: int | None = None,
) -> Path:
    """Atomically write YAML to ``path`` with optional explicit POSIX ``mode``."""
    return _atomic_write(
        path,
        "w",
        lambda fh: yaml.safe_dump(data, fh, sort_keys=sort_keys, allow_unicode=True),
        encoding=encoding,
        file_mode=mode,
    )


def is_pidlock_held(path: Path | str) -> bool:
    """Return True iff the POSIX ``flock`` on ``path`` is currently held by another process."""
    if _fcntl is None:
        return True
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(str(path), flags)
    except OSError:
        return False
    try:
        try:
            _fcntl.flock(fd, _fcntl.LOCK_EX | _fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        except OSError as exc:
            if exc.errno in (errno.EAGAIN, errno.EACCES, errno.EWOULDBLOCK):
                return True
            return False
        try:
            _fcntl.flock(fd, _fcntl.LOCK_UN)
        except OSError:
            pass
        return False
    finally:
        os.close(fd)


@contextlib.contextmanager
def acquire_pidlock(
    path: Path | str,
    *,
    content: bytes = b"",
    mode: int = 0o600,
) -> Iterator[int]:
    """Hold an exclusive non-blocking ``O_NOFOLLOW`` ``flock`` on ``path`` for the context lifetime.

    Raises ``BlockingIOError`` immediately if another process already holds the lock.
    """
    flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(str(path), flags, mode)
    locked = False
    try:
        if os.name != "nt":
            try:
                os.fchmod(fd, mode)
            except OSError:
                pass
        if _fcntl is not None:
            _fcntl.flock(fd, _fcntl.LOCK_EX | _fcntl.LOCK_NB)
            locked = True
        if content:
            os.ftruncate(fd, 0)
            os.lseek(fd, 0, os.SEEK_SET)
            view = memoryview(content)
            written = 0
            while written < len(view):
                n = os.write(fd, view[written:])
                if n <= 0:
                    break
                written += n
        yield fd
    finally:
        if locked and _fcntl is not None:
            try:
                _fcntl.flock(fd, _fcntl.LOCK_UN)
            except OSError:
                pass
        os.close(fd)


def read_text_safe(
    path: Path | str,
    *,
    encoding: str = "utf-8",
    errors: str = "strict",
) -> str:
    """Read text from ``path`` via the exempt ``_atomic`` helper layer."""
    return Path(path).read_text(encoding=encoding, errors=errors)


def read_bytes_safe(
    path: Path | str,
    *,
    max_bytes: int | None = None,
) -> bytes:
    """Read bytes from ``path`` (optionally bounded to ``max_bytes``)."""
    target = Path(path)
    if max_bytes is None:
        return target.read_bytes()
    with open(target, "rb") as fh:
        return fh.read(int(max_bytes))


@contextlib.contextmanager
def open_nofollow_read(path: Path | str) -> Iterator[int]:
    """Open ``path`` read-only with ``O_NOFOLLOW`` and yield the raw file descriptor."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(str(path), flags)
    try:
        yield fd
    finally:
        os.close(fd)


@contextlib.contextmanager
def open_0600_append(path: Path | str) -> Iterator[int]:
    """Open ``path`` for append with ``O_NOFOLLOW`` and enforce ``0o600`` mode."""
    target = Path(path)
    flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(str(target), flags, 0o600)
    try:
        if os.name != "nt":
            try:
                os.fchmod(fd, 0o600)
            except (AttributeError, OSError):
                pass
        yield fd
    finally:
        os.close(fd)
    if os.name != "nt":
        try:
            os.chmod(target, 0o600)
        except OSError:
            pass


__all__ = [
    "acquire_pidlock",
    "atomic_write_bytes",
    "atomic_write_json",
    "atomic_write_text",
    "atomic_write_yaml",
    "is_pidlock_held",
    "open_0600_append",
    "open_nofollow_read",
    "read_bytes_safe",
    "read_text_safe",
]
