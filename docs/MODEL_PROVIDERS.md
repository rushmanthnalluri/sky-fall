# Using models with Skyfall on Windows

The source build offers one planner per run. It never tries another provider automatically. The existing offline **Run a command offline** commands, manual drawing, speech recognition and deterministic replay do not require a model server. **Run** and **Show me where to click** use the selected model. Rebuild the Windows application to include these controls in a previously installed copy.

## Setup

**Gemini.** Choose **Google Gemini** in **Connect AI**, add your key once via **Add API key…** (or set `GEMINI_API_KEY`), review the session sharing line, and click **Use Gemini**. Practice uses the Google Gen AI SDK and a strict one-step schema. Desktop Run and Guide retain the native tool adapter to support annotations and existing commands. The adapter transmits a simpler schema for Gemini and enforces point counts and numeric bounds locally.

**NVIDIA.** Choose **NVIDIA** in **Connect AI** and enter a dedicated key from [NVIDIA Build](https://build.nvidia.com/) in the masked dialog. If a key was shared in chat or exposed elsewhere, revoke and replace it first. Skyfall uses the fixed destination `https://integrate.api.nvidia.com/v1/chat/completions`, sends `parallel_tool_calls: False`, and defaults to Nemotron 3.5 Super VL (`nvidia/nemotron-3.5-super-vl-120b-a12b`). Nemotron 3.5 Lightning (`nvidia/nemotron-3.5-lightning-30b-a3b`, text-only), Nemotron 3 Nano Omni, Kimi K3.1 Pro (`moonshotai/kimi-k3.1-pro`, labeled `May time out`), and [Nemotron 3 Ultra](https://docs.api.nvidia.com/nim/reference/nvidia-nemotron-3-ultra-550b-a55b) (text-only) are supported via custom model IDs under **Advanced**.

When NVIDIA returns HTTP 503 and reports that image screening is temporarily unavailable, Run and Guide retry once with controls only. The same model stays in controls-only mode for the rest of that task. In **Review each step**, Skyfall asks again before sending the revised request. Enable **Exclude screenshots and mouse actions** under **Advanced** to omit images from the first request too. Practice, model checks and visual selector repair require the originally requested capabilities and skip this retry.

Some models may report degraded server status, time out or return prose. Skyfall stops on an invalid tool result and never switches provider automatically. Trials, capacity and API pricing are provider-specific.

1. Open **Connect AI**. Choose your service — Skyfall checks Windows Credential Manager and matching environment variables locally (zero network calls) and displays a status dot (`ready`, `warning`, `missing`, or `local`). Built-in routes have suggested models. Open **Advanced** only if you need a custom model ID, custom local port, **Exclude screenshots and mouse actions**, or **Review each step before sending** (unchecked by default). For Ollama, LM Studio and Local compatible, **Find local models** lists IDs from the selected port via a GET to `http://127.0.0.1:<port>/v1/models` without credentials, task data or redirects. Non-sensitive preferences (`provider`, `micMode`, `speed`, `shortcut`, `controlsOnly`) persist between launches; permissions, session instructions, custom models, and endpoints expire on exit.
2. For a built-in API, use **Add API key…** or set the matching environment variable before launch. The desktop app prefers the key saved in Windows Credential Manager and uses the environment key when no saved entry exists. Setup reports the source after you choose **Use \<Provider\>**. This confirms key selection only. The first model request tests access. Standalone planner calls still default to environment keys first. Local routes do not read cloud keys. The hosted compatible route uses a dedicated key for the exact endpoint.
3. Choose **Exclude screenshots and mouse actions** under **Advanced** if the model supports tool calls but cannot read images, or to avoid sending screenshots. This still sends the task, preferences, window application names, action history, control labels, IDs, focus state and geometry. It disables coordinate-based input, model annotations and visual selector repair. Local screen inspection can still occur.
4. Review the selected destination and data, then check the permission box. Changing provider, model, port, hosted URL or image mode clears consent. Voice cannot grant it. To change providers during a run, stop first. Revoking permission does not recall requests already sent.
5. Start with a disposable test window. Try **… → Show me where to click** on a named control. With a vision-capable model, ask it to put a small orange label next to a control. Use the orange arrow or Enter for an action. The voice equivalents are “Skyfall guide …” and “Skyfall model task …”. The older “Skyfall cloud task …” also uses the selected provider.

## What you need

| Choice | Required before the first task |
| --- | --- |
| Google Gemini | Google AI Studio key with access to [Gemini 3.1 Flash-Lite](https://ai.google.dev/gemini-api/docs/models/gemini-3.1-flash-lite) |
| OpenAI or OpenAI Responses | OpenAI Platform key with API billing or credits and access to [GPT-5.4 mini](https://developers.openai.com/api/docs/models/gpt-5.4-mini). Choose Responses for compatible API models requiring that interface. |
| Claude by Anthropic | Claude Console key with API access to [Haiku 4.5](https://platform.claude.com/docs/en/models/haiku-4-5/overview), a legacy model. Change the model if unavailable. |
| Ollama, LM Studio or Local compatible | A running server and loaded model supporting tools. No key required. Use **Enter ID or change port** if discovery is unavailable. |
| Custom HTTPS service | Full HTTPS chat completions URL, a key just for that endpoint, and the provider's model ID. |

Skyfall can check the local setup. It only learns whether the service accepts the key and supports a particular model when you submit a task. Chat subscriptions and CLI sign-ins do not supply these API credentials. Providers can charge for requests.

## Routes and credentials

| Settings choice | Destination and authentication | Compatibility |
| --- | --- | --- |
| Gemini | Google generateContent API, `GEMINI_API_KEY` or Gemini vault key | Native function declarations and optional JPEG input. The initial model is the existing project default. Verify availability in your account. |
| NVIDIA | Hosted Chat Completions, `NVIDIA_API_KEY` or NVIDIA vault key | Requires one valid function call. Use controls only for text models. |
| OpenAI | OpenAI Chat Completions, `OPENAI_API_KEY` or OpenAI vault key | Chat model with structured function calls. |
| OpenAI Responses | OpenAI Responses, same OpenAI API key | Responses-capable model with [function calling](https://developers.openai.com/api/docs/guides/function-calling/), including compatible Codex models if available to the API project. Skyfall sets store=false. Model availability changes. For example, [GPT-5.3-Codex](https://developers.openai.com/api/docs/models/gpt-5.3-codex) is marked deprecated. |
| Anthropic | Claude Messages API, `ANTHROPIC_API_KEY` or Anthropic vault key | Claude model with client-side [tool use](https://platform.claude.com/docs/en/agents-and-tools/tool-use/define-tools) and, for screenshots, [vision](https://platform.claude.com/docs/en/build-with-claude/vision). |
| Ollama, LM Studio, Local compatible | HTTP on 127.0.0.1, starting ports 11434, 1234 and 8080 respectively. Configurable ports 1024–65535. No authentication headers. | OpenAI-compatible `/v1/chat/completions` with native tool calls. Use an already loaded model in a trusted server. [Ollama compatibility](https://docs.ollama.com/openai) and [LM Studio tools](https://lmstudio.ai/docs/developer/openai-compat/tools) describe the server protocols. |
| Hosted compatible | User-specified public HTTPS Chat Completions URL and dedicated bearer key | For a hosted open-weight or other compatible model. The service must accept function tools, required tool choice, multimodal message content arrays and, unless Controls only is selected, JPEG data URLs. |

The model must return **one complete, validated function call** per step. Free text, ambiguous calls and unsupported tools fail closed. A server advertising OpenAI compatibility does not guarantee that a particular model supports the schema, vision, forced tool choice or the context size required for a desktop observation. Skyfall does not install, download, start or fine-tune models. There is no silent switch to a cloud model for unsupported actions.

## Hosted compatible endpoint

Enter the full URL, for example `https://models.example.com/v1/chat/completions` with your actual trusted host and path. Use an ASCII DNS name, HTTPS port 443 or a port from 1024 to 65535, and an ordinary unescaped path ending in `/chat/completions`. No user info, query strings, fragments or embedded credentials. Use **Add API key** for this destination, then recheck the displayed URL, model and data permission. Changing the host, nondefault port or case-sensitive path selects a different Credential Manager entry. No generic environment key or CLI token is used.

The direct HTTPS transport checks all returned addresses, rejects nonpublic destinations and connects to a checked numeric address using the original TLS hostname. It uses certificate validation and refuses redirects, with no environment proxy or provider fallback. A private gateway, an intercepting proxy requiring special configuration, custom authorization headers or a signed query URL may be incompatible. Skyfall cannot enforce what the chosen service does with received data. A loopback service may also call cloud providers. For Ollama see [local-only mode](https://docs.ollama.com/faq).

## Plans and billing

[Codex authentication](https://developers.openai.com/codex/auth/) distinguishes subscription sign-in within supported clients from usage billed to an OpenAI Platform API project. Skyfall uses the API route. A ChatGPT or Codex subscription, installed CLI or browser sign-in does not automatically authorize Skyfall's API requests.

[Anthropic's billing guidance](https://support.claude.com/en/articles/9876003-why-is-claude-api-usage-billed-separately-from-my-paid-claude-plan) distinguishes Claude subscriptions and API billing. Some plans include API credits. Check the Console for eligibility and balance. Skyfall still requires an authorized API key. It does not read Claude Code or Codex session files, start either agent or reuse login cookies.

## Verification and extension

Tests in `tests/test_providers.py` exercise real HTTP to an ephemeral loopback fixture and mock hosted transports, including DNS and TLS connection setup, credential separation, redirects, malformed outputs and consent changes. The annotation tests feed simulated OpenAI Chat and Gemini responses through the planner and Qt engine. Tests use no billable API calls or real credentials. Live model quality, plan entitlements and public endpoint interoperability require separate evaluation.

Add a fixed service in `src/skyfall/runtime/providers.py` with an explicit credential namespace, encoder and decoder. Keep the allowlisted tool schema, one-call validation, provider consent, repair limits and desktop action policy in place. New wire formats need their own contract tests. See [security limits](../SECURITY.md) and the [licensing inventory](LICENSING_REVIEW.md). External services and model weights have their own terms.
