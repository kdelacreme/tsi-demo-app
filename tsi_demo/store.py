"""Keeping the tokens where only this person on this computer can read them.

On Windows they are encrypted with DPAPI for the Windows user (what .NET calls ProtectedData), so another
user, or a copy of the file on another computer, can't read them. Elsewhere they are a file only you can read;
a real app there would use the Keychain (Mac) or the Secret Service (Linux).

Saving writes a new file and then swaps it in, so a crash never leaves half a file. That matters: a refresh
token works once, so the new one must be safely saved before the app uses it.
"""
import json
import os
import sys
import tempfile


def default_path():
    if sys.platform == "win32":
        return os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "TSI demo", "tokens.bin")
    return os.path.join(os.environ.get("XDG_CONFIG_HOME", os.path.expanduser("~/.config")), "tsi-demo", "tokens")


class TokenStore:
    def __init__(self, path=None):
        self.path = path or default_path()

    def load(self):
        """What was saved, or None."""
        try:
            with open(self.path, "rb") as f:
                raw = f.read()
        except FileNotFoundError:
            return None
        return json.loads(_unprotect(raw).decode())

    def save(self, saved):
        folder = os.path.dirname(self.path) or "."
        os.makedirs(folder, mode=0o700, exist_ok=True)
        fd, temp = tempfile.mkstemp(dir=folder, prefix=".tokens-")  # mode 0600
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(_protect(json.dumps(saved).encode()))
                f.flush()
                os.fsync(f.fileno())
            os.replace(temp, self.path)
        except BaseException:
            try:
                os.unlink(temp)
            except OSError:
                pass
            raise

    def forget(self):
        try:
            os.unlink(self.path)
        except FileNotFoundError:
            pass


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    class _Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    _crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _crypt32.CryptProtectData.argtypes = [ctypes.POINTER(_Blob), wintypes.LPCWSTR, ctypes.POINTER(_Blob),
                                          ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_Blob)]
    _crypt32.CryptUnprotectData.argtypes = [ctypes.POINTER(_Blob), ctypes.c_void_p, ctypes.POINTER(_Blob),
                                            ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_Blob)]
    _kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    _ENTROPY = b"tsi-demo-app tokens"   # an app's own extra secret: other apps of this user can't decrypt by chance
    _UI_FORBIDDEN = 0x01

    def _blob(data):
        buffer = ctypes.create_string_buffer(data, len(data))
        return _Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char))), buffer

    def _run(function, data, *description):
        source, keep1 = _blob(data)
        entropy, keep2 = _blob(_ENTROPY)
        out = _Blob()
        if not function(ctypes.byref(source), *description, ctypes.byref(entropy), None, None, _UI_FORBIDDEN,
                        ctypes.byref(out)):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            return ctypes.string_at(out.pbData, out.cbData)
        finally:
            _kernel32.LocalFree(ctypes.cast(out.pbData, ctypes.c_void_p))

    def _protect(data):
        return _run(_crypt32.CryptProtectData, data, "TSI tokens")

    def _unprotect(data):
        return _run(_crypt32.CryptUnprotectData, data, None)
else:
    def _protect(data):
        return data

    def _unprotect(data):
        return data
