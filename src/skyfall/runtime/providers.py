"""Fixed destinations and wire formats. No CLI sessions or automatic fallback."""

import json
from dataclasses import dataclass

from .hosted import HOSTED


@dataclass(frozen=True)
class Provider:
    protocol: str
    endpoint: str
    credential: str | None = None
    port: int | None = None

    def url(self, model, port=None):
        if self.port is not None:
            port = self.port if port is None else port
            if type(port) is not int or not 1024 <= port <= 65535:
                raise ValueError("Invalid loopback port")
            return f"http://127.0.0.1:{port}/v1/chat/completions"
        if port is not None:
            raise ValueError("Cloud endpoints cannot be overridden")
        if not self.endpoint:
            raise ValueError("Enter a hosted HTTPS endpoint")
        return self.endpoint.format(model=model)


PROVIDERS = {
    "NVIDIA": Provider("chat", "https://integrate.api.nvidia.com/v1/chat/completions", "NVIDIA"),
    "Gemini": Provider(
        "gemini",
        "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
        "Gemini",
    ),
    "OpenAI": Provider("chat", "https://api.openai.com/v1/chat/completions", "OpenAI"),
    "OpenAI Responses": Provider("responses", "https://api.openai.com/v1/responses", "OpenAI"),
    "Anthropic": Provider("messages", "https://api.anthropic.com/v1/messages", "Anthropic"),
    HOSTED: Provider("chat", ""),
    "Ollama": Provider("chat", "", port=11434),
    "LM Studio": Provider("chat", "", port=1234),
    "Local compatible": Provider("chat", "", port=8080),
}


def gemini_schema(value):
    # Numeric bounds and 128-point arrays expand Gemini's generated grammar
    # beyond its serving limit. Local validate() remains authoritative.
    if isinstance(value, dict):
        return {k: gemini_schema(v) for k, v in value.items()
                if k not in ("minimum", "maximum", "minItems", "maxItems")}
    if isinstance(value, list):
        return [gemini_schema(item) for item in value]
    return value


def encode(provider, body, key):
    """Convert a common task to one native request. Only local routes omit authentication."""
    protocol = provider.protocol
    headers = {"Content-Type": "application/json"}
    if protocol in {"chat", "responses"} and provider.credential:
        headers["Authorization"] = "Bearer " + key
    if protocol == "chat":
        if provider.credential == "NVIDIA":
            body["stream"] = False
            body["temperature"] = 0
            body["max_tokens"] = 4096
            body["parallel_tool_calls"] = False
            # Nemotron sometimes supplies a completion summary even when
            # instructed to use {}. This field is never a desktop command.
            for tool in body["tools"]:
                fn = tool["function"]
                if fn["name"] == "finish":
                    fn["parameters"]["properties"]["text"] = {"type": "string", "maxLength": 1024}
            # Text-only backends may reject even a one-part multimodal array.
            user = body["messages"][1]
            if len(user["content"]) == 1:
                user["content"] = user["content"][0]["text"]
        elif provider.credential == "OpenAI":
            body["parallel_tool_calls"] = False
        if provider.port:
            # Some OpenAI-compatible local servers reject tool_choice=required.
            # Decode still rejects free text and multiple calls.
            body.pop("tool_choice")
            body["stream"] = False
        return headers, body

    system = body["messages"][0]["content"]
    content = body["messages"][1]["content"]
    text = content[0]["text"]
    image = content[1]["image_url"]["url"] if len(content) > 1 else None
    functions = [item["function"] for item in body["tools"]]
    if protocol == "responses":
        parts = [{"type": "input_text", "text": text}]
        if image:
            parts.append({"type": "input_image", "image_url": image})
        return headers, {
            "model": body["model"],
            "store": False,
            "instructions": system,
            "input": [{"role": "user", "content": parts}],
            "tools": [{"type": "function", **fn, "strict": False} for fn in functions],
            "tool_choice": "required",
            "parallel_tool_calls": False,
        }
    if protocol == "messages":
        headers.update({"x-api-key": key, "anthropic-version": "2023-06-01"})
        parts = [{"type": "text", "text": text}]
        if image:
            parts.append(
                {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": "image/jpeg",
                        "data": image.split(",", 1)[1],
                    },
                }
            )
        return headers, {
            "model": body["model"],
            "max_tokens": 4096,
            "system": system,
            "messages": [{"role": "user", "content": parts}],
            "tools": [{"name": fn["name"], "input_schema": fn["parameters"]} for fn in functions],
            "tool_choice": {"type": "any", "disable_parallel_tool_use": True},
        }
    if protocol == "gemini":
        headers["x-goog-api-key"] = key
        parts = [{"text": text}]
        if image:
            parts.append({"inlineData": {"mimeType": "image/jpeg", "data": image.split(",", 1)[1]}})
        # These are JSON Schema objects, not Gemini's protobuf Schema type.
        # Keep nested schemas intact and omit parameters for zero-argument calls.
        declarations = []
        for fn in functions:
            declaration = {"name": fn["name"]}
            if fn["parameters"]["properties"]:
                declaration["parametersJsonSchema"] = gemini_schema(fn["parameters"])
            declarations.append(declaration)
        return headers, {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": parts}],
            "tools": [{"functionDeclarations": declarations}],
            "toolConfig": {"functionCallingConfig": {"mode": "ANY"}},
        }
    raise ValueError("Unsupported provider protocol")


def single(items):
    if not isinstance(items, list) or len(items) != 1:
        raise ValueError("Expected exactly one result")
    return items[0]


def decode(protocol, payload):
    """Return a single proposed function and usage. The planner checks schema and allowed tools."""
    usage = payload.get("usage") or {}
    tokens = usage.get("total_tokens", 0)
    if "error" in payload:
        raise ValueError("Provider error")
    if protocol == "gemini":
        candidate = single(payload["candidates"])
        if candidate.get("finishReason", "STOP") != "STOP":
            raise ValueError("Incomplete result")
        call = single(
            [part["functionCall"] for part in candidate["content"]["parts"] if "functionCall" in part]
        )
        return (
            call["name"],
            call.get("args", {}),
            payload.get("usageMetadata", {}).get("totalTokenCount", 0),
        )
    if protocol == "messages":
        if payload.get("stop_reason") != "tool_use":
            raise ValueError("No complete tool call")
        call = single([part for part in payload["content"] if part["type"] == "tool_use"])
        return call["name"], call["input"], usage.get("input_tokens", 0) + usage.get("output_tokens", 0)
    if protocol == "responses":
        if payload.get("status") != "completed":
            raise ValueError("Incomplete response")
        call = single([part for part in payload["output"] if part["type"] != "reasoning"])
        if call["type"] != "function_call" or call.get("status", "completed") != "completed":
            raise ValueError("Expected a function")
    elif protocol == "chat":
        choice = single(payload["choices"])
        if choice.get("finish_reason") not in (None, "tool_calls", "stop"):
            raise ValueError("Incomplete response")
        message = choice["message"]
        if message.get("refusal"):
            raise ValueError("Provider declined")
        tool = single(message["tool_calls"])
        if tool.get("type", "function") != "function":
            raise ValueError("Expected a function")
        call = tool["function"]
    else:
        raise ValueError("Unsupported provider protocol")
    args = call["arguments"]
    return call["name"], json.loads(args) if isinstance(args, str) else args, tokens
