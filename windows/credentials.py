"""User-scoped Windows DPAPI records. The config only stores an opaque ID."""
from __future__ import annotations

import ctypes
from ctypes import wintypes as wt
import os
from pathlib import Path
import re
import stat
import uuid

_MAX_SECRET = 16 * 1024
_MAX_RECORD = 64 * 1024
_UI_FORBIDDEN = 0x01
_PREFIX = b"ScreenQA/API/1\x00"


class CredentialError(Exception):
    """Public error with no secret, path, provider message or system details."""


class _Blob(ctypes.Structure):
    _fields_ = [("size", wt.DWORD), ("data", ctypes.c_void_p)]


def _crypt(data: bytes, binding: bytes, *, decrypt: bool) -> bytes:
    # No machine-scope flag, no interactive prompts. Load on demand so local
    # self-tests and a configuration with no key still work without DPAPI.
    provider = ctypes.WinDLL("crypt32", use_last_error=True)
    release = ctypes.WinDLL("kernel32", use_last_error=True).LocalFree
    release.argtypes = [ctypes.c_void_p]
    release.restype = ctypes.c_void_p
    function = provider.CryptUnprotectData if decrypt else provider.CryptProtectData
    pointer = ctypes.POINTER(_Blob)
    function.argtypes = [pointer, ctypes.c_void_p, pointer, ctypes.c_void_p,
                         ctypes.c_void_p, wt.DWORD, pointer]
    function.restype = wt.BOOL
    source = ctypes.create_string_buffer(data)
    context = ctypes.create_string_buffer(binding)
    value = _Blob(len(data), ctypes.addressof(source))
    entropy = _Blob(len(binding), ctypes.addressof(context))
    result = _Blob()
    try:
        if not function(ctypes.byref(value), None, ctypes.byref(entropy),
                        None, None, _UI_FORBIDDEN, ctypes.byref(result)):
            raise OSError("DPAPI failed")
        if not result.data or not 0 < result.size <= _MAX_RECORD:
            raise ValueError("invalid result")
        return ctypes.string_at(result.data, result.size)
    finally:
        ctypes.memset(source, 0, ctypes.sizeof(source))
        if result.data:
            ctypes.memset(result.data, 0, result.size)
            release(result.data)


def _path(root: Path, record: str) -> Path:
    if not isinstance(record, str) or not re.fullmatch(r"[0-9a-f]{32}", record):
        raise ValueError("invalid ID")
    folder = root / "credentials"
    if folder.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError("invalid directory")
    return folder / (record + ".dpapi")


def _binding(record: str, endpoint: str) -> bytes:
    # Public additional entropy ties this ciphertext to its purpose and endpoint.
    return _PREFIX + record.encode("ascii") + b"\x00" + endpoint.encode("utf-8")


def read(root: Path, record: str, endpoint: str) -> str:
    try:
        path = _path(root, record)
        info = path.lstat()
        if (info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
                or not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= _MAX_RECORD):
            raise ValueError("invalid record")
        with path.open("rb") as stream:
            sealed = stream.read(_MAX_RECORD + 1)
        if len(sealed) != info.st_size:
            raise ValueError("changed record")
        plain = _crypt(sealed, _binding(record, endpoint), decrypt=True)
        if not plain.startswith(_PREFIX) or not 0 < len(plain) - len(_PREFIX) <= _MAX_SECRET:
            raise ValueError("invalid envelope")
        return plain[len(_PREFIX):].decode("utf-8")
    except (OSError, ValueError, TypeError, AttributeError, ctypes.ArgumentError):
        raise CredentialError("无法读取密钥。请检查 Windows 账户、API 地址和密钥文件，或重新输入密钥。") from None


def create(root: Path, key: str, endpoint: str) -> str:
    """Write a new record in exclusive mode and verify it before publication."""
    record = uuid.uuid4().hex
    created = False
    try:
        raw = key.encode("utf-8")
        if not 0 < len(raw) <= _MAX_SECRET:
            raise ValueError("invalid length")
        sealed = _crypt(_PREFIX + raw, _binding(record, endpoint), decrypt=False)
        (root / "credentials").mkdir(exist_ok=True)
        path = _path(root, record)
        with path.open("xb") as stream:
            created = True
            stream.write(sealed)
            stream.flush()
            os.fsync(stream.fileno())
        if read(root, record, endpoint) != key:
            raise ValueError("verification failed")
        return record
    except (CredentialError, OSError, ValueError, TypeError, AttributeError, ctypes.ArgumentError):
        if created:
            discard(root, record)
        raise CredentialError("无法加密保存密钥。原配置已保留，请检查当前账户和目录写入权限。") from None


def discard(root: Path, record: str) -> bool:
    """Only for own unpublished records or previously verified, retired ones."""
    try:
        _path(root, record).unlink(missing_ok=True)
        return True
    except (OSError, ValueError):
        return False
