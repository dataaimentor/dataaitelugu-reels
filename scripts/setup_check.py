"""Setup check: what is configured, what works, what is left. Reads only, posts nothing, prints no secret values.

Run by the "Setup check" workflow (Actions > Setup check > Run workflow). Each line is
OK, MISSING, FAIL or INFO, with what to do next. Exit code is always 0 so the whole list
is shown; the summary at the end counts what still needs you.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agents import llm, meta_publish, store  # noqa: E402

ROWS: list[tuple[str, str, str]] = []

SECRETS = [
    ("META_ACCESS_TOKEN", "post reels, read comments and stats"),
    ("META_IG_USER_ID", "which Instagram account to post to"),
    ("VOICE_REF_B64", "your voice clip for IndicF5"),
    ("HF_TOKEN", "download IndicF5 (gated)"),
    ("FREELLMAPI_BASE_URL", "optional: your FreeLLMAPI address"),
    ("FREELLMAPI_API_KEY", "optional: your FreeLLMAPI key"),
    ("GROQ_API_KEY", "model key"), ("GEMINI_API_KEY", "model key"), ("OPENROUTER_API_KEY", "model key"),
    ("MISTRAL_API_KEY", "model key"), ("SAMBANOVA_API_KEY", "model key"), ("NVIDIA_API_KEY", "model key"),
    ("ZAI_API_KEY", "model key"), ("CLOUDFLARE_API_TOKEN", "model key"), ("CLOUDFLARE_ACCOUNT_ID", "model key"),
    ("TAVILY_API_KEY", "optional: extra news search"),
]
VARS = ["PIPELINE_ENABLED", "AUTO_PUBLISH", "DM_ENABLED", "META_LOGIN_FLOW", "PUBLIC_MEDIA_BASE_URL", "VOICE_REF_TEXT"]
NEEDED_SCOPES = {"instagram_basic", "instagram_content_publish", "instagram_manage_comments",
                 "instagram_manage_insights", "pages_show_list", "pages_read_engagement"}


def row(state: str, what: str, note: str = "") -> None:
    ROWS.append((state, what, note))
    print(f"{state:8} {what}" + (f"  -  {note}" if note else ""), flush=True)


def secrets() -> None:
    for name, why in SECRETS:
        row("OK" if os.environ.get(name, "").strip() else ("INFO" if why.startswith("optional") else "MISSING"),
            f"secret {name}", why)
    for name in VARS:
        val = os.environ.get(name, "").strip()
        shown = "(set)" if name == "VOICE_REF_TEXT" and val else (val or "(not set)")
        row("INFO", f"variable {name} = {shown}")


def instagram() -> None:
    ig = meta_publish.MetaPublisher()
    if not ig.configured():
        row("MISSING", "Instagram", "META_ACCESS_TOKEN and META_IG_USER_ID are both needed")
        return
    try:
        who = ig.validate_credentials()
        row("OK", f"Instagram token reaches @{who.get('username')}", f"login flow {who.get('login_flow', ig.login_flow)}")
    except meta_publish.MetaPublishError as exc:
        row("FAIL", "Instagram token", meta_publish.redact(str(exc))[:200])
        return
    try:
        info = ig._request("GET", ig.ig_user_id, params={"fields": "username,followers_count,media_count"})
        row("OK" if info.get("username") else "INFO", f"Instagram account @{info.get('username')}",
            f"{info.get('followers_count')} followers, {info.get('media_count')} posts")
        ig._request("GET", f"{ig.ig_user_id}/media", params={"fields": "id", "limit": "1"})
        row("OK", "Instagram can read posts", "needed for comments and stats")
    except meta_publish.MetaPublishError as exc:
        row("INFO", "Instagram account details", meta_publish.redact(str(exc))[:160])
    try:
        ig._request("GET", f"{ig.ig_user_id}/content_publishing_limit", params={"fields": "quota_usage,config"})
        row("OK", "Instagram can publish", "content_publishing_limit readable")
    except meta_publish.MetaPublishError as exc:
        row("FAIL", "Instagram publishing permission", meta_publish.redact(str(exc))[:200])
    if ig.login_flow != "instagram_login":
        try:
            dbg = ig._request("GET", "debug_token", params={"input_token": ig._token}).get("data") or {}
            scopes = set(dbg.get("scopes") or [])
            exp = dbg.get("expires_at") or dbg.get("data_access_expires_at")
            import datetime as _dt
            when = "never" if not exp else _dt.datetime.fromtimestamp(int(exp), _dt.timezone.utc).strftime("%Y-%m-%d")
            missing = sorted(NEEDED_SCOPES - scopes) if scopes else []
            row("OK" if not missing else "FAIL", "Instagram token permissions",
                ("missing: " + ", ".join(missing)) if missing else f"all needed permissions; expires {when}")
            if exp and int(exp) - _dt.datetime.now(_dt.timezone.utc).timestamp() < 7 * 86400:
                row("FAIL", "Instagram token expiry", f"expires {when}: make a 60-day token")
        except meta_publish.MetaPublishError:
            row("INFO", "Instagram token details", "expiry not readable with this kind of token; the checks above show it works today")


def huggingface() -> None:
    tok = os.environ.get("HF_TOKEN", "").strip()
    if not tok:
        row("MISSING", "IndicF5 access", "HF_TOKEN not set")
        return
    for f in ("config.json", "README.md"):
        req = urllib.request.Request(f"https://huggingface.co/ai4bharat/IndicF5/resolve/main/{f}", method="HEAD",
                                     headers={"Authorization": f"Bearer {tok}", "User-Agent": "dataaitelugu-setup-check"})
        try:
            with urllib.request.urlopen(req, timeout=30):
                row("OK", "IndicF5 access", "HF_TOKEN can download the gated model")
                return
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                continue
            reason = {401: "token not valid", 403: "access not granted yet: request it on the model page"}.get(exc.code, f"HTTP {exc.code}")
            row("FAIL", "IndicF5 access", reason)
            return
        except Exception as exc:  # noqa: BLE001
            row("FAIL", "IndicF5 access", f"{type(exc).__name__}")
            return
    row("FAIL", "IndicF5 access", "model files not found")


def models() -> None:
    picked: dict[str, list[str]] = {}
    try:
        entries = llm.allowed("text")
    except Exception as exc:  # noqa: BLE001
        row("FAIL", "model list", str(exc)[:160])
        return
    for e in entries:
        picked.setdefault(e["provider"], [])
        if e["model"] not in picked[e["provider"]]:
            picked[e["provider"]].append(e["model"])
    working = 0
    for provider in llm.ENDPOINTS:
        if (provider in llm.KEYLESS and provider not in picked) or (provider not in llm.KEYLESS and not llm._token(provider)):
            continue
        tried = picked.get(provider) or []
        if not tried:
            row("INFO", f"model key {provider}", "set, but no model of it is in the chain")
            continue
        errors = []
        for model in tried[:3]:  # one retired model should not mark the whole key as broken
            try:
                raw = llm._call(provider, model, [{"role": "system", "content": "Reply with JSON only."},
                                                  {"role": "user", "content": 'Return {"ok": 1}'}], 0.0, json_mode=True)
                if raw and raw.strip():
                    row("OK", f"model key {provider}", f"{model} answered")
                    working += 1
                    break
                errors.append(f"{model}: empty reply")
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{model}: " + meta_publish.redact(str(exc))[:120])
        else:
            row("FAIL", f"model key {provider}", " | ".join(errors)[:300])
    if not working:
        row("MISSING", "model keys", "no model answered; the agents cannot write scripts until one key works")


def voice() -> None:
    from engine import tts
    import soundfile as sf
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        ref, text = tts.prepare_reference(Path(tmp))
        if ref is None:
            row("MISSING" if not os.environ.get("VOICE_REF_B64") else "FAIL", "voice clip",
                "VOICE_REF_B64 not set or not a readable audio clip")
            return
        a, sr = sf.read(ref)
        secs = len(a) / sr
        row("OK" if 5 <= secs <= 20 else "FAIL", "voice clip", f"{secs:.1f} s after cleaning (5-20 s works best)")
        row("OK" if text else "INFO", "voice clip words", "VOICE_REF_TEXT set" if text else
            "not set: IndicF5 writes them itself (the Voice check prints them)")


def main() -> int:
    store.config()
    for step in (secrets, instagram, huggingface, models, voice):
        try:
            step()
        except Exception as exc:  # noqa: BLE001 - one broken check never hides the others
            row("FAIL", step.__name__, f"{type(exc).__name__}: {str(exc)[:160]}")
    left = [r for r in ROWS if r[0] in ("MISSING", "FAIL")]
    print(f"\n{len(left)} item(s) need you" if left else "\nEverything is set up.", flush=True)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write("| State | Check | Note |\n|---|---|---|\n")
            fh.writelines(f"| {s} | {w} | {n} |\n" for s, w, n in ROWS)
    out = os.environ.get("SETUP_CHECK_OUT")
    if out:
        Path(out).write_text(json.dumps([{"state": s, "check": w, "note": n} for s, w, n in ROWS], indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
