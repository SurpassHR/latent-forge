"""Shared JSON reading and atomic file-writing primitives.

All writers in this module create a uniquely named sibling temporary file with
``O_EXCL``, write and flush content, call ``os.fsync``, and publish with
``os.replace``.  A failed write only removes the temporary file created by that
call.  Private writes set the temporary file to ``0600`` before fsyncing and
publishing so credentials are never exposed through a permissions window.
"""

from __future__ import annotations

import json
import os
import uuid

from pathlib import Path
from typing import Any


_OPEN_FLAGS = os.O_WRONLY | os.O_CREAT | os.O_EXCL
if hasattr(os, "O_CLOEXEC"):
    _OPEN_FLAGS |= os.O_CLOEXEC
if hasattr(os, "O_BINARY"):
    _OPEN_FLAGS |= os.O_BINARY


def read_json(
    path: Path | str,
    default: Any = None,
    *,
    expected_type: type | tuple[type, ...] | None = None,
) -> Any:
    """Read UTF-8 JSON, returning ``default`` for I/O/parse/type failures.

    ``expected_type`` is optional so callers that intentionally accept any
    JSON value keep that behaviour, while callers expecting a dict or list can
    request an explicit safe fallback.
    """
    try:
        with open(path, "r", encoding="utf-8") as handle:
            value = json.load(handle)
    except (OSError, ValueError, UnicodeError):
        return default
    if expected_type is not None and not isinstance(value, expected_type):
        return default
    return value


def _open_unique_temp(path: Path, *, private: bool) -> tuple[int, Path]:
    mode = 0o600 if private else 0o666
    for _ in range(128):
        candidate = path.with_name(
            f".{path.name}.{os.getpid()}.{uuid.uuid4().hex}.part"
        )
        try:
            fd = os.open(candidate, _OPEN_FLAGS, mode)
        except FileExistsError:
            continue
        return fd, candidate
    raise FileExistsError(f"无法创建唯一临时文件: {path}")


def _unlink_quietly(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def _stage_content(
    path: Path | str,
    content: str | bytes,
    *,
    encoding: str = "utf-8",
    private: bool = False,
) -> tuple[Path, Path]:
    if isinstance(content, str):
        data = content.encode(encoding)
    elif isinstance(content, bytes):
        data = content
    else:
        raise TypeError("atomic write content must be str or bytes")
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, part = _open_unique_temp(target, private=private)
    handle = None
    try:
        handle = os.fdopen(fd, "wb")
        fd = -1
        with handle:
            handle.write(data)
            handle.flush()
            if private:
                # Creation already used 0600; chmod explicitly before fsync so
                # the published inode is private even under a permissive umask.
                os.chmod(part, 0o600)
            os.fsync(handle.fileno())
        return part, target
    except BaseException:
        if fd >= 0:
            os.close(fd)
        _unlink_quietly(part)
        raise


def stage_text(path: Path | str, text: str, *, encoding: str = "utf-8") -> Path:
    """Write and fsync a unique sibling temporary file, returning its path.

    Callers that need multi-file staging/rollback can publish the returned path
    themselves with ``os.replace``.  The caller owns the returned temporary
    file until it is published or removed.
    """
    part, _target = _stage_content(path, text, encoding=encoding)
    return part


def _atomic_write_text(
    path: Path | str,
    text: str,
    *,
    encoding: str = "utf-8",
    private: bool = False,
) -> None:
    part, target = _stage_content(path, text, encoding=encoding, private=private)
    try:
        os.replace(part, target)
    except BaseException:
        _unlink_quietly(part)
        raise


def atomic_write_text(path: Path | str, text: str, *, encoding: str = "utf-8") -> None:
    """Atomically write UTF-8 text to ``path``."""
    if not isinstance(text, str):
        raise TypeError("atomic_write_text expects str content")
    _atomic_write_text(path, text, encoding=encoding)


def atomic_write_bytes(
    path: Path | str, data: bytes, *, private: bool = False
) -> None:
    """Atomically write bytes to ``path``."""
    if not isinstance(data, bytes):
        raise TypeError("atomic_write_bytes expects bytes content")
    part, target = _stage_content(path, data, private=private)
    try:
        os.replace(part, target)
    except BaseException:
        _unlink_quietly(part)
        raise


def _json_text(
    value: Any,
    *,
    indent: int | None,
    ensure_ascii: bool,
    sort_keys: bool,
    trailing_newline: bool,
) -> str:
    text = json.dumps(
        value,
        ensure_ascii=ensure_ascii,
        indent=indent,
        sort_keys=sort_keys,
    )
    return text + "\n" if trailing_newline else text


def atomic_write_json(
    path: Path | str,
    value: Any,
    *,
    indent: int | None = 2,
    ensure_ascii: bool = False,
    sort_keys: bool = False,
    trailing_newline: bool = True,
    encoding: str = "utf-8",
) -> None:
    """Serialize JSON and write it atomically with a trailing newline by default."""
    text = _json_text(
        value,
        indent=indent,
        ensure_ascii=ensure_ascii,
        sort_keys=sort_keys,
        trailing_newline=trailing_newline,
    )
    _atomic_write_text(path, text, encoding=encoding)


def atomic_write_secure(
    path: Path | str,
    value: Any,
    *,
    encoding: str = "utf-8",
    indent: int | None = 2,
    ensure_ascii: bool = False,
    sort_keys: bool = False,
    trailing_newline: bool = True,
) -> None:
    """Atomically write private content with the temporary file at mode 0600.

    Bytes and string values are written as-is.  Other values are serialized as
    JSON, which also makes this a convenient private JSON writer.
    """
    if isinstance(value, bytes):
        atomic_write_bytes(path, value, private=True)
        return
    if isinstance(value, str):
        text = value
    else:
        text = _json_text(
            value,
            indent=indent,
            ensure_ascii=ensure_ascii,
            sort_keys=sort_keys,
            trailing_newline=trailing_newline,
        )
    _atomic_write_text(path, text, encoding=encoding, private=True)


def write_private_json(
    path: Path | str,
    value: Any,
    *,
    indent: int | None = 2,
    ensure_ascii: bool = False,
    sort_keys: bool = False,
    trailing_newline: bool = True,
) -> None:
    """Atomically write JSON whose temporary and final files are mode 0600."""
    text = _json_text(
        value,
        indent=indent,
        ensure_ascii=ensure_ascii,
        sort_keys=sort_keys,
        trailing_newline=trailing_newline,
    )
    _atomic_write_text(path, text, private=True)
