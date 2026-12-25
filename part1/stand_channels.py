"""Telegram channel and model of the MANUAL stand, configured from part1/.env.stand.

`tools.local.cluster()` and `local.load_runtime()` remove every AXON_* variable, so whatever the core must
see is set here, after load_runtime, in this process only:
- TELEGRAM_BOT_TOKEN: a Telegram channel of nomad-lab for this bot (account = bot id), enabled, with
  AXON_CHANNEL_<id>_SECRET (random per run), _TOKEN and _ALLOW_SEND=1; then a poller (telegram_poll) and
  the channel loop (channel_loop) in background threads;
- OPENROUTER_API_KEY (+ optional OPENROUTER_MODEL): AXON_OPENAI_API_KEY, AXON_OPENAI_MODEL and
  AXON_MODEL_ORGS for nomad-lab, and an adapter for the core's dispatch hook openai_provider._post that
  sends the core's own Responses API body to OpenRouter instead of api.openai.com.

Only allowlisted keys are read; values are never printed. Automated checks never read this file: the
browser check (verify_p5) installs in-process fakes instead. Without the file the stand works as before.
"""
import json
import os
import time
import re
import secrets
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

ALLOWED = ("TELEGRAM_BOT_TOKEN", "OPENROUTER_API_KEY", "OPENROUTER_MODEL", "GEMINI_API_KEY", "GEMINI_MODEL", "MODEL_TRACE")
# MODEL_TRACE=1: each model request and answer (never the key) goes to part1/results/model-trace.jsonl
# (git-ignored) to see why the core accepted or refused an answer. Off by default: it holds dialogue text.
TRACE_FILE = Path(__file__).resolve().parent / "results" / "model-trace.jsonl"
TRACE = {"on": False}
DEFAULT_MODEL = "nvidia/nemotron-3.5-super-vl:free"
# Gemini (Google AI Studio key, free tier) is preferred when present. End-to-end on the core's real dialogue
# (26.12.2026): gemini-3.5-flash-lite handled the opening turn every time («Когда планируете заехать?») and handed a
# message with dates over to staff (the core's primary and verification readings disagreed, plus free-tier 503s);
# gemini-3.1-flash-lite and gemini-3-flash-preview were refused on the opening turn; the free OpenRouter models
# failed the schema. A paid model the core was built for is the real fix; free models stay on the stand.
GEMINI_MODEL = "gemini-3.5-flash-lite"
GEMINI_HOST = "generativelanguage.googleapis.com"
OPENROUTER_HOST = "openrouter.ai"
OPENROUTER_PATH = "/api/v1/responses"
SLUG = "nomad-lab"
PROFILE = "hotel"
KEY = re.compile(r"[!-~]{1,512}")  # the core's own check of AXON_OPENAI_API_KEY
MODEL = re.compile(r"[A-Za-z0-9_.:/-]{1,128}")
SECRET = re.compile(r"[A-Za-z0-9_-]{16,256}")  # what the core accepts for a Telegram webhook secret


@dataclass(frozen=True)
class StandSettings:
    token: str | None
    key: str | None
    model: str
    gemini_key: str | None = None
    gemini_model: str = GEMINI_MODEL


def parse_env_text(text: str) -> dict:
    """KEY=VALUE lines; comments, blanks, unknown keys and empty values are ignored."""
    values = {}
    for line in text.lstrip("\ufeff").splitlines():
        name, sep, value = line.partition("=")
        name, value = name.strip(), value.strip()
        if not sep or name.startswith("#") or name not in ALLOWED:
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1].strip()
        if value:
            values[name] = value
    return values


