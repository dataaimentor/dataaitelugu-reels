"""Open-weight model client for free hosted APIs, all OpenAI-compatible: Groq, NVIDIA,
Cloudflare Workers AI, Mistral, SambaNova, Google (Gemma), Z.ai, OpenRouter and GitHub Models.

A provider whose secret is missing is skipped. A chain entry with model "auto" asks that
provider for its current model list and adds every open-weight chat model it serves,
so the pool keeps up when hosts add or retire models.

Only models listed in config/pipeline.json -> models.text / models.vision can be
called; anything else raises before a request is made. Each call is validated
by the caller's check function; a rejected answer is sent back once with the
error so the model can repair it, then the next model in the chain is tried.
"""

from __future__ import annotations

import base64
import json
import os
import re
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable

from . import budget, events, store

ENDPOINTS = {
    # Sathwik's self-hosted FreeLLMAPI: an OpenAI-compatible proxy over all his provider keys, tried first
    # when FREELLMAPI_BASE_URL (e.g. https://host/v1) and FREELLMAPI_API_KEY are set; otherwise skipped.
    "freellmapi": ("{freellm}/chat/completions", "FREELLMAPI_API_KEY"),
    "groq": ("https://api.groq.com/openai/v1/chat/completions", "GROQ_API_KEY"),
    "github": ("https://models.github.ai/inference/chat/completions", "GITHUB_MODELS_TOKEN"),
    "openrouter": ("https://openrouter.ai/api/v1/chat/completions", "OPENROUTER_API_KEY"),
    "cloudflare": ("https://api.cloudflare.com/client/v4/accounts/{account}/ai/v1/chat/completions", "CLOUDFLARE_API_TOKEN"),
    "nvidia": ("https://integrate.api.nvidia.com/v1/chat/completions", "NVIDIA_API_KEY"),
    "mistral": ("https://api.mistral.ai/v1/chat/completions", "MISTRAL_API_KEY"),
    "sambanova": ("https://api.sambanova.ai/v1/chat/completions", "SAMBANOVA_API_KEY"),
    "google": ("https://generativelanguage.googleapis.com/v1beta/openai/chat/completions", "GEMINI_API_KEY"),
    "zai": ("https://api.z.ai/api/paas/v4/chat/completions", "ZAI_API_KEY"),
    # OVHcloud AI Endpoints: free without a key (2 requests/min per model per IP). A key would be billed,
    # so it is never sent unless OVH_AI_ENDPOINTS_ACCESS_TOKEN is set on purpose.
    "ovh": ("https://oai.endpoints.kepler.ai.cloud.ovh.net/v1/chat/completions", "OVH_AI_ENDPOINTS_ACCESS_TOKEN"),
}
KEYLESS = {"ovh"}
ANON = "anonymous"
# Model-list endpoints used by "auto" entries.
MODEL_LISTS = {
    "groq": "https://api.groq.com/openai/v1/models",
    "nvidia": "https://integrate.api.nvidia.com/v1/models",
    "mistral": "https://api.mistral.ai/v1/models",
    "sambanova": "https://api.sambanova.ai/v1/models",
    "google": "https://generativelanguage.googleapis.com/v1beta/openai/models",
    "cloudflare": "https://api.cloudflare.com/client/v4/accounts/{account}/ai/models/search?task=Text%20Generation&per_page=100",
    "ovh": "https://oai.endpoints.kepler.ai.cloud.ovh.net/v1/models",
}
# Names that mark a model as not a general chat model (embeddings, safety filters, speech...).
NOT_CHAT = ("embed", "rerank", "guard", "safeguard", "whisper", "tts", "orpheus", "reward", "retriev",
            "parse", "ocr", "clip", "speech", "audio", "lora", "diffusion", "flux", "-base", "medium")
# Hosts whose Gemma models reject a system message: it is folded into the user turn.
NO_SYSTEM = {"google"}
MAX_TOKENS = {"groq": 8000, "openrouter": 8000}
_fake: Callable | None = None
# Token usage the last _call() reported (None when the host sent none).
_last_usage: int | None = None
# Providers whose account-wide daily free allowance ran out during this process.
# Groq limits are per model, so Groq is never put here; its models fail over one by one.
_exhausted: set[str] = set()
_DAILY_CAP = {
    "cloudflare": ("4006", "daily free allocation"),
    "openrouter": ("free-models-per-day", "free model requests per day"),
    "nvidia": ("per day", "daily limit", "credits"),
    "mistral": ("per month", "monthly", "per day"),
    "sambanova": ("per day", "daily"),
    "zai": ("per day", "daily", "insufficient balance"),
}


