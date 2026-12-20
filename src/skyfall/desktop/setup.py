"""Optional inventory request for explicitly selected local model servers."""

import json
import os
from http.client import HTTPConnection, HTTPException

# Public provider defaults. Account eligibility is checked by the provider on first use.
PRESETS = {
    "Gemini": ("Google Gemini", "Gemini 3.1 Flash-Lite", "gemini-3.1-flash-lite", "Google AI Studio"),
    "OpenAI": ("OpenAI", "GPT-5.4 mini", "gpt-5.4-mini", "OpenAI Platform"),
    "Anthropic": ("Claude by Anthropic", "Claude Haiku 4.5", "claude-haiku-4-5-20251001", "Claude Console"),
    "OpenAI Responses": ("OpenAI Responses", "GPT-5.4 mini", "gpt-5.4-mini", "OpenAI Platform"),
    "NVIDIA": ("NVIDIA", "Nemotron 3.5 Super VL", "nvidia/nemotron-3.5-super-vl-120b-a12b", "build.nvidia.com"),
}

SHORT_NAMES = {
    "Gemini": "Gemini",
    "OpenAI": "OpenAI",
    "OpenAI Responses": "OpenAI",
    "Anthropic": "Claude",
    "NVIDIA": "NVIDIA",
    "Ollama": "Ollama",
    "LM Studio": "LM Studio",
    "Local compatible": "Local AI",
    "Hosted compatible": "Custom AI",
}

ENV_VARS = {
    "Gemini": "GEMINI_API_KEY",
    "NVIDIA": "NVIDIA_API_KEY",
    "OpenAI": "OPENAI_API_KEY",
    "OpenAI Responses": "OPENAI_API_KEY",
    "Anthropic": "ANTHROPIC_API_KEY",
}


def check_key(provider, value):
    """Validate basic key shape and prefix without network access or exposing value."""
    if not isinstance(value, str) or not value:
        return "invalid"
    if not value.isascii() or not value.isprintable() or any(ch.isspace() for ch in value):
        return "invalid"
    if key_mismatch(provider, value):
        return "mismatch"
    return "ok"


def credential_status(provider, target, env_var, vault_fn, session_key=False):
    """Return a non-secret credential status code without network access or key exposure."""
    if provider == "Gemini" and session_key:
        return "session"
    if target is None:
        return "missing"
    try:
        import pywintypes

        win_error = pywintypes.error
    except ImportError:
        win_error = None
    errors = (
        (win_error, OSError, UnicodeError, KeyError, RuntimeError)
        if win_error
        else (OSError, UnicodeError, KeyError, RuntimeError)
    )
    missing = False
    try:
        saved = vault_fn(target)
    except errors as error:
        if win_error and isinstance(error, win_error):
            if getattr(error, "winerror", None) == 1168:
                missing = True
            else:
                return "unavailable"
        elif isinstance(error, KeyError) or (
            isinstance(error, OSError) and "no saved key" in str(error).casefold()
        ):
            missing = True
        else:
            return "unavailable"
    else:
        if saved is None or saved == "":
            missing = True
        else:
            state = check_key(provider, saved)
            return "ready_saved" if state == "ok" else state
    if missing and env_var:
        env_value = os.environ.get(env_var)
        if env_value:
            state = check_key(provider, env_value)
            return "ready_env" if state == "ok" else state
    return "missing"


def key_mismatch(provider, value):
    """Return a plain warning if a key clearly belongs to a different built-in service."""
    if not value:
        return ""
    if provider == "Gemini" and value.startswith(("nvapi-", "sk-ant-", "sk-proj-", "sk-")):
        return "Saved key looks like another service's key. Replace or remove it to use Gemini."
    if provider == "NVIDIA" and value.startswith(("AIza", "AQ.", "sk-ant-", "sk-proj-")):
        return "Saved key looks like another service's key. Paste an NVIDIA key (nvapi-…)."
    if provider in ("OpenAI", "OpenAI Responses") and value.startswith(("nvapi-", "AIza", "AQ.", "sk-ant-")):
        return "Saved key looks like another service's key. Paste an OpenAI API key."
    if provider == "Anthropic" and value.startswith(("nvapi-", "AIza", "AQ.", "sk-proj-")):
        return "Saved key looks like another service's key. Paste a Claude API key (sk-ant-…)."
    return ""


def local_models(port):
    if type(port) is not int or not 1024 <= port <= 65535:
        return []
    client = HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        client.request("GET", "/v1/models")
        response = client.getresponse()
        if response.status != 200:
            return []
        raw = response.read(262145)
        if len(raw) > 262144:
            return []
        body = json.loads(raw)
        entries = body.get("data") if isinstance(body, dict) else None
        if not isinstance(entries, list):
            return []
        return sorted({
            item["id"] for item in entries if isinstance(item, dict)
            and isinstance(item.get("id"), str) and item["id"].isprintable()
            and item["id"].strip() and len(item["id"]) <= 256
        })[:200]
    except (OSError, HTTPException, ValueError, RecursionError):
        return []
    finally:
        client.close()

