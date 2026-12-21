"""Provider integration tests. No live accounts, model downloads or desktop input."""

import io
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import Mock

import pytest
from PySide6.QtWidgets import QApplication

from skyfall.audio import control
from skyfall.desktop import window
from skyfall.runtime import hosted, planner
from skyfall.runtime.providers import PROVIDERS


@pytest.fixture
def bar(monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(control, "Speech", lambda *args: Mock(mode="wake"))
    monkeypatch.setattr(window.Bar, "_track_active", lambda self: None)
    monkeypatch.setattr(window, "windows", dict)
    widget = window.Bar()
    widget.show()
    widget.settings()
    try:
        yield widget
    finally:
        widget.close()
        app.processEvents()


OBS = {
    "region": [0, 0, 300, 250],
    "image": b"fixture",
    "nodes": [{"id": 1, "role": 50000, "name": "Draft", "rect": [0, 0, 100, 30], "focus": True}],
}
GOAL = {"request": "Show Draft"}


@pytest.mark.parametrize("args", [
    {}, {"text": "private summary"}, {"text": 3}, {"text": "x" * 1025},
    {"text": "ignored", "action": "click"}, {"summary": "unexpected"},
])
def test_nvidia_optional_finish_summary_is_bounded_and_discarded(monkeypatch, args):
    client = planner.Planner("NVIDIA", "fixture", controls_only=True)
    client.session_key = "fixture"
    fn = {"name": "finish", "arguments": json.dumps(args)}
    response = {"choices": [{"message": {"tool_calls": [{"function": fn}]}}]}
    opener = Mock()
    opener.open.return_value = io.BytesIO(json.dumps(response).encode())
    monkeypatch.setattr(planner.urllib.request, "build_opener", lambda *_: opener)
    if args in ({}, {"text": "private summary"}):
        assert client.choose(GOAL, OBS) == ("finish", {})
    else:
        with pytest.raises(RuntimeError, match="one valid tool"):
            client.choose(GOAL, OBS)
    body = json.loads(opener.open.call_args.args[0].data)
    finish = next(t["function"] for t in body["tools"] if t["function"]["name"] == "finish")
    assert finish["parameters"]["properties"] == {"text": {"type": "string", "maxLength": 1024}}
    assert "private summary" not in str(body)


@pytest.mark.parametrize("controls_only", [False, True])
def test_nvidia_probe_and_key_scope(monkeypatch, controls_only):
    from skyfall.runtime import nvidia

    monkeypatch.setenv("OPENAI_API_KEY", "wrong")
    monkeypatch.setenv("NVIDIA_API_KEY", "other")
    opener = Mock()
    monkeypatch.setattr(planner.urllib.request, "build_opener", lambda *handlers: opener)
    catalog = {"data": [{"id": name} for name in ("nvidia/embed-qa", nvidia.VISION, nvidia.SUGGESTED, nvidia.ULTRA)]}
    opener.open.return_value = io.BytesIO(json.dumps(catalog).encode())
    assert nvidia.models() == [nvidia.SUGGESTED, nvidia.VISION, nvidia.ULTRA]
    assert opener.open.call_args.args == ("https://integrate.api.nvidia.com/v1/models",)
    call = {"function": {"name":"focus", "arguments":json.dumps({"id":1})}}
    result = {"choices":[{"message":{"tool_calls":[call]}}]}
    opener.open.return_value = io.BytesIO(json.dumps(result).encode())
    assert "verified" in nvidia.probe("fixture", nvidia.SUGGESTED, controls_only)
    request = opener.open.call_args.args[0]
    assert request.full_url == "https://integrate.api.nvidia.com/v1/chat/completions"
    assert request.get_header("Authorization") == "Bearer fixture"
    assert (b"data:image/" in request.data) is not controls_only
    assert json.loads(request.data)["model"] == nvidia.SUGGESTED
    assert {tool["function"]["name"] for tool in json.loads(request.data)["tools"]} == {"focus", "stop"}
    assert b"fixture" not in request.data


@pytest.mark.parametrize(("code", "payload", "hint"), [
    (401, {"error": {"message": "bad key"}}, "NVIDIA API key"),
    (404, {"detail": "Not found for account"}, "unavailable for your account"),
    (429, {"error": {"message": "rate limit"}}, "quota"),
    (503, {"error": {"message": "content safety screening is temporarily unavailable"}}, "image screening"),
    (400, {"detail": "DEGRADED function cannot be invoked"}, "degraded"),
    (400, {"message": "multimodal processing is not enabled"}, "text-only"),
])
def test_nvidia_error_sanitized(monkeypatch, code, payload, hint):
    from skyfall.runtime import nvidia

    body = io.BytesIO(json.dumps(payload).encode())
    opener = Mock()
    opener.open.side_effect = planner.urllib.error.HTTPError("fixture", code, "secret-msg", {}, body)
    monkeypatch.setattr(planner.urllib.request, "build_opener", lambda *args: opener)
    with pytest.raises(RuntimeError, match=hint) as caught:
        nvidia.probe("fixture-key", nvidia.SUGGESTED, False)
    assert "secret-msg" not in str(caught.value) and "fixture-key" not in str(caught.value)


def test_key_mismatch_and_remove(bar, monkeypatch):
    stored = {"model/Gemini": "nvapi-fixture-wrong-prefix"}
    monkeypatch.setattr(window, "vault", lambda name, val=None: stored.__setitem__(name, val) if val is not None else stored[name])
    monkeypatch.setattr(window, "vault_delete", lambda name: stored.pop(name, None))
    bar.vendor.setCurrentIndex(bar.vendor.findData("Gemini"))
    monkeypatch.setattr(window.QInputDialog, "getText", lambda *a: ("nvapi-another-wrong-key", True))
    with pytest.raises(ValueError, match="another service"):
        bar.key()
    assert stored["model/Gemini"] == "nvapi-fixture-wrong-prefix"
    monkeypatch.setenv("GEMINI_API_KEY", "fixture-env-gemini")
    bar.cloud.setChecked(True)
    assert not bar.cloud.isChecked() and "another service" in bar.status.text()
    assert bar.remove_key_btn.isVisible()
    bar.remove_key_btn.click()
    assert "model/Gemini" not in stored and not bar.remove_key_btn.isVisible()


@pytest.mark.parametrize("wrapped", [False, True])
def test_nvidia_timeout_is_explained(monkeypatch, wrapped):
    import urllib.error

    from skyfall.runtime import nvidia

    error = TimeoutError()
    if wrapped:
        error = urllib.error.URLError(error)
    opener = Mock()
    opener.open.side_effect = error
    monkeypatch.setattr(planner.urllib.request, "build_opener", lambda *handlers: opener)
    with pytest.raises(RuntimeError, match="NVIDIA timed out"):
        nvidia.probe("fixture", nvidia.SUGGESTED, False)


@pytest.mark.parametrize("stored", [True, False])
def test_gemini_desktop_saved_key_overrides_environment(bar, monkeypatch, stored):
    monkeypatch.setenv("GEMINI_API_KEY", "fixture-environment")
    lookup = Mock(return_value="fixture-saved")
    if not stored:
        lookup.side_effect = planner.pywintypes.error(1168, "CredRead", "not found")
    monkeypatch.setattr(window, "vault", lookup)
    monkeypatch.setattr(planner, "vault", lookup)
    bar.vendor.setCurrentIndex(bar.vendor.findData("Gemini"))
    bar.cloud.setChecked(True)
    bar.complete_setup()
    assert ("Saved key" if stored else "Environment key") in bar.status.text()
    client = bar.configured_planner()
    reply = {"candidates": [{"content": {"parts": [{"functionCall": {"name": "focus", "args": {"id": 1}}}]}}]}
    opener = Mock()
    opener.open.return_value = io.BytesIO(json.dumps(reply).encode())
    monkeypatch.setattr(planner.urllib.request, "build_opener", lambda *args: opener)
    assert client.choose(GOAL, OBS) == ("focus", {"id": 1})
    request = opener.open.call_args.args[0]
    assert request.get_header("X-goog-api-key") == ("fixture-saved" if stored else "fixture-environment")
    if stored:
        lookup.side_effect = OSError("key removed")
        with pytest.raises(RuntimeError, match="Store a Gemini"):
            client.choose(GOAL, OBS)
        opener.open.assert_called_once()


@pytest.mark.parametrize(("code", "message", "hint"), [
    (400, "API key not valid", "rejected the API key"),
    (400, "tools[0].function_declarations", "tool definitions"),
    (400, "free tier", "billing"),
    (403, "forbidden", "permissions"),
    (404, "missing", "Choose a Gemini model"),
    (429, "limited", "quota"),
    (400, "unknown", "request settings"),
])
def test_gemini_error_sanitized(monkeypatch, code, message, hint):
    monkeypatch.setenv("GEMINI_API_KEY", "fixture-only")
    body = io.BytesIO(json.dumps({"error": {"message": message + " private-goal fixture-only"}}).encode())
    opener = Mock()
    opener.open.side_effect = planner.urllib.error.HTTPError("fixture", code, "private-goal", {}, body)
    monkeypatch.setattr(planner.urllib.request, "build_opener", lambda *args: opener)
    with pytest.raises(RuntimeError, match=hint) as caught:
        planner.Planner("Gemini", "fixture").choose(GOAL, OBS)
    assert "private-goal" not in str(caught.value) and "fixture-only" not in str(caught.value)
    assert body.closed
    opener.open.assert_called_once()


def test_provider_profiles_reset_consent_and_isolate_credentials(bar, monkeypatch):
    assert not bar.cloud.isChecked() and bar.configured_planner() is None
    bar.cloud.setChecked(True)
    assert bar.configured_planner().provider == "Gemini"
    stored = Mock()
    monkeypatch.setattr(window, "vault", stored)
    monkeypatch.setattr(window.QInputDialog, "getText", lambda *a: ("fixture-key", True))
    for name, credential in [("OpenAI Responses", "OpenAI"), ("Anthropic", "Anthropic")]:
        bar.vendor.setCurrentIndex(bar.vendor.findData(name))
        assert bar.model.text() in {'gpt-5.4-mini', 'claude-haiku-4-5-20251001'}
        assert not bar.cloud.isChecked()
        bar.key_btn.click()
        stored.assert_called_with("model/" + credential, "fixture-key")
        bar.model.setText("test-" + credential)
        bar.cloud.setChecked(True)
        assert bar.configured_planner().provider == name
        bar.model.setText("other-" + credential)
        assert bar.configured_planner() is None
    bar.vendor.setCurrentIndex(bar.vendor.findData("Ollama"))
    assert not bar.port.isVisible()
    bar.advanced.click()
    assert bar.port.isVisible() and bar.port.value() == 11434 and not bar.key_btn.isVisible()
    bar.key()
    assert stored.call_count == 2
    bar.model.setText("my-model:7b")
    bar.cloud.setChecked(True)
    bar.port.setValue(12500)
    assert "127.0.0.1:12500" in bar.cloud.text() and not bar.cloud.isChecked()
    bar.cloud.setChecked(True)
    bar.controls_only.click()
    assert not bar.cloud.isChecked() and "images" not in bar.cloud.text()
    bar.vendor.setCurrentIndex(bar.vendor.findData("LM Studio"))
    assert bar.port.value() == 1234 and not bar.model.text()
    bar.vendor.setCurrentIndex(bar.vendor.findData("Ollama"))
    assert bar.model.text() == "my-model:7b" and bar.controls_only.isChecked() and bar.port.value() == 12500
    bar.vendor.setCurrentIndex(bar.vendor.findData("OpenAI Responses"))
    assert bar.model.text() == "other-OpenAI" and bar.key_btn.isVisible() and not bar.port.isVisible()
    assert not bar.cloud.isChecked()
    bar.lock_provider(True)
    assert not any(w.isEnabled() for w in (bar.vendor, bar.model, bar.key_btn, bar.controls_only, bar.port))


@pytest.mark.parametrize("provider", ["OpenAI Responses", "Anthropic"])
@pytest.mark.parametrize("controls_only", [False, True])
def test_hosted_request_through_settings(bar, monkeypatch, provider, controls_only):
    bar.vendor.setCurrentIndex(bar.vendor.findData(provider))
    bar.model.setText("fixture-model")
    bar.controls_only.setChecked(controls_only)
    bar.cloud.setChecked(True)
    client = bar.configured_planner()
    for name in ("OPENAI", "ANTHROPIC", "GEMINI"):
        monkeypatch.delenv(name + "_API_KEY", raising=False)
    vault = Mock(return_value="fixture-key")
    monkeypatch.setattr(planner, "vault", vault)

    def respond(request, timeout):
        body = json.loads(request.data)
        headers = {k.lower(): v for k, v in request.header_items()}
        assert body["model"] == "fixture-model"
        assert (b"Zml4dHVyZQ==" in request.data) is not controls_only
        assert b"Draft" in request.data
        names = {tool["name"] for tool in body["tools"]}
        assert ("place_label" in names) is not controls_only
        if provider == "Anthropic":
            assert request.full_url == "https://api.anthropic.com/v1/messages"
            assert "authorization" not in headers and headers["x-api-key"] == "fixture-key"
            assert body["tool_choice"] == {"type": "any", "disable_parallel_tool_use": True}
            assert "input_schema" in body["tools"][0]
            if not controls_only:
                assert body["messages"][0]["content"][1]["source"]["media_type"] == "image/jpeg"
            result = {
                "stop_reason": "tool_use",
                "content": [{"type": "tool_use", "name": "focus", "input": {"id": 1}}],
                "usage": {"input_tokens": 4, "output_tokens": 2},
            }
        else:
            assert request.full_url == "https://api.openai.com/v1/responses"
            assert headers["authorization"] == "Bearer fixture-key" and "x-api-key" not in headers
            assert not body["store"] and not body["parallel_tool_calls"]
            if not controls_only:
                assert body["input"][0]["content"][1]["type"] == "input_image"
            result = {
                "status": "completed",
                "output": [
                    {"type": "reasoning"},
                    {"type": "function_call", "name": "focus", "arguments": '{"id":1}'},
                ],
                "usage": {"total_tokens": 6},
            }
        return io.BytesIO(json.dumps(result).encode())

    monkeypatch.setattr(planner.urllib.request, "build_opener", lambda *args: Mock(open=respond))
    assert client.choose(GOAL, OBS) == ("focus", {"id": 1})
    assert client.calls == 1 and client.tokens == 6
    vault.assert_called_once_with("model/" + PROVIDERS[provider].credential)


@pytest.fixture
def loopback():
    received = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            received.append((self.path, self.headers, body))
            if body["model"] == "redirect":
                self.send_response(307)
                self.send_header("Location", "/forbidden")
                self.end_headers()
                return
            fn = {"name": "focus", "arguments": '{"id":1}'}
            if body["model"] == "forbidden":
                fn = {"name": "hover", "arguments": '{"x":1,"y":2}'}
            n = {"two": 2, "text-only": 0}.get(body["model"], 1)
            result = {
                "choices": [{"message": {"content": "ignored", "tool_calls": [{"function": fn}] * n}}]
            }
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(result).encode())

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        worker.start()
        try:
            yield server.server_port, received
        finally:
            server.shutdown()
            worker.join(2)


