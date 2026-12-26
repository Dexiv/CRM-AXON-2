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
from collections import Counter
from datetime import datetime, timezone
import re
import secrets
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from threading import Lock

ALLOWED = ("TELEGRAM_BOT_TOKEN", "OPENROUTER_API_KEY", "OPENROUTER_MODEL", "GEMINI_API_KEY", "GEMINI_MODEL", "MODEL_TRACE")
# Legacy MODEL_TRACE=1 is now a local opt-in for bounded metadata ONLY. The old
# raw model-trace.jsonl is not opened, appended, migrated or deleted.
TRACE_FILE = Path(__file__).resolve().parent / "results" / "model-diagnostics.jsonl"
TRACE_LIMIT = 256*1024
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


def parse_env_text(text: str, allowed=ALLOWED) -> dict:
    """KEY=VALUE lines; comments, blanks, unknown keys and empty values are ignored."""
    values = {}
    for line in text.lstrip("\ufeff").splitlines():
        name, sep, value = line.partition("=")
        name = name.strip()
        if not sep or name.startswith("#") or name not in allowed:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1].strip()
        if value:
            values[name] = value
    return values


def read_env_file(path: Path, allowed=ALLOWED) -> dict:
    try:
        return parse_env_text(Path(path).read_text(encoding="utf-8"),allowed)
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
            # Even an explicitly enabled legacy adapter must not log raw provider text.
            note_model_call(lambda: {"outcome": "provider_unavailable"}, started)
            raise
        note_model_call(lambda: response_summary(response), started)
        return response
    return post


# Per-process adapter observations, not actual hotel data or network health.
LAST_MODEL_CALL: dict = {}
_METRIC_LOCK=Lock()
_MODEL_COUNTS=Counter()
_MODEL_START=None
_MODEL_COUNTER_MAX=2**31-1
MODEL_OUTCOMES=frozenset(("completed","incomplete","failed","unknown","provider_unavailable",
    "auth","model_not_found","quota","invalid_request","upstream","http_error","budget",
    "unavailable","timeout","transport"))


def response_summary(response: dict) -> dict:
    value=response.get("status")
    status=value if isinstance(value,str) and value in ("completed","incomplete","failed") else "unknown"
    return {"outcome":status}


def reset_model_observations():
    global _MODEL_START
    with _METRIC_LOCK:
        LAST_MODEL_CALL.clear()
        _MODEL_COUNTS.clear()
        _MODEL_START=datetime.now(timezone.utc).isoformat()


def trace(metadata: dict):
    """Bounded optional local file of *only* passed categorical fields.

    Never access the previous raw trace, and never truncate/delete a user's file.
    The lock covers size and append (one stand process).
    """
    try:
        if not TRACE["on"] or os.getenv("AXON_LOCAL")!="1":
            return
        outcome=metadata.get("outcome")
        event={"outcome":outcome if type(outcome) is str and outcome in MODEL_OUTCOMES else "unknown"}
        seconds=metadata.get("seconds")
        event["seconds"]=seconds if type(seconds) in (int,float) and 0<=seconds<=300 else None
        event["at"]=datetime.now(timezone.utc).isoformat()
        line=json.dumps(event,ensure_ascii=True)+"\n"
        with _METRIC_LOCK:
            TRACE_FILE.parent.mkdir(exist_ok=True)
            size=TRACE_FILE.stat().st_size if TRACE_FILE.exists() else 0
            if size+len(line.encode("utf-8"))<=TRACE_LIMIT:
                with TRACE_FILE.open("a",encoding="utf-8",newline="\n") as out:
                    out.write(line)
    except Exception:  # diagnostics must never change the call
        pass


def note_model_call(summarize, started: float) -> None:
    """Count adapter invocations, including rejected-before-wire calls."""
    try:
        candidate=summarize()
        outcome=candidate.get("outcome") if type(candidate) is dict else None
        outcome=outcome if type(outcome) is str and outcome in MODEL_OUTCOMES else "unknown"
        elapsed=time.monotonic()-started
        event={"outcome":outcome,"seconds":round(elapsed,1) if 0<=elapsed<=300 else None,
               "at":datetime.now(timezone.utc).isoformat()}
        with _METRIC_LOCK:
            LAST_MODEL_CALL.clear()
            LAST_MODEL_CALL.update(event)
            _MODEL_COUNTS[outcome]=min(_MODEL_COUNTS[outcome]+1,_MODEL_COUNTER_MAX)
        print("model_call",json.dumps(event,ensure_ascii=True),flush=True)
        trace(event)
    except Exception:  # diagnostics must never change the outcome of the call
        pass


def safe_observation_time(value):
    if type(value) is not str or len(value)>40:
        return None
    try:
        parsed=datetime.fromisoformat(value)
        return parsed.astimezone(timezone.utc).isoformat() if parsed.tzinfo else None
    except (ValueError,OverflowError):
        return None


