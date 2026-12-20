import json
import os
import secrets
from pathlib import Path

import win32cred
import win32crypt


def vault(name, value=None):
    key = "Skyfall/v2/" + name
    if name == "model/Gemini":
        import pywintypes
        from keyring.backends.Windows import WinVaultKeyring

        backend = WinVaultKeyring()
        backend.persist = win32cred.CRED_PERSIST_LOCAL_MACHINE
        if value is not None:
            backend.set_password(key, "Skyfall", value)
            return None
        password = backend.get_password(key, "Skyfall")
        if password is None:
            raise pywintypes.error(1168, "CredRead", "No saved key")
        return password
    if value is not None:
        win32cred.CredWrite(
            {
                "Type": 1,
                "TargetName": key,
                "UserName": "Skyfall",
                # pywin32 accepts Unicode on write and returns UTF-16LE bytes.
                "CredentialBlob": value,
                "Persist": 2,
            },
            0,
        )
        return None
    return win32cred.CredRead(key, 1)["CredentialBlob"].decode("utf-16le")


def delete(name):
    import pywintypes

    key = "Skyfall/v2/" + name
    try:
        win32cred.CredDelete(key, 1, 0)
    except pywintypes.error as error:
        if error.winerror != 1168:
            raise


def directory():
    return Path(os.environ["LOCALAPPDATA"]) / "Skyfall" / "workflows"


def save(steps):
    data = json.dumps({"version": 2, "steps": steps}, ensure_ascii=False).encode()
    root = directory()
    root.mkdir(parents=True, exist_ok=True)
    path = root / (secrets.token_hex(10) + ".flow")
    path.write_bytes(win32crypt.CryptProtectData(data, "Skyfall", None, None, None, 1))
    return path


def load(path):
    data = json.loads(win32crypt.CryptUnprotectData(Path(path).read_bytes(), None, None, None, 1)[1])
    if data["version"] != 2 or not 1 <= len(data["steps"]) <= 256:
        raise ValueError("Unsupported workflow")
    return data["steps"]