def read_env_file(path: Path) -> dict:
    try:
        return parse_env_text(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except UnicodeDecodeError:
        raise ValueError("файл .env.stand не в кодировке UTF-8") from None


def settings_of(values: dict) -> StandSettings:
    """Validated settings; an error names the key, never the value."""
    from telegram_poll import TOKEN
    token, key = values.get("TELEGRAM_BOT_TOKEN"), values.get("OPENROUTER_API_KEY")
    model = values.get("OPENROUTER_MODEL", DEFAULT_MODEL)
    if token is not None and not TOKEN.fullmatch(token):
        raise ValueError("TELEGRAM_BOT_TOKEN: неверный формат")
    if key is not None and not KEY.fullmatch(key):
        raise ValueError("OPENROUTER_API_KEY: неверный формат")
    if not MODEL.fullmatch(model):
        raise ValueError("OPENROUTER_MODEL: неверный формат")
    if not model.endswith(":free"):
        raise ValueError("OPENROUTER_MODEL: на стенде разрешены только бесплатные модели (окончание :free)")
    gemini_key, gemini_model = values.get("GEMINI_API_KEY"), values.get("GEMINI_MODEL", GEMINI_MODEL)
    if gemini_key is not None and not KEY.fullmatch(gemini_key):
        raise ValueError("GEMINI_API_KEY: неверный формат")
    if not re.fullmatch(r"gemini-[a-z0-9.-]{1,60}", gemini_model):
        raise ValueError("GEMINI_MODEL: неверный формат")
    return StandSettings(token=token, key=key, model=model, gemini_key=gemini_key, gemini_model=gemini_model)


def bot_id(token: str) -> str:
    return token.split(":", 1)[0]


def model_alias(model: str) -> str:
    """The core accepts no '/' in AXON_OPENAI_MODEL; the adapter puts the real id back into the body."""
    return re.sub(r"[^A-Za-z0-9_.:-]", "_", model)[:128]


def channel_env(channel_id, token: str, secret: str) -> dict:
    if not SECRET.fullmatch(secret):
        raise ValueError("secret")
    prefix = f"AXON_CHANNEL_{channel_id.hex.upper()}_"
    return {prefix + "SECRET": secret, prefix + "TOKEN": token, prefix + "ALLOW_SEND": "1"}


def model_env(key: str, model: str, tenant_id) -> dict:
    # axon.workflow.Turn.reserve: AXON_MODEL_ORGS is a comma-separated list of organization ids.
    return {"AXON_OPENAI_API_KEY": key, "AXON_OPENAI_MODEL": model_alias(model), "AXON_MODEL_ORGS": str(tenant_id)}


def make_openrouter_post(model: str, *, exchange: Callable | None = None) -> Callable:
    """The core's _post contract (body bytes, key) -> parsed response, over the core's own _exchange
    (same turn deadline, socket timeouts, response size limit and single reconnect)."""
    from http.client import HTTPSConnection
    from axon.core import openai_provider as api
    send = exchange or api._exchange

    def post(body: bytes, key: str) -> dict:
        payload = json.loads(body.decode("utf-8"), object_pairs_hook=api._unique)
        # The free Nemotron models reason first, and the reasoning spends the core's max_output_tokens: the
        # answer arrives incomplete and the core hands the dialogue over. Without reasoning the structured
        # answer comes in about 2 s (checked 26.12.2026).
        wire = api._json({**payload, "model": model, "reasoning": {"enabled": False}}).encode("utf-8")
        headers = {"Authorization": "Bearer " + key, "Content-Type": "application/json"}
        started = time.monotonic()
        try:
            _, raw = send(HTTPSConnection, OPENROUTER_HOST, OPENROUTER_PATH, headers, wire)
            response = json.loads(raw.decode("utf-8"), object_pairs_hook=api._unique)
        except Exception as exc:
            note_model_call(lambda: {"outcome": "error", "error": type(exc).__name__ + ": " + str(exc)[:160]}, started)
            raise
        note_model_call(lambda: response_summary(response), started)
        if TRACE["on"]:
            trace(payload, response)
        return response
    return post


# The last model call, without any text of the dialogue or the key: why the core accepted or refused it.
LAST_MODEL_CALL: dict = {}


def response_summary(response: dict) -> dict:
    output = response.get("output") if isinstance(response.get("output"), list) else []
    parts = [[c.get("type") for c in x.get("content", [])] for x in output if isinstance(x, dict) and x.get("type") == "message"]
    return {"outcome": response.get("status"), "types": [x.get("type") for x in output if isinstance(x, dict)],
            "parts": parts, "incomplete": response.get("incomplete_details"),
            "error": (response.get("error") or {}).get("message", "")[:160] if isinstance(response.get("error"), dict) else None}


def trace(payload: dict, response: dict) -> None:
    try:
        TRACE_FILE.parent.mkdir(exist_ok=True)
        with TRACE_FILE.open("a", encoding="utf-8") as out:
            out.write(json.dumps({"request": payload, "response": response}, ensure_ascii=False) + "\n")
    except Exception:  # noqa: BLE001 - a trace must never change the call
        pass


def note_model_call(summarize, started: float) -> None:
    """Diagnostics only: an odd response shape or a console that cannot print must never turn a call into a failure."""
    try:
        LAST_MODEL_CALL.clear()
        LAST_MODEL_CALL.update(summarize(), seconds=round(time.monotonic() - started, 1))
        print("Модель:", json.dumps(LAST_MODEL_CALL, ensure_ascii=True), flush=True)
    except Exception:  # noqa: BLE001 - diagnostics must not change the outcome of the call
        pass


def install_openrouter(model: str) -> Callable[[], None]:
    return install_post(make_openrouter_post(model))


def gemini_text(value) -> str:
    """Responses API input (a string or a list of items with text content) as one user text."""
    if isinstance(value, str):
        return value
    texts = []
    for item in value if isinstance(value, list) else []:
        content = item.get("content") if isinstance(item, dict) else None
        if isinstance(content, str):
            texts.append(content)
        elif isinstance(content, list):
            texts += [c.get("text", "") for c in content if isinstance(c, dict) and isinstance(c.get("text"), str)]
    return "\n".join(texts)


def gemini_request(payload: dict, model: str) -> dict:
    """The core's Responses API body as Gemini generateContent: instructions, input, the strict JSON schema, the limit."""
    generation = {"responseMimeType": "application/json", "maxOutputTokens": payload.get("max_output_tokens", 1024),
                  # Temperature 0: the primary and the verification readings must agree, sampling made them differ.
                  "temperature": 0,
                  # Thinking would spend the core's output limit, as with the free OpenRouter models.
                  "thinkingConfig": {"thinkingBudget": 0} if model.startswith("gemini-2.") else {"thinkingLevel": "low"}}
    schema = ((payload.get("text") or {}).get("format") or {}).get("schema")
    if schema is not None:
        generation["responseJsonSchema"] = schema
    wire = {"contents": [{"role": "user", "parts": [{"text": gemini_text(payload.get("input", ""))}]}],
            "generationConfig": generation}
    if payload.get("instructions"):
        wire["systemInstruction"] = {"parts": [{"text": payload["instructions"]}]}
    return wire


def gemini_response(answer: dict) -> dict:
    """Gemini's answer in the Responses shape the core checks (axon.core.openai_provider._answer)."""
    candidates = answer.get("candidates") if isinstance(answer, dict) else None
    first = candidates[0] if isinstance(candidates, list) and candidates and isinstance(candidates[0], dict) else {}
    parts = ((first.get("content") or {}).get("parts")) or []
    text = "".join(p.get("text", "") for p in parts if isinstance(p, dict) and not p.get("thought") and isinstance(p.get("text"), str))
    reason = first.get("finishReason")
    if reason == "MAX_TOKENS":
        return {"status": "incomplete", "error": None, "incomplete_details": {"reason": "max_output_tokens"}, "output": []}
    if reason != "STOP" or not text:
        return {"status": "failed", "error": {"message": f"gemini_{reason or 'empty'}"}, "incomplete_details": None, "output": []}
    usage = answer.get("usageMetadata") or {}
    return {"status": "completed", "error": None, "incomplete_details": None,
            "output": [{"type": "message", "role": "assistant", "status": "completed",
                        "content": [{"type": "output_text", "text": text}]}],
            "usage": {"input_tokens": usage.get("promptTokenCount"), "output_tokens": usage.get("candidatesTokenCount")}}


def make_gemini_post(model: str, *, exchange: Callable | None = None) -> Callable:
    """The core's _post contract over the core's own _exchange, to Gemini generateContent (key in x-goog-api-key)."""
    from http.client import HTTPSConnection
    from axon.core import openai_provider as api
    send = exchange or api._exchange

    def post(body: bytes, key: str) -> dict:
        payload = json.loads(body.decode("utf-8"), object_pairs_hook=api._unique)
        wire = json.dumps(gemini_request(payload, model), ensure_ascii=False).encode("utf-8")
        headers = {"x-goog-api-key": key, "Content-Type": "application/json"}
        started = time.monotonic()
        try:
            _, raw = send(HTTPSConnection, GEMINI_HOST, f"/v1beta/models/{model}:generateContent", headers, wire)
            response = gemini_response(json.loads(raw.decode("utf-8")))
        except Exception as exc:
            note_model_call(lambda: {"outcome": "error", "error": type(exc).__name__ + ": " + str(exc)[:160]}, started)
            raise
        note_model_call(lambda: response_summary(response), started)
        if TRACE["on"]:
            trace(payload, response)
        return response
    return post


def install_post(post: Callable) -> Callable[[], None]:
    from axon.core import openai_provider as api
    original = api._post
    api._post = post

    def restore() -> None:
        api._post = original
    return restore


# Database side (after load_runtime, in the stand process).

def tenant_id(slug: str = SLUG):
    from django.db import transaction
    from axon.channels.http import scope
    with transaction.atomic():
        return scope(slug).pk


def ensure_channel(slug: str, account: str, env_for: Callable, profile: str = PROFILE):
    """The organization's Telegram channel for this bot, enabled, with its credentials set first.

    Created and enabled as the core's channels/toggle endpoints do, with the same audit records,
    on behalf of the organization's first administrator (the stand has no request here)."""
    import os
    from django.db import transaction
    from axon.channels import http as channel_http
    from axon.models import Channel, Membership, Profile
    with transaction.atomic():
        tenant = channel_http.scope(slug)
        actor = Membership.objects.filter(tenant=tenant, role="admin", enabled=True).order_by("pk").first()
        channel = Channel.objects.select_for_update().filter(tenant=tenant, provider="telegram", account=account).first()
        if channel is None:
            channel = Channel.objects.create(tenant=tenant, provider="telegram", account=account, enabled=False,
                                             profile=Profile.objects.get(tenant=tenant, code=profile, active__isnull=False))
            channel_http._audit_settings(actor, channel, "channel.created")
        os.environ.update(env_for(channel.pk))
        if not channel.enabled:
            channel.enabled = True
            channel.save(update_fields=["enabled"])
            channel_http._audit_settings(actor, channel, "channel.enabled")
        return channel.pk


def configure_model(settings: StandSettings, slug: str = SLUG) -> Callable[[], None] | None:
    import os
    if settings.gemini_key:
        os.environ.update(model_env(settings.gemini_key, settings.gemini_model, tenant_id(slug)))
        restore = install_post(make_gemini_post(settings.gemini_model))
        print(f"Модель ассистента: {settings.gemini_model} (Google Gemini)", flush=True)
        return restore
    if not settings.key:
        return None
    os.environ.update(model_env(settings.key, settings.model, tenant_id(slug)))
    restore = install_openrouter(settings.model)
    print(f"Модель ассистента: {settings.model} (OpenRouter)", flush=True)
    return restore


def start_telegram(settings: StandSettings, port: int, slug: str = SLUG, api=None):
    """Channel, credentials, webhook check, poller and loop. Returns the running ChannelRuntime or None."""
    from channel_loop import ChannelRuntime
    from telegram_poll import TelegramApi, TelegramError
    api = api or TelegramApi(settings.token)
    try:
        me = api.get_me()
        if api.get_webhook_info().get("url"):
            api.delete_webhook()
            print("Telegram: у бота был вебхук — снят для опроса, ожидающие сообщения сохранены", flush=True)
    except TelegramError as error:
        print(f"Telegram: бот недоступен ({error.code}), канал не запущен", flush=True)
        return None
    secret = secrets.token_urlsafe(32)
    channel_id = ensure_channel(slug, bot_id(settings.token), lambda pk: channel_env(pk, settings.token, secret))
    runtime = ChannelRuntime(slug, channel_id, api=api, port=port, secret=secret, bot=me.get("username") or "")
    runtime.start()
    print(f"Telegram: бот @{me.get('username', '?')}, канал nomad-lab подключён", flush=True)
    print("Telegram: опрос запущен", flush=True)
    return runtime


def start_manual(env_path: Path, port: int) -> Callable[[], None]:
    """Everything the .env.stand file enables; returns a stop function (also when nothing was started)."""
    try:
        values = read_env_file(env_path)
        if not values:
            print("Каналы: файла part1/.env.stand нет — Telegram и модель выключены", flush=True)
            return lambda: None
        settings = settings_of(values)
    except ValueError as error:
        print(f"Каналы: {error} — Telegram и модель выключены", flush=True)
        return lambda: None
    TRACE["on"] = values.get("MODEL_TRACE") == "1"
    if TRACE["on"]:
        print("Модель: трассировка включена — part1/results/model-trace.jsonl (текст диалогов, не коммитить)", flush=True)
    restore = configure_model(settings)
    if not settings.key and not settings.gemini_key:
        print("Модель ассистента: ключа нет — ассистент передаёт диалоги сотруднику", flush=True)
    runtime = start_telegram(settings, port) if settings.token else None

    def stop() -> None:
        ended = runtime.stop() if runtime else True
        # A loop thread still inside a model turn would send the next call through the restored hook to
        # api.openai.com with the OpenRouter key: the adapter stays until that thread has ended.
        if restore and ended:
            for name in ("AXON_OPENAI_API_KEY", "AXON_MODEL_ORGS"):
                os.environ.pop(name, None)
            restore()
    return stop
