"""Run the real Google SDK against a deterministic in-process transport."""

import json
import socket

try:
    import httpx
except ModuleNotFoundError:
    httpx = None
import httpx2
import pytest
from pydantic import ValidationError

from skyfall.runtime import gemini


def test_gemini_wire_grammar_retains_local_bounds():
    from skyfall.runtime.planner import schema, validate
    from skyfall.runtime.providers import gemini_schema

    original = schema("draw_stroke")["function"]["parameters"]
    wire = gemini_schema(original)
    assert "maxItems" not in wire["properties"]["points"]
    assert "maximum" not in wire["properties"]["width"]
    assert original["properties"]["points"]["maxItems"] == 128
    for count, width in [(129, 3), (3, 25)]:
        with pytest.raises(ValueError):
            validate("draw_stroke", {"points": [{"x": 1, "y": 2}] * count, "width": width})


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def blocked(*args, **kwargs):
        pytest.fail("Gemini fixture attempted network access")

    monkeypatch.setattr(socket, "getaddrinfo", blocked)
    monkeypatch.setattr(socket.socket, "connect", blocked)


@pytest.mark.parametrize(
    "args",
    [
        {"action": "click", "x": -1, "y": 0.4},
        {"action": "click", "x": True, "y": 0.4},
        {"action": "click", "x": 0.5, "y": float("nan")},
        {"action": "type_text", "text": "a" * 241},
        {"action": "type_text", "text": "a\nb"},
        {"action": "scroll", "delta": 0},
        {"action": "scroll", "delta": 4},
        {"action": "shell"},
        {"action": "done", "x": 1},
        {"action": "wait", "extra": "hidden"},
    ],
)
def test_step_schema(args):
    with pytest.raises(ValidationError):
        gemini.Step(**args, target="practice", expected_change="Focus", reason="test")


def test_google_sdk_requests(monkeypatch):
    calls = []

    def transport(self, request):
        assert request.url.host == "generativelanguage.googleapis.com"
        assert request.headers["x-goog-api-key"] == "fixture-key"
        calls.append(request.url.path)
        if request.method == "GET":
            data = {
                "models": [
                    {"name": "models/gemini-test", "supportedGenerationMethods": ["generateContent"]},
                    {"name": "models/gemini-other", "supportedGenerationMethods": ["embedContent"]},
                ]
            }
        else:
            body = json.loads(request.content)
            inline = body["contents"][0]["parts"][1]["inlineData"]
            assert inline.get("mimeType", inline.get("mime_type")) == "image/png"
            assert "responseJsonSchema" in body["generationConfig"]
            value = (
                {"color": "orange"}
                if len(calls) == 2
                else {
                    "action": "click",
                    "x": 0.5,
                    "y": 0.5,
                    "target": "field",
                    "expected_change": "focus",
                    "reason": "start",
                }
            )
            data = {
                "candidates": [
                    {"content": {"parts": [{"text": json.dumps(value)}]}, "finishReason": "STOP"}
                ]
            }
        backend = httpx2 if isinstance(request, httpx2.Request) else httpx
        return backend.Response(200, json=data, request=request)

    if httpx is not None:
        monkeypatch.setattr(httpx.HTTPTransport, "handle_request", transport)
    monkeypatch.setattr(httpx2.HTTPTransport, "handle_request", transport)
    monkeypatch.setenv("GOOGLE_GEMINI_BASE_URL", "https://invalid.example.org")
    assert gemini.models("fixture-key") == ["gemini-test"]
    assert "verified" in gemini.probe("fixture-key", "gemini-test")
    assert gemini.suggest("fixture-key", "gemini-test", b"fixture", "task", False).action == "click"
    assert calls == ["/v1beta/models"] + ["/v1beta/models/gemini-test:generateContent"] * 2


@pytest.mark.parametrize("code", [400, 403, 429, 503])
def test_google_error_no_retries(monkeypatch, code):
    calls = []

    def transport(self, request):
        calls.append(request)
        backend = httpx2 if isinstance(request, httpx2.Request) else httpx
        return backend.Response(
            code,
            json={"error": {"code": code, "message": "API key not valid fixture-private"}},
            request=request,
        )

    if httpx is not None:
        monkeypatch.setattr(httpx.HTTPTransport, "handle_request", transport)
    monkeypatch.setattr(httpx2.HTTPTransport, "handle_request", transport)
    with pytest.raises(RuntimeError, match=f"HTTP {code}") as caught:
        gemini.models("fixture-key")
    assert len(calls) == 1 and "fixture-private" not in str(caught.value)
