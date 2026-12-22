"""Windows Credential Manager via the native API; no install or plaintext fallback."""
import ctypes
import sys
from ctypes import wintypes

_GENERIC = 1
_LOCAL_MACHINE = 2
_NOT_FOUND = 1168
_MAX_BLOB = 2560

class _Credential(ctypes.Structure):
    _fields_ = [
        ("Flags", wintypes.DWORD), ("Type", wintypes.DWORD),
        ("TargetName", wintypes.LPWSTR), ("Comment", wintypes.LPWSTR),
        ("LastWritten", wintypes.FILETIME), ("CredentialBlobSize", wintypes.DWORD),
        ("CredentialBlob", ctypes.POINTER(wintypes.BYTE)), ("Persist", wintypes.DWORD),
        ("AttributeCount", wintypes.DWORD), ("Attributes", ctypes.c_void_p),
        ("TargetAlias", wintypes.LPWSTR), ("UserName", wintypes.LPWSTR),
    ]


class WindowsCredentials:
    """Store each endpoint's credential in an independent current-user vault entry.

    Use the compatible compound target for existing python-keyring credentials.
    An earlier singleton entry is accepted only if its username exactly matches.
    """
    def __init__(self):
        if sys.platform != "win32":
            raise OSError("Windows Credential Manager requires Windows")
        api = ctypes.WinDLL("Advapi32.dll", use_last_error=True)
        self._read_api = api.CredReadW
        self._read_api.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                   ctypes.POINTER(ctypes.POINTER(_Credential))]
        self._read_api.restype = wintypes.BOOL
        self._write_api = api.CredWriteW
        self._write_api.argtypes = [ctypes.POINTER(_Credential), wintypes.DWORD]
        self._write_api.restype = wintypes.BOOL
        self._delete_api = api.CredDeleteW
        self._delete_api.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
        self._delete_api.restype = wintypes.BOOL
        self._free_api = api.CredFree
        self._free_api.argtypes = [ctypes.c_void_p]
        self._free_api.restype = None

    @staticmethod
    def _target(service, account):
        return f"{account}@{service}"

    def _read(self, target, account):
        pointer = ctypes.POINTER(_Credential)()
        if not self._read_api(target, _GENERIC, 0, ctypes.byref(pointer)):
            code = ctypes.get_last_error()
            if code == _NOT_FOUND:
                return None
            raise ctypes.WinError(code)
        try:
            entry = pointer.contents
            if entry.UserName != account or not entry.CredentialBlobSize:
                return None
            if entry.CredentialBlobSize > _MAX_BLOB:
                raise ValueError("Invalid credential size")
            raw = ctypes.string_at(entry.CredentialBlob, entry.CredentialBlobSize)
            # Win32/keyring writes UTF-16; handle old BOM-bearing blobs too.
            if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
                return raw.decode("utf-16")
            return raw.decode("utf-16-le")
        finally:
            self._free_api(pointer)

    def _delete(self, target):
        if not self._delete_api(target, _GENERIC, 0):
            code = ctypes.get_last_error()
            if code != _NOT_FOUND:
                raise ctypes.WinError(code)

    def get_password(self, service, account):
        # Old keyring writes the newest value under the singleton name.
        return self._read(service, account) or self._read(self._target(service, account), account)

    def set_password(self, service, account, password):
        raw = password.encode("utf-16-le")
        if not raw or len(raw) > _MAX_BLOB:
            raise ValueError("Invalid credential size")
        blob = (wintypes.BYTE * len(raw)).from_buffer_copy(raw)
        entry = _Credential()
        entry.Type = _GENERIC
        entry.TargetName = self._target(service, account)
        entry.UserName = account
        entry.Comment = "Apollo Gateway API key"
        entry.CredentialBlobSize = len(raw)
        entry.CredentialBlob = ctypes.cast(blob, ctypes.POINTER(wintypes.BYTE))
        entry.Persist = _LOCAL_MACHINE
        try:
            if not self._write_api(ctypes.byref(entry), 0):
                raise ctypes.WinError(ctypes.get_last_error())
        finally:
            ctypes.memset(blob, 0, len(raw))
        # Retire only a matching legacy singleton, never another provider's.
        if self._read(service, account) is not None:
            self._delete(service)

    def delete_password(self, service, account):
        for target in (service, self._target(service, account)):
            if self._read(target, account) is not None:
                self._delete(target)