@pytest.mark.parametrize("provider", ["Ollama", "LM Studio", "Local compatible"])
def test_real_loopback_transport_no_cloud_keys_or_proxy(bar, provider, loopback, monkeypatch):
    port, received = loopback
    monkeypatch.setenv("OPENAI_API_KEY", "must-not-leak")
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
    monkeypatch.setenv("NO_PROXY", "")
    vault = Mock(side_effect=AssertionError("unexpected credential lookup"))
    monkeypatch.setattr(planner, "vault", vault)
    bar.vendor.setCurrentIndex(bar.vendor.findData(provider))
    bar.port.setValue(port)
    bar.model.setText("local/test:7b")
    bar.cloud.setChecked(True)
    assert bar.configured_planner().choose(GOAL, OBS) == ("focus", {"id": 1})
    path, headers, body = received[0]
    assert path == "/v1/chat/completions"
    assert not headers.get("Authorization") and not headers.get("x-api-key")
    assert "must-not-leak" not in json.dumps(body)
    assert body["messages"][1]["content"][1]["type"] == "image_url"
    vault.assert_not_called()


@pytest.mark.parametrize("model", ["two", "text-only", "forbidden", "redirect"])
def test_local_fails_closed(loopback, model):
    port, received = loopback
    client = planner.Planner("Local compatible", model, port=port, controls_only=True)
    with pytest.raises(RuntimeError):
        client.choose(GOAL, OBS)
    assert len(received) == 1 and "image_url" not in json.dumps(received[0][2])
    with pytest.raises(RuntimeError, match="repair"):
        client.choose(GOAL, OBS, repair=True)
    assert len(received) == 1