def model_observations(tenant):
    """Redacted process-local snapshot only for the one configured stand tenant."""
    allowed={s.strip() for s in os.getenv("AXON_MODEL_ORGS","").split(",") if s.strip()}
    if allowed!={str(tenant.pk)} or MODEL_RUNTIME.get("provider") not in ("gemini","openrouter"):
        return None
    with _METRIC_LOCK:
        counts={k:v for k,v in _MODEL_COUNTS.items() if k in MODEL_OUTCOMES and type(v) is int and 0<=v<=_MODEL_COUNTER_MAX}
        raw=LAST_MODEL_CALL
        outcome=raw.get("outcome")
        seconds=raw.get("seconds")
        latest={"outcome":outcome if type(outcome) is str and outcome in MODEL_OUTCOMES else "unknown",
                "seconds":seconds if type(seconds) in (int,float) and 0<=seconds<=300 else None,
                "at":safe_observation_time(raw.get("at"))} if raw else None
        started=safe_observation_time(_MODEL_START)
    budget=MODEL_RUNTIME.get("budget")
    if isinstance(budget,ModelBudget):
        with budget.lock:
            reserved=budget.attempts
    else:
        reserved=None
    return {"scope":"stand_process","started_at":started,"adapter_invocations":sum(counts.values()),
            "outcomes":counts,"last":latest,"reserved_submissions":reserved,
            "counter_saturated":any(v>=_MODEL_COUNTER_MAX for v in counts.values())}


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
                  "thinkingConfig": {"thinkingBudget": 0} if model.startswith("gemini-2.") else {"thinkingLevel": "minimal" if model.startswith("gemini-3.5-flash-lite") or model.startswith("gemini-3.1-flash-lite") else "low"}}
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
        # A finish reason is supplied by an external service. The application
        # needs only a categorical rejection, never arbitrary provider text.
        return {"status": "failed", "error": {"message": "gemini_failed"}, "incomplete_details": None, "output": []}
    usage = answer.get("usageMetadata") or {}
    return {"status": "completed", "error": None, "incomplete_details": None,
            "output": [{"type": "message", "role": "assistant", "status": "completed",
                        "content": [{"type": "output_text", "text": text}]}],
            "usage": {"input_tokens": usage.get("promptTokenCount"), "output_tokens": usage.get("candidatesTokenCount")}}


class GeminiUnavailable(ValueError):
    """Categorical provider failure only; may safely appear in offline diagnostics."""


class ModelBudget:
    """Conservative ceiling on submissions; transport never retries an accepted POST.

    One failed pre-send TCP connection may reconnect, but no POST is repeated. A
    reserved slot is counted even if the network failed before transmission.
    """
    def __init__(self, limit=None):
        if limit is not None and (type(limit) is not int or limit<0):
            raise ValueError("model_request_limit")
        self.limit=limit
        self.attempts=0
        self.lock=Lock()

    def take(self):
        with self.lock:
            if self.limit is not None and self.attempts>=self.limit:
                raise GeminiUnavailable("budget")
            self.attempts+=1


MODEL_RUNTIME={"provider":None,"model":None,"budget":None}


def model_capability(tenant):
    if os.getenv("LAB_NO_INTEGRATIONS")=="1":
        return {"chatMode":"guide-only","provider":"offline","providerName":None}
    allowed={s.strip() for s in os.getenv("AXON_MODEL_ORGS","").split(",")}
    active=bool(os.getenv("AXON_OPENAI_API_KEY") and os.getenv("AXON_OPENAI_MODEL") and str(tenant.pk) in allowed)
    provider=MODEL_RUNTIME.get("provider") if active else None
    if provider not in ("gemini","openrouter"):
        provider=None
    result={"chatMode":"normal","provider":"configured" if active else "unavailable","providerName":provider}
    if provider=="gemini":
        # Historical process observation, not a network probe. No other tenant's data.
        observed=model_observations(tenant)
        last=observed.get("last") if observed else None
        result["providerLastResult"]=last["outcome"] if last else "not_checked"
    return result


def gemini_error(status):
    if status in (401,403):
        return "auth"
    if status==404:
        return "model_not_found"
    if status==429:
        return "quota"
    if status==400:
        return "invalid_request"
    if 500<=status<=599:
        return "upstream"
    return "http_error"


