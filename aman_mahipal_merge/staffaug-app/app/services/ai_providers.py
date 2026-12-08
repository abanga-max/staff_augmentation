"""AI providers for matching: Anthropic Claude (official SDK) plus OpenAI-compatible APIs
(OpenAI/ChatGPT, Google Gemini, Groq, OpenRouter, Mistral, DeepSeek, local Ollama).

Every non-Claude provider here speaks the OpenAI "chat completions" format, so one small HTTP client covers
them all. Each provider's key and chosen model are stored separately, so an admin can switch between them.
"""
import json
import os
import re
import time

import requests

PROVIDERS = {
    "anthropic": {
        "name": "Anthropic Claude", "kind": "anthropic", "env": "ANTHROPIC_API_KEY",
        "key_url": "https://console.anthropic.com/settings/keys",
        "cost": "Paid per use", "default_model": "claude-opus-5-5",
        "suggested": ["claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"],
        "privacy": "API data isn't used to train models by default.",
    },
    "openai": {
        "name": "OpenAI (ChatGPT models)", "kind": "openai", "env": "OPENAI_API_KEY",
        "base_url": "https://api.openai.com/v1", "key_url": "https://platform.openai.com/api-keys",
        "cost": "Paid per use", "default_model": "",
        "suggested": [],
        "privacy": "API data isn't used to train models by default. (A ChatGPT Plus subscription doesn't include API credit.)",
    },
    "gemini": {
        "name": "Google Gemini", "kind": "openai", "env": "GEMINI_API_KEY",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "key_url": "https://aistudio.google.com/app/apikey",
        "cost": "Free tier (rate-limited), paid for more", "default_model": "gemini-flash-latest",
        "suggested": [],
        "privacy": "On the free tier Google may use inputs to improve its products; paid tier doesn't.",
    },
    "groq": {
        "name": "Groq (fast open models)", "kind": "openai", "env": "GROQ_API_KEY",
        "base_url": "https://api.groq.com/openai/v1", "key_url": "https://console.groq.com/keys",
        "cost": "Free tier (rate-limited), paid for more", "default_model": "",
        "suggested": [],
        "privacy": "Check Groq's terms for how free-tier data is handled.",
    },
    "openrouter": {
        "name": "OpenRouter (hundreds of models, some free)", "kind": "openai", "env": "OPENROUTER_API_KEY",
        "base_url": "https://openrouter.ai/api/v1", "key_url": "https://openrouter.ai/keys",
        "cost": "Free models available (marked 'free'), others paid", "default_model": "",
        "suggested": [],
        "privacy": "Free models may log prompts at the model provider. Avoid them for sensitive resumes.",
    },
    "mistral": {
        "name": "Mistral AI", "kind": "openai", "env": "MISTRAL_API_KEY",
        "base_url": "https://api.mistral.ai/v1", "key_url": "https://console.mistral.ai/api-keys",
        "cost": "Free experiment tier, paid for more", "default_model": "",
        "suggested": [],
        "privacy": "Check Mistral's terms for how free-tier data is handled.",
    },
    "deepseek": {
        "name": "DeepSeek", "kind": "openai", "env": "DEEPSEEK_API_KEY",
        "base_url": "https://api.deepseek.com/v1", "key_url": "https://platform.deepseek.com/api_keys",
        "cost": "Paid per use (low cost)", "default_model": "",
        "suggested": [],
        "privacy": "Data is processed on servers in China; check this fits your data rules.",
    },
    "ollama": {
        "name": "Ollama (local, free, private)", "kind": "openai", "env": None, "needs_key": False,
        "base_url": "http://localhost:11434/v1", "key_url": "https://ollama.com/download",
        "cost": "Free (runs on your own computer)", "default_model": "",
        "suggested": [],
        "privacy": "Everything stays on your machine. Needs a decent PC; quality depends on the model.",
    },
}

# Model ids that aren't chat/text models (images, audio, embeddings...) are hidden from the picker.
_SKIP = ("embed", "whisper", "tts", "audio", "realtime", "transcribe", "image", "dall-e", "moderation",
         "guard", "search", "davinci", "babbage", "imagen", "veo", "aqa", "computer-use", "lyria", "sora")


class ProviderError(Exception):
    pass


def provider_info(key):
    return PROVIDERS.get(key, PROVIDERS["anthropic"])


def env_key(provider):
    env = provider_info(provider).get("env")
    return os.environ.get(env) if env else None


def _headers(api_key):
    h = {"Content-Type": "application/json"}
    if api_key:
        h["Authorization"] = f"Bearer {api_key}"
    return h