class LLMError(RuntimeError):
    pass


def set_fake(fn: Callable | None) -> None:
    """Tests install a function (agent_id, prompt, kind) -> dict."""
    global _fake
    _fake = fn


def is_open(model: str) -> bool:
    fams = store.config()["models"].get("open_families", [])
    m = model.lower()
    return model == "auto" or model.startswith("auto-free") or any(f in m for f in fams)


_or_cache: dict = {}


def _openrouter_free(vision: bool) -> list[str]:
    """Current free open-weight models on OpenRouter (the free list rotates)."""
    key = "vision" if vision else "text"
    if key not in _or_cache:
        try:
            req = urllib.request.Request("https://openrouter.ai/api/v1/models", headers={"User-Agent": "dataaitelugu-agents"})
            with urllib.request.urlopen(req, timeout=30) as r:
                data = json.loads(r.read().decode())["data"]
        except Exception:  # noqa: BLE001
            data = []
        fams = store.config()["models"].get("open_families", [])
        picks = []
        for m in data:
            mid = m.get("id", "")
            mods = (m.get("architecture") or {}).get("input_modalities") or []
            if mid.endswith(":free") and any(f in mid.lower() for f in fams) and (not vision or "image" in mods):
                picks.append(mid)
        picks.sort(key=lambda x: next((i for i, f in enumerate(fams) if f in x.lower()), 99))
        _or_cache[key] = [m for m in picks if not any(w in m.lower() for w in NOT_CHAT)]
    return _or_cache[key]


_list_cache: dict = {}


def _listed(provider: str) -> list[str]:
    """Open-weight chat models a provider lists right now ([] if it can't be reached)."""
    if provider not in _list_cache:
        ids: list[str] = []
        token = _token(provider)
        if token and provider in MODEL_LISTS:
            url = MODEL_LISTS[provider].replace("{account}", os.environ.get("CLOUDFLARE_ACCOUNT_ID", ""))
            try:
                req = urllib.request.Request(url, headers={**_auth(token), "User-Agent": "dataaitelugu-agents"})
                with urllib.request.urlopen(req, timeout=30) as r:
                    data = json.loads(r.read().decode())
                rows = data.get("data") or data.get("result") or []
                ids = [str(m.get("id") or m.get("name") or "") for m in rows if isinstance(m, dict)]
            except Exception as exc:  # noqa: BLE001 - discovery is best effort
                print(f"[llm] could not list {provider} models: {str(exc)[:120]}", flush=True)
        fams = store.config()["models"].get("open_families", [])
        picks = []
        for mid in ids:
            mid = mid.removeprefix("models/")
            low = mid.lower()
            if mid and any(f in low for f in fams) and not any(w in low for w in NOT_CHAT) and mid not in picks:
                picks.append(mid)
        picks.sort(key=lambda x: next((i for i, f in enumerate(fams) if f in x.lower()), 99))
        _list_cache[provider] = picks
    return _list_cache[provider]


def freellm_cfg() -> dict:
    return {"model": "auto", "kinds": ["text", "critic"], "timeout": 90,
            **(store.config()["models"].get("freellmapi") or {})}


def _freellm_base() -> str:
    base = os.environ.get("FREELLMAPI_BASE_URL", "").strip().rstrip("/")
    if base.endswith("/chat/completions"):
        base = base[: -len("/chat/completions")]
    return base if re.match(r"^https?://[^/\s]+", base) else ""


def allowed(kind: str) -> list[dict]:
    entries = store.config()["models"][kind]
    seen = {(e["provider"], e["model"]) for e in entries}
    out = []
    fl = freellm_cfg()
    if kind in fl["kinds"] and _freellm_base() and _token("freellmapi") and "freellmapi" not in _exhausted:
        out.append({"provider": "freellmapi", "model": fl["model"]})  # first; any failure falls through below
    for e in entries:
        if not is_open(e["model"]):
            raise LLMError(f"{e['model']} is not an open-weight model; refusing to call it")
        if e["provider"] == "openrouter" and e["model"].startswith("auto-free"):
            found = _openrouter_free(e["model"].endswith("vision"))
        elif e["model"] == "auto":
            found = _listed(e["provider"]) if kind == "text" else []
        else:
            out.append(e)
            continue
        for m in found[:e.get("max", 8)]:
            if (e["provider"], m) not in seen:
                seen.add((e["provider"], m))
                out.append({"provider": e["provider"], "model": m})
    return out