@pytest.mark.parametrize(
    "provider,port",
    [("OpenAI", 9999), ("other", None), ("Ollama", 80), ("LM Studio", 65536), ("Ollama", "host")],
)
def test_destination_cannot_be_overridden(provider, port):
    with pytest.raises(ValueError):
        planner.Planner(provider, "fixture", port=port)


URL = "https://models.example.test/v1/chat/completions"


@pytest.mark.parametrize(
    "invalid",
    [
        "http://models.example.test/v1/chat/completions",
        "https://localhost/v1/chat/completions",
        "https://127.0.0.1/v1/chat/completions",
        "https://[::1]/v1/chat/completions",
        "https://name@models.example.test/v1/chat/completions",
        URL + "?key=test",
        URL + "#x",
        URL.replace("v1", ".."),
        URL.replace("v1", "%2e%2e"),
        URL.replace("v1", "v1\\bad"),
        URL.replace("v1", "a\nb"),
        URL.replace(".test/", ".test:80/"),
        URL.replace(".test/", ".test:99999/"),
        URL.replace("models", "mödels"),
        URL + "/wrong",
        URL.replace("v1", "<b>"),
    ],
)
def test_invalid_hosted_destinations(invalid):
    with pytest.raises(ValueError):
        planner.Planner(hosted.HOSTED, "model", endpoint=invalid)
    with pytest.raises(ValueError):
        planner.Planner("OpenAI", "model", endpoint=invalid)