def _error_message(r):
    """Provider's own error text. Handles {"error": {...}}, {"error": "..."} and Google's [{"error": {...}}]."""
    try:
        body = r.json()
    except ValueError:
        return (r.text or "").strip()[:300]
    if isinstance(body, list) and body:
        body = body[0]
    if not isinstance(body, dict):
        return str(body)[:300]
    err = body.get("error", body.get("message", ""))
    if isinstance(err, dict):
        err = err.get("message") or err.get("status") or json.dumps(err)
    return str(err).strip()[:300]


def _raise_for(provider, r):
    name = provider_info(provider)["name"]
    detail = _error_message(r)
    if r.status_code in (401, 403):
        raise ProviderError(f"{name}: the API key was rejected or has no access ({detail}).")
    if r.status_code == 404:
        raise ProviderError(f"{name}: {detail or 'model or endpoint not found'}. Choose another model in Admin > AI Matching.")
    if r.status_code == 429:
        raise ProviderError(f"{name}: rate limit or free quota reached; wait a minute, lower 'Candidates per "
                            f"request' or 'Evaluate top N' ({detail}).")
    raise ProviderError(f"{name}: error {r.status_code}: {detail}")


# Gemini: names that are not text-generation models even though they support generateContent.
_GEMINI_SKIP = ("tts", "image", "robotics", "computer-use", "transcribe", "nano-banana", "customtools", "embedding",
                "imagen", "veo", "aqa", "native-audio", "live", "lyria", "antigravity", "gemma-3n")


def _gemini_models(api_key):
    """Gemini's native model list says which models generate text; the OpenAI-style list doesn't."""
    try:
        r = requests.get("https://generativelanguage.googleapis.com/v1beta/models",
                         headers={"x-goog-api-key": api_key or ""}, params={"pageSize": 200}, timeout=30)
    except requests.RequestException:
        raise ProviderError("Google Gemini: could not connect.")
    if r.status_code != 200:
        _raise_for("gemini", r)
    models = []
    for m in r.json().get("models", []):
        mid = m.get("name", "").removeprefix("models/")
        if "generateContent" not in m.get("supportedGenerationMethods", []):
            continue
        if not mid.startswith(("gemini", "gemma")) or any(x in mid.lower() for x in _GEMINI_SKIP):
            continue
        models.append(mid)

    def rank(mid):
        # "-latest" aliases always point at a model new users can use; "flash-lite" is the least busy on the
        # free tier. Pro and experimental code-named models go last.
        family = 0 if "flash-lite" in mid else 1 if "flash" in mid else 2 if "pro" in mid else 3
        nums = re.findall(r"\d+(?:\.\d+)?", mid)
        ver = float(nums[0]) if nums else 0
        unstable = "preview" in mid or "exp" in mid
        return (not mid.endswith("-latest"), family, unstable, -ver, mid)

    models.sort(key=rank)
    return [(m, f"{m} (recommended, always the latest)" if m.endswith("-latest") else m) for m in models]


def recommended_models(provider, models):
    """Order in which 'Auto-pick a working model' tries models (cheap, fast, stable ones first)."""
    ids = [m[0] for m in models]
    if provider == "openrouter":
        return [m for m in ids if m.endswith(":free")][:6] + [m for m in ids if not m.endswith(":free")][:2]
    if provider == "gemini":
        return ids[:6]
    pref = ("mini", "flash", "small", "lite", "haiku", "8b", "70b", "versatile", "chat")
    return sorted(ids, key=lambda m: (not any(p in m.lower() for p in pref), m))[:6]


def list_models(provider, api_key=None, base_url=None):
    """Return [(model_id, label)] available for this key, best-effort filtered to text/chat models."""
    info = provider_info(provider)
    if info["kind"] == "anthropic":
        import anthropic
        client = anthropic.Anthropic(api_key=api_key) if api_key else anthropic.Anthropic()
        try:
            return [(m.id, getattr(m, "display_name", None) or m.id) for m in client.models.list(limit=100)]
        except anthropic.AuthenticationError:
            raise ProviderError("Anthropic: invalid API key.")
        except anthropic.APIConnectionError:
            raise ProviderError("Anthropic: network error.")
        except anthropic.APIStatusError as e:
            raise ProviderError(f"Anthropic: error {e.status_code}.")
    if provider == "gemini" and (not base_url or base_url.rstrip("/") == info["base_url"]):
        return _gemini_models(api_key)

    url = (base_url or info["base_url"]).rstrip("/") + "/models"
    try:
        r = requests.get(url, headers=_headers(api_key), timeout=30)
    except requests.RequestException:
        hint = " Is Ollama running?" if provider == "ollama" else ""
        raise ProviderError(f"{info['name']}: could not connect.{hint}")
    if r.status_code != 200:
        _raise_for(provider, r)
    models = []
    for m in r.json().get("data", []):
        mid = (m.get("id") or "").removeprefix("models/")
        low = mid.lower()
        if not mid or any(s in low for s in _SKIP):
            continue
        if provider == "openai" and ("instruct" in low or not re.match(r"^(gpt|o\d|chatgpt)", low)):
            continue
        free = mid.endswith(":free") or (m.get("pricing") or {}).get("prompt") == "0"
        label = f"{mid.removesuffix(':free')} (free)" if free else mid
        models.append((mid, label))
    # Free models first (OpenRouter), then alphabetical.
    models.sort(key=lambda x: (not x[1].endswith("(free)"), x[0]))
    return models