def _token(provider: str) -> str | None:
    if provider == "cloudflare" and not os.environ.get("CLOUDFLARE_ACCOUNT_ID"):
        return None
    if provider == "freellmapi" and not _freellm_base():
        return None
    _, env = ENDPOINTS[provider]
    tok = os.environ.get(env)
    if not tok and provider == "github":
        tok = os.environ.get("GITHUB_TOKEN")
    if not tok and provider in KEYLESS and os.environ.get("AGENT_KEYLESS", "1") != "0":
        tok = ANON
    return tok


def _auth(token: str) -> dict:
    return {} if token == ANON else {"Authorization": f"Bearer {token}"}


def parse_json(raw: str) -> dict:
    text = re.sub(r"<think>.*?</think>", "", raw, flags=re.S).strip()  # reasoning models
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.S)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start >= 0 and end > start:
            return json.loads(text[start:end + 1])
        raise


def _post(url: str, token: str, body: dict, timeout: int = 180, extra: dict | None = None) -> dict:
    headers = {**_auth(token), "Content-Type": "application/json",
               "Accept": "application/json", "User-Agent": "dataaitelugu-agents"}
    headers.update(extra or {})
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST", headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = resp.read().decode(errors="replace")
    try:
        return json.loads(body)
    except json.JSONDecodeError:
        raise LLMError(f"non-JSON reply from {url.split('/')[2]}: {body[:160]!r}")


def _call(provider: str, model: str, messages: list, temperature: float, json_mode: bool) -> str:
    url, _ = ENDPOINTS[provider]
    url = url.replace("{account}", os.environ.get("CLOUDFLARE_ACCOUNT_ID", "")).replace("{freellm}", _freellm_base())
    proxy = provider == "freellmapi"
    timeout = int(freellm_cfg()["timeout"]) if proxy else 180
    extra = {"X-GitHub-Api-Version": "2022-11-28"} if provider == "github" else \
        {"HTTP-Referer": "https://github.com/dataaimentor/dataaitelugu-reels", "X-Title": "dataaitelugu agents"} if provider == "openrouter" else {}
    token = _token(provider)
    if not token:
        raise LLMError(f"{provider}: no token configured")
    if provider in NO_SYSTEM and messages and messages[0]["role"] == "system":
        first = messages[1]["content"]
        merged = messages[0]["content"] + "\n\n" + first if isinstance(first, str) else \
            [{"type": "text", "text": messages[0]["content"]}] + list(first)  # vision: text part first
        messages = [{"role": "user", "content": merged}] + messages[2:]
    body = {"model": model, "messages": messages, "temperature": temperature,
            "max_tokens": MAX_TOKENS.get(provider, 4000)}
    if json_mode and provider != "cloudflare":
        body["response_format"] = {"type": "json_object"}
    if provider == "groq" and model.startswith("openai/gpt-oss"):
        body["reasoning_effort"] = "medium"
    elif provider == "groq" and model.startswith("qwen/"):
        body["reasoning_format"] = "hidden"  # JSON mode rejects raw <think> output
    global _last_usage
    _last_usage = None
    last = None
    for attempt in range(2 if proxy else 4):
        try:
            data = _post(url, token, body, timeout=timeout, extra=extra)
            usage = data.get("usage") or {}
            if isinstance(usage, dict) and usage.get("total_tokens"):
                _last_usage = int(usage["total_tokens"])
            content = data["choices"][0]["message"].get("content") or ""
            if not content.strip():
                raise LLMError("empty completion")
            return content
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode(errors="replace")[:300]
            last = LLMError(f"{provider}/{model} HTTP {exc.code}: {detail}")
            if any(k in detail.lower() for k in _DAILY_CAP.get(provider, ())):
                _exhausted.add(provider)  # whole account is out for today: skip its other models
                print(f"[llm] {provider} daily free allowance used up; skipping it for this run", flush=True)
                break
            if exc.code == 400 and json_mode and "response_format" in body:
                body.pop("response_format")  # some hosts reject JSON mode; prompt still demands JSON
                continue
            if exc.code in (401, 402, 403, 404, 413):
                if proxy and exc.code != 413:
                    _exhausted.add(provider)  # wrong key or address: no point asking it again this run
                break
            try:
                ra = float(exc.headers.get("retry-after", "0") or 0)
            except ValueError:
                ra = 0
            m = re.search(r"try again in (?:(\d+)m)?([\d.]+)s", detail)
            if not ra and m:
                ra = 60 * float(m.group(1) or 0) + float(m.group(2))
            per_minute = "per minute" in detail.lower()  # a per-minute limit clears within a minute: wait for it
            if ra > (65 if per_minute else 30):
                break  # daily/free-tier quota hit: hand over to the next free provider now
            time.sleep(ra or 4 * (attempt + 1))
        except (urllib.error.URLError, TimeoutError, LLMError, KeyError) as exc:
            last = LLMError(f"{provider}/{model}: {type(exc).__name__}: {exc}")
            if proxy and isinstance(exc, (urllib.error.URLError, TimeoutError)):
                _exhausted.add(provider)  # proxy down or too slow: use the direct keys for the rest of the run
                print("[llm] FreeLLMAPI unreachable; using the direct provider keys for this run", flush=True)
                break
            time.sleep(3 * (attempt + 1))
    raise last or LLMError("unknown failure")