@pytest.mark.parametrize("controls_only", [False, True])
def test_https_grant_and_key_are_bound_to_destination(bar, monkeypatch, controls_only):
    bar.vendor.setCurrentIndex(bar.vendor.findData(hosted.HOSTED))
    bar.model.setText("org/open-model")
    assert not bar.cloud.isEnabled()
    bar.endpoint.setText(URL)
    bar.controls_only.setChecked(controls_only)
    assert bar.destination.isVisible() and URL in bar.destination.text()
    assert "org/open-model" in bar.destination.text()
    assert ("masked window images" in bar.destination.text()) is not controls_only
    assert bar.configured_planner() is None
    saved = {}
    monkeypatch.setattr(window, "vault", saved.__setitem__)
    monkeypatch.setattr(window.QInputDialog, "getText", lambda *args: ("fake-dedicated", True))
    bar.key_btn.click()
    assert saved == {hosted.HostedEndpoint(URL).credential_name: "fake-dedicated"}
    monkeypatch.setattr(hosted, "vault", saved.get)
    monkeypatch.setenv("OPENAI_API_KEY", "other")
    monkeypatch.setattr(planner, "vault", Mock(side_effect=AssertionError("ambient vault")))
    connection = Mock()
    response = connection.getresponse.return_value
    response.status = 200
    response.read.return_value = json.dumps(
        {"choices": [{"message": {"tool_calls": [{"function": {"name": "finish", "arguments": "{}"}}]}}]}
    ).encode()
    connect = Mock(return_value=connection)
    monkeypatch.setattr(hosted, "public_connection", connect)
    bar.cloud.click()
    client = bar.configured_planner()
    assert client.choose(GOAL, OBS) == ("finish", {})
    connect.assert_called_once_with("models.example.test", 443)
    req = connection.request.call_args
    assert req.args == ("POST", "/v1/chat/completions")
    assert req.kwargs["headers"]["Authorization"] == "Bearer fake-dedicated"
    assert (b"image_url" in req.kwargs["body"]) is not controls_only
    connection.close.assert_called_once()
    for target in [
        URL.replace("models.", "different."),
        URL.replace("v1", "V1"),
        URL.replace(".test/", ".test:8443/"),
    ]:
        bar.endpoint.setText(target)
        assert not bar.cloud.isChecked() and bar.configured_planner() is None
        bar.cloud.click()
        with pytest.raises(RuntimeError, match="key"):
            bar.configured_planner().choose(GOAL, OBS)
    assert connect.call_count == 1
    bar.model.setText("other-model")
    assert not bar.cloud.isChecked()
    bar.cloud.click()
    bar.controls_only.click()
    assert not bar.cloud.isChecked()
    bar.endpoint.setText(URL + "?key=forbidden")
    assert not bar.cloud.isEnabled()
    bar.cloud.setChecked(True)
    assert bar.configured_planner() is None