def _extract_json(text):
    text = (text or "").strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fence:
        text = fence.group(1).strip()
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1:
        raise ValueError("no JSON object")
    return json.loads(text[start:end + 1])


_SYSTEM_UNSUPPORTED = ("developer instruction", "system instruction", "system message", "system role",
                       "role 'system'", "role \"system\"", "system prompt")
_RETRYABLE = {429, 500, 502, 503, 504}


def _post(provider, url, api_key, payload, timeout):
    """POST with automatic waiting and retrying on rate limits / temporary server errors."""
    info = provider_info(provider)
    for attempt in range(4):
        try:
            r = requests.post(url, headers=_headers(api_key), json=payload, timeout=timeout)
        except requests.Timeout:
            raise ProviderError(f"{info['name']}: the model took too long to answer.")
        except requests.RequestException:
            hint = " Is Ollama running?" if provider == "ollama" else ""
            raise ProviderError(f"{info['name']}: could not connect.{hint}")
        if r.status_code not in _RETRYABLE or attempt == 3:
            return r
        try:
            wait = min(30.0, float(r.headers.get("retry-after", "")))
        except ValueError:
            wait = 2.0 * (2 ** attempt)  # 2s, 4s, 8s
        time.sleep(wait)
    return r


def chat_json(provider, api_key, base_url, model, system, user_content, schema, timeout=300):
    """Ask an OpenAI-compatible model for JSON matching `schema`. Returns (data, usage).

    Works around differences between providers and models:
      * strict JSON-schema output -> plain JSON mode -> prompt-only, for models that don't support a mode;
      * models that reject a system message get the instructions inside the user message instead;
      * rate limits and temporary server errors are retried with a short wait.
    """
    info = provider_info(provider)
    url = (base_url or info["base_url"]).rstrip("/") + "/chat/completions"
    system = (system + "\n\nReply with only a JSON object (no other text) that matches this JSON schema:\n"
              + json.dumps(schema))
    with_system = [{"role": "system", "content": system}, {"role": "user", "content": user_content}]
    if isinstance(user_content, list):  # multi-part content (text + images)
        merged = [{"role": "user", "content": [{"type": "text", "text": system + "\n\n---\n\n"}] + user_content}]
    else:
        merged = [{"role": "user", "content": f"{system}\n\n---\n\n{user_content}"}]
    formats = [{"type": "json_schema", "json_schema": {"name": "result", "strict": True, "schema": schema}},
               {"type": "json_object"}, None]
    messages, i, r = with_system, 0, None
    while i < len(formats):
        fmt = formats[i]
        payload = {"model": model, "messages": messages, **({"response_format": fmt} if fmt else {})}
        r = _post(provider, url, api_key, payload, timeout)
        if r.status_code in (400, 422):
            msg = _error_message(r).lower()
            if messages is with_system and any(k in msg for k in _SYSTEM_UNSUPPORTED):
                messages = merged  # retry the same format without a system message
                continue
            if fmt is not None:
                i += 1  # this model doesn't accept that response format; try the next one
                continue
        break
    if r.status_code != 200:
        _raise_for(provider, r)
    try:
        data = r.json()
    except ValueError:
        raise ProviderError(f"{info['name']}: unexpected response from the API.")
    if isinstance(data, list) and data:
        data = data[0]
    choice = (data.get("choices") or [{}])[0] if isinstance(data, dict) else {}
    if choice.get("finish_reason") == "length":
        raise ProviderError(f"{info['name']}: the answer was cut off; lower 'Candidates per request'.")
    content = (choice.get("message") or {}).get("content")
    if isinstance(content, list):  # some providers return content parts
        content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
    if not content:
        raise ProviderError(f"{info['name']}: the model returned an empty answer. Try another model.")
    try:
        parsed = _extract_json(content)
    except ValueError:
        raise ProviderError(f"{info['name']}: the model didn't return valid JSON. Try a larger model.")
    usage = data.get("usage") or {}
    return parsed, {"input": usage.get("prompt_tokens") or 0, "output": usage.get("completion_tokens") or 0}
