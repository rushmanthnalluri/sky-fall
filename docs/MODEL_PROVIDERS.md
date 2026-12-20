# Using models with Skyfall on Windows

The source build offers one planner per run. It never tries another provider automatically. The existing offline **Local** commands, manual drawing, speech recognition and deterministic replay do not require a model server. **Run** and **Guide** use the selected model. Rebuild the Windows application to include these controls in a previously installed copy.

## Setup

1. Open **Settings** on the bar or in the Windows tray. Choose a provider and type the exact model ID available in that account or running server. Profiles are remembered while Skyfall is open.
2. For a built-in API, use **Store key** or set the matching environment variable before launch. Environment keys take precedence. Keys entered in the UI go to Windows Credential Manager. Local routes do not read cloud keys. The hosted compatible route uses a dedicated key for the exact endpoint.
3. Choose **Controls only** if the model supports tool calls but cannot read images, or to avoid sending screenshots. This still sends the task, preferences, window application names, action history, control labels, IDs, focus state and geometry. It disables coordinate-based input, model annotations and visual selector repair. Local screen inspection can still occur.
4. Review the selected destination and data, then check the permission box. Changing provider, model, port, hosted URL or image mode clears consent. Voice cannot grant it. To change providers during a run, stop first. Revoking permission does not recall requests already sent.
5. Start with a disposable test window. Try **Guide** on a named control. With a vision-capable model, ask it to put a small blue label next to a control. Use **Run** for an action. The voice equivalents are “Skyfall guide …” and “Skyfall model task …”. The older “Skyfall cloud task …” also uses the selected provider.

## Routes and credentials

| Settings choice | Destination and authentication | Compatibility |
| --- | --- | --- |
| Gemini | Google generateContent API, `GEMINI_API_KEY` or Gemini vault key | Native function declarations and optional JPEG input. The initial model is the existing project default. Verify availability in your account. |
| OpenAI | OpenAI Chat Completions, `OPENAI_API_KEY` or OpenAI vault key | Chat model with structured function calls. |
| OpenAI Responses | OpenAI Responses, same OpenAI API key | Responses-capable model with [function calling](https://developers.openai.com/api/docs/guides/function-calling/), including compatible Codex models if available to the API project. Skyfall sets store=false. Model availability changes. For example, [GPT-5.3-Codex](https://developers.openai.com/api/docs/models/gpt-5.3-codex) is marked deprecated. |
| Anthropic | Claude Messages API, `ANTHROPIC_API_KEY` or Anthropic vault key | Claude model with client-side [tool use](https://platform.claude.com/docs/en/agents-and-tools/tool-use/define-tools) and, for screenshots, [vision](https://platform.claude.com/docs/en/build-with-claude/vision). |
| Ollama, LM Studio, Local compatible | HTTP on 127.0.0.1, starting ports 11434, 1234 and 8080 respectively. Configurable ports 1024–65535. No authentication headers. | OpenAI-compatible `/v1/chat/completions` with native tool calls. Use an already loaded model in a trusted server. [Ollama compatibility](https://docs.ollama.com/openai) and [LM Studio tools](https://lmstudio.ai/docs/developer/openai-compat/tools) describe the server protocols. |
| Hosted compatible | User-specified public HTTPS Chat Completions URL and dedicated bearer key | For a hosted open-weight or other compatible model. The service must accept function tools, required tool choice, multimodal message content arrays and, unless Controls only is selected, JPEG data URLs. |

The model must return **one complete, validated function call** per step. Free text, ambiguous calls and unsupported tools fail closed. A server advertising OpenAI compatibility does not guarantee that a particular model supports the schema, vision, forced tool choice or the context size required for a desktop observation. Skyfall does not install, download, start or fine-tune models. There is no silent switch to a cloud model for unsupported actions.

## Hosted compatible endpoint

Enter the full URL, for example `https://models.example.com/v1/chat/completions` with your actual trusted host and path. Use an ASCII DNS name, HTTPS port 443 or a port from 1024 to 65535, and an ordinary unescaped path ending in `/chat/completions`. No user info, query strings, fragments or embedded credentials. Use **Store key** for this destination, then recheck the displayed URL, model and data permission. Changing the host, nondefault port or case-sensitive path selects a different Credential Manager entry. No generic environment key or CLI token is used.

The direct HTTPS transport checks all returned addresses, rejects nonpublic destinations and connects to a checked numeric address using the original TLS hostname. It uses certificate validation and refuses redirects, with no environment proxy or provider fallback. A private gateway, an intercepting proxy requiring special configuration, custom authorization headers or a signed query URL may be incompatible. Skyfall cannot enforce what the chosen service does with received data. A loopback service may also call cloud providers. For Ollama see [local-only mode](https://docs.ollama.com/faq).

## Plans and billing

[Codex authentication](https://developers.openai.com/codex/auth/) distinguishes subscription sign-in within supported clients from usage billed to an OpenAI Platform API project. Skyfall uses the API route. A ChatGPT or Codex subscription, installed CLI or browser sign-in does not automatically authorize Skyfall's API requests.

[Anthropic's billing guidance](https://support.claude.com/en/articles/9876003-why-is-claude-api-usage-billed-separately-from-my-paid-claude-plan) distinguishes Claude subscriptions and API billing. Some plans include API credits. Check the Console for eligibility and balance. Skyfall still requires an authorized API key. It does not read Claude Code or Codex session files, start either agent or reuse login cookies.

## Verification and extension

Tests in `tests/test_providers.py` exercise real HTTP to an ephemeral loopback fixture and mock hosted transports, including DNS and TLS connection setup, credential separation, redirects, malformed outputs and consent changes. The annotation tests feed simulated OpenAI Chat and Gemini responses through the planner and Qt engine. Tests use no billable API calls or real credentials. Live model quality, plan entitlements and public endpoint interoperability require separate evaluation.

Add a fixed service in `src/skyfall/runtime/providers.py` with an explicit credential namespace, encoder and decoder. Keep the allowlisted tool schema, one-call validation, provider consent, repair limits and desktop action policy in place. New wire formats need their own contract tests. See [security limits](../SECURITY.md) and the [licensing inventory](LICENSING_REVIEW.md). External services and model weights have their own terms.