@pytest.mark.parametrize("code", [301, 302, 303, 307, 308])
def test_https_redirect_never_replays_body_or_credentials(monkeypatch, code):
    connection = Mock()
    response = connection.getresponse.return_value
    response.status = code
    response.getheader.return_value = "https://elsewhere.example.test/chat/completions"
    connect = Mock(return_value=connection)
    monkeypatch.setattr(hosted, "public_connection", connect)
    monkeypatch.setattr(hosted, "vault", lambda _: "dummy")
    with pytest.raises(RuntimeError, match="redirected"):
        planner.Planner(hosted.HOSTED, "model", endpoint=URL).choose(GOAL, OBS)
    assert connect.call_count == 1 and connection.request.call_count == 1
    response.read.assert_not_called()
    connection.close.assert_called_once()


@pytest.mark.parametrize(
    "ip", ["10.0.0.1", "127.0.0.1", "169.254.169.254", "::1", "::ffff:127.0.0.1", "fc00::1", "224.0.0.1"]
)
def test_mixed_dns_answers_blocked_before_connect(monkeypatch, ip):
    family = hosted.socket.AF_INET6 if ":" in ip else hosted.socket.AF_INET
    answers = [(hosted.socket.AF_INET, 1, 6, "", ("8.8.8.8", 443)), (family, 1, 6, "", (ip, 443))]
    monkeypatch.setattr(hosted.socket, "getaddrinfo", Mock(return_value=answers))
    sock = Mock()
    monkeypatch.setattr(hosted.socket, "socket", sock)
    with pytest.raises(RuntimeError, match="public addresses"):
        hosted.public_connection("models.example.test", 443)
    sock.assert_not_called()


def test_pinned_dns_address_preserves_tls_hostname(monkeypatch):
    address = ("8.8.8.8", 8443)
    resolve = Mock(return_value=[(hosted.socket.AF_INET, 1, 6, "", address)])
    sock = Mock()
    context = Mock()
    monkeypatch.setattr(hosted.socket, "getaddrinfo", resolve)
    monkeypatch.setattr(hosted.socket, "socket", Mock(return_value=sock))
    monkeypatch.setattr(hosted.ssl, "create_default_context", Mock(return_value=context))
    conn = hosted.public_connection("models.example.test", 8443)
    assert resolve.call_count == 1
    sock.connect.assert_called_once_with(address)
    context.wrap_socket.assert_called_once_with(sock, server_hostname="models.example.test")
    assert conn.sock is context.wrap_socket.return_value
    conn.close()