def ask_json(prompt: str, check: Callable[[dict], None] | None = None, *, system: str = "",
             temperature: float = 0.6, kind: str = "text", images: list[Path] | None = None) -> dict:
    """Ask the first available open-weight model for JSON that passes check()."""
    global _last_usage
    rec = events.current()
    if _fake:
        data = _fake(rec["agent"] if rec else "", prompt, kind)
        if check:
            check(data)
        return data

    sys_msg = (system + "\n" if system else "") + "Reply with one JSON object only. No markdown, no commentary."
    content: list | str = prompt
    if images:
        content = [{"type": "text", "text": prompt}] + [
            {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," +
                                                base64.b64encode(Path(p).read_bytes()).decode()}}
            for p in images]
    errors = []
    lim = budget.cfg()
    max_requests, repairs = int(lim["max_requests_per_ask"]), int(lim["repairs_per_model"])
    answered = 0  # requests that came back with an answer (and so cost tokens)
    for entry in allowed(kind):
        provider, model = entry["provider"], entry["model"]
        if not _token(provider) or provider in _exhausted:
            continue  # provider not configured or out of quota: fall through to the next one
        messages = [{"role": "system", "content": sys_msg}, {"role": "user", "content": content}]
        for attempt in range(1 + repairs):
            if answered >= max_requests:
                raise LLMError(f"gave up after {answered} model answers failed the checks (budget.max_requests_per_ask): "
                               + " | ".join(errors[-4:]))
            budget.check()  # raises BudgetExceeded once this lesson has used its tokens
            t0 = time.time()
            raw, tokens = "", 0
            _last_usage = None
            try:
                raw = _call(provider, model, messages, temperature, json_mode=True)
                answered += 1
                tokens = budget.charge(_last_usage or budget.estimate(sys_msg, prompt, raw,
                                                                      *[m["content"] for m in messages[2:]]))
                data = parse_json(raw)
                if check:
                    check(data)
                if rec is not None:
                    rec["model_calls"].append({"provider": provider, "model": model, "ok": True,
                                               "sec": round(time.time() - t0, 2), "tokens": tokens})
                return data
            except Exception as exc:  # noqa: BLE001 - any bad answer is fed back to the model
                if isinstance(exc, json.JSONDecodeError):
                    exc = ValueError(f"reply was not valid JSON ({exc}); it began {raw[:120]!r}")
                if rec is not None:
                    rec["model_calls"].append({"provider": provider, "model": model, "ok": False,
                                               "sec": round(time.time() - t0, 2), "tokens": tokens,
                                               "error": str(exc)[:200]})
                errors.append(f"{model}: {exc}")
                print(f"[llm] {model} attempt {attempt + 1} rejected: {str(exc)[:240]}", flush=True)
                if isinstance(exc, LLMError):
                    break  # transport failure: move to the next model
                messages = messages[:2] + [
                    {"role": "assistant", "content": raw[:8000]},
                    {"role": "user", "content": f"That answer was rejected: {exc}. Return the full corrected JSON."}]
    raise LLMError("all open-weight models failed: " + " | ".join(errors[-6:]))