def make_gemini_post(model: str, *, exchange: Callable | None = None, budget=None) -> Callable:
    """Core dispatch over official Gemini generateContent. No key/logs in provider URLs."""
    from http.client import HTTPSConnection
    from axon.core import openai_provider as api
    send = exchange or api._exchange
    budget=budget if budget is not None else ModelBudget()
    fuse={"code":None,"until":0.0}
    fuse_lock=Lock()

    def post(body: bytes, key: str) -> dict:
        payload = json.loads(body.decode("utf-8"), object_pairs_hook=api._unique)
        wire = json.dumps(gemini_request(payload, model), ensure_ascii=False).encode("utf-8")
        headers = {"x-goog-api-key": key, "Content-Type": "application/json"}
        started=time.monotonic()
        try:
            with fuse_lock:
                if fuse["code"] and time.monotonic()<fuse["until"]:
                    raise GeminiUnavailable(fuse["code"])
                fuse["code"]=None
            budget.take()
            if exchange is None:
                status, raw=send(HTTPSConnection,GEMINI_HOST,f"/v1beta/models/{model}:generateContent",
                                 headers,wire,read_error=True)
            else:
                status, raw=send(HTTPSConnection,GEMINI_HOST,f"/v1beta/models/{model}:generateContent",headers,wire)
            if type(status) is not int or status!=200:
                code=gemini_error(status) if type(status) is int else "http_error"
                if code in ("auth","model_not_found","quota"):
                    with fuse_lock:
                        fuse.update(code=code,until=float("inf") if code!="quota" else time.monotonic()+60)
                raise GeminiUnavailable(code)
            response=gemini_response(json.loads(raw.decode("utf-8"),object_pairs_hook=api._unique))
        except GeminiUnavailable as exc:
            # exc is generated only locally above; never stringify arbitrary provider errors.
            code=exc.args[0] if exc.args and exc.args[0] in ("auth","model_not_found","quota","invalid_request","upstream","http_error","budget") else "unavailable"
            note_model_call(lambda:{"outcome":code},started)
            raise GeminiUnavailable(code) from None
        except Exception as exc:
            from axon.core import deadline
            code="timeout" if isinstance(exc,(TimeoutError,deadline.TurnExpired,api.TransportTimeout)) else "transport"
            note_model_call(lambda:{"outcome":code},started)
            # Preserve core's safe before-send distinction, never raw exception text.
            if isinstance(exc,(deadline.CapacityError,deadline.NotSent,deadline.ExpiredBeforeSend,deadline.TurnExpired)):
                raise
            if code=="timeout":
                raise api.TransportTimeout("provider_unavailable") from None
            raise GeminiUnavailable(code) from None
        note_model_call(lambda:response_summary(response),started)
        # Deliberately no raw dialogue tracing in Gemini path, even if an obsolete
        # MODEL_TRACE setting exists. Public text is minimized by core packet policy.
        return response
    post.budget=budget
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


def configure_model(settings: StandSettings, slug: str = SLUG, *, max_model_requests=None) -> Callable[[], None] | None:
    import os
    if settings.gemini_key:
        os.environ.update(model_env(settings.gemini_key, settings.gemini_model, tenant_id(slug)))
        budget=ModelBudget(max_model_requests)
        restore = install_post(make_gemini_post(settings.gemini_model,budget=budget))
        MODEL_RUNTIME.update(provider="gemini",model=settings.gemini_model,budget=budget)
        reset_model_observations()
        print("Модель ассистента: Google Gemini настроена", flush=True)
        return restore
    if not settings.key:
        return None
    os.environ.update(model_env(settings.key, settings.model, tenant_id(slug)))
    restore = install_openrouter(settings.model)
    MODEL_RUNTIME.update(provider="openrouter",model=settings.model,budget=None)
    reset_model_observations()
    print("Модель ассистента: OpenRouter настроена", flush=True)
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
    print("Telegram: бот подключён", flush=True)
    print("Telegram: опрос запущен", flush=True)
    return runtime


def start_manual(env_path: Path, port: int, *, web_only=False, max_model_requests=None) -> Callable[[], None]:
    """Everything the .env.stand file enables; returns a stop function (also when nothing was started)."""
    TRACE["on"]=False
    previous_web=os.environ.get("LAB_WEB_ONLY")
    if web_only:
        os.environ["LAB_WEB_ONLY"]="1"
    def restore_web():
        if web_only:
            if previous_web is None:
                os.environ.pop("LAB_WEB_ONLY",None)
            else:
                os.environ["LAB_WEB_ONLY"]=previous_web
    try:
        values = read_env_file(env_path,("GEMINI_API_KEY","GEMINI_MODEL") if web_only else ALLOWED)
        if not values:
            print("Каналы: файла part1/.env.stand нет — Telegram и модель выключены", flush=True)
            return restore_web
        settings = settings_of(values)
    except ValueError as error:
        print(f"Каналы: {error} — Telegram и модель выключены", flush=True)
        return restore_web
    TRACE["on"] = not web_only and values.get("MODEL_TRACE") == "1" and os.getenv("AXON_LOCAL")=="1"
    if TRACE["on"]:
        print("Модель: локальная диагностика включена — part1/results/model-diagnostics.jsonl (только метаданные)", flush=True)
    restore = configure_model(settings,max_model_requests=max_model_requests)
    if not settings.key and not settings.gemini_key:
        print("Модель ассистента: ключа нет — ассистент передаёт диалоги сотруднику", flush=True)
    runtime = start_telegram(settings, port) if settings.token and not web_only else None

    def stop() -> None:
        restore_web()
        ended = runtime.stop() if runtime else True
        if ended:
            TRACE["on"]=False
        # A loop thread still inside a model turn would send the next call through the restored hook to
        # api.openai.com with the OpenRouter key: the adapter stays until that thread has ended.
        if restore and ended:
            TRACE["on"]=False
            MODEL_RUNTIME.update(provider=None,model=None,budget=None)
            reset_model_observations()
            for name in ("AXON_OPENAI_API_KEY", "AXON_OPENAI_MODEL", "AXON_MODEL_ORGS"):
                os.environ.pop(name, None)
            restore()
    return stop
