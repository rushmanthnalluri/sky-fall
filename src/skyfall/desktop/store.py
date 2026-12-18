import json
import os
import secrets
from pathlib import Path

import win32cred
import win32crypt


def vault(name, value=None):
    key = "Skyfall/v2/" + name
    if value is not None:
        win32cred.CredWrite(
            {
                "Type": 1,
                "TargetName": key,
                "UserName": "Skyfall",
                "CredentialBlob": value.encode("utf-16le"),
                "Persist": 2,
            },
            0,
        )
        return
    return win32cred.CredRead(key, 1)["CredentialBlob"].decode("utf-16le")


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
