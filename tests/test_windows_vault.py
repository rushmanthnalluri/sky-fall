"""Windows Credential Manager round-trip with a disposable, unique target."""
import uuid

import pywintypes
import win32cred

from skyfall.desktop.store import vault


def test_windows_credential_round_trip():
    name = "model/fixture-" + uuid.uuid4().hex
    target = "Skyfall/v2/" + name
    try:
        for value in ("fixture-only", "replaced-α-🟠"):
            vault(name, value)
            assert vault(name) == value
            assert win32cred.CredRead(target, 1)["CredentialBlob"] == value.encode("utf-16le")
    finally:
        try:
            win32cred.CredDelete(target, 1, 0)
        except pywintypes.error as exc:
            if exc.winerror != 1168:
                raise
