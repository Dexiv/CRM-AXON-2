"""Checks of package A of the channels plan: Telegram polling, the greeting, the channel loop, «Диалоги» API,
takeover and «Оформить заявку из диалога». No network: Telegram (getUpdates, sendMessage) and the model
(the core's openai_provider._post) are replaced in-process by fakes; the real part1/.env.stand is never read.

The poller forwards each fake update to the stand's own webhook (hooks/<slug>/<channel>) with the secret
header, so the core's verification and deduplication are exercised; the channel loop runs the core's
process_one / deliver_one and the part 1 greeting in a background thread of the stand process.

Called from verify.verify after verify_p4.run_p4 (and alone with PART1_VERIFY_ONLY=p5).
"""
import json
import os
import secrets
import threading
import time
from uuid import UUID, uuid4

from verify_flows import guest_post, relogin
from verify_p5_ui import run_ui

SLUG = "nomad-lab"
BOT = "7000000001"
GUEST_A, GUEST_B = 555000111222, 555000333444
GUEST_TEXT = "Хочу номер на двоих с 5 по 8 января"
NEW_GREETING = "Привет! Я ИИ-ассистент {организация}. Напишите даты поездки, и я посчитаю стоимость."


class FakeTelegram:
    """getMe, getWebhookInfo and getUpdates of a bot, fed by the check."""

    def __init__(self, bot=BOT):
        self.updates, self.lock, self.next_id, self.bot = [], threading.Lock(), 1, bot

    def push(self, user, message_id, text):
        with self.lock:
            self.updates.append({"update_id": self.next_id, "message": {
                "message_id": message_id, "date": int(time.time()), "text": text,
                "from": {"id": user, "is_bot": False, "first_name": "Синтетический"},
                "chat": {"id": user, "type": "private"}}})
            self.next_id += 1

    def get_me(self):
        return {"id": int(self.bot), "is_bot": True, "username": "nomad_stub_bot"}

    def get_webhook_info(self):
        return {"url": ""}

    def delete_webhook(self):
        raise AssertionError("no webhook is set")

    def get_updates(self, offset, timeout):
        time.sleep(0.2)
        with self.lock:
            return [u for u in self.updates if u["update_id"] >= offset]


class FakeSend:
    """The core's transport.send: records the text and the recipient, answers a provider message id."""

    def __init__(self):
        self.calls, self.lock = [], threading.Lock()

    def __call__(self, *, provider, account, token, version, recipient, text):
        with self.lock:
            self.calls.append({"provider": provider, "account": account, "recipient": recipient, "text": text})
            return str(1000 + len(self.calls))

    def texts(self):
        with self.lock:
            return [c["text"] for c in self.calls]


def fake_model():
    """The core's Responses API hook: a schema-shaped answer asking for the first missing field."""
    calls = []

    def post(body, key):
        payload = json.loads(body)
        schema = payload["text"]["format"]["schema"]
        props = schema["properties"]
        answer = {}
        for name in schema["required"]:
            spec = props[name]
            if name == "intent":
                options = spec["enum"]
                answer[name] = "clarify" if "clarify" in options else options[0]
            elif name == "changes":
                answer[name] = []
            elif "enum" in spec:
                options = [o for o in spec["enum"] if o] or spec["enum"]
                answer[name] = options[0]
            else:
                answer[name] = ""
        calls.append(answer)
        if post.delay:
            time.sleep(post.delay)  # package B: lets the check see «Ассистент готовит ответ…»
        return {"status": "completed", "usage": {"input_tokens": 10, "output_tokens": 5}, "output": [
            {"type": "message", "role": "assistant", "status": "completed",
             "content": [{"type": "output_text", "text": json.dumps(answer)}]}]}
    post.calls, post.delay = calls, 0
    return post


def wait_for(probe, what, seconds=25):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        value = probe()
        if value:
            return value
        time.sleep(0.3)
    raise AssertionError("timeout: " + what)


def get(s, path, status=200, base=None):
    response = s.page.request.get((base or s.api_url) + path)
    assert response.status == status, (path, response.status, response.text())
    return response.json()


def csrf(s):
    return next(c["value"] for c in s.page.context.cookies() if c["name"] == "axon_part1_csrf")


def post(s, path, body, status=200, base=None):
    response = s.page.request.post((base or s.api_url) + path, data=body, headers={"X-CSRFToken": csrf(s)})
    assert response.status == status, (path, response.status, response.text())
    return response.json()


class Environment:
    """Credentials, model settings and fakes of this check; everything is restored afterwards."""

    def __init__(self, s, channel_id, tenant_id):
        from axon.channels import transport
        from axon.core import openai_provider
        self.transport, self.provider = transport, openai_provider
        self.secret = secrets.token_urlsafe(32)
        prefix = f"AXON_CHANNEL_{channel_id.hex.upper()}_"
        self.env = {prefix + "SECRET": self.secret, prefix + "TOKEN": f"{BOT}:stub_token_never_sent",
                    prefix + "ALLOW_SEND": "1", "AXON_OPENAI_API_KEY": "stub-only", "AXON_OPENAI_MODEL": "stub-model",
                    "AXON_MODEL_ORGS": str(tenant_id)}
        self.saved = {k: os.environ.get(k) for k in self.env}
        self.originals = (transport.send, openai_provider._post)
        self.send, self.model, self.telegram = FakeSend(), fake_model(), FakeTelegram()

    def __enter__(self):
        os.environ.update(self.env)
        self.transport.send, self.provider._post = self.send, self.model
        return self

    def __exit__(self, *exc):
        self.transport.send, self.provider._post = self.originals
        for key, value in self.saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def telegram_channel(s):
    created = post(s, "channels", {"provider": "telegram", "account": BOT, "profile": "hotel"})
    return UUID(str(created["id"]))


def conversation_of(s, digits):
    rows = get(s, "part1/inbox")["conversations"]
    return next((c for c in rows if c["channel"] == "telegram" and c["display_name"].endswith(digits)), None)


def history(s, chat_id, base=None):
    return get(s, f"part1/inbox/{chat_id}", base=base)


def check_greeting(s, env, organization):
    env.telegram.push(GUEST_A, 1, "/start")
    chat = wait_for(lambda: conversation_of(s, "1222"), "a Telegram conversation in the inbox")
    assert chat["display_name"] == "Гость Telegram …1222" and chat["mode"] == "auto", chat
    greeting = ("Здравствуйте! Я ИИ-ассистент " + organization +
                ". Помогу подобрать номер и рассчитать стоимость. Чем могу помочь?")
    shown = wait_for(lambda: [m for m in history(s, chat["chat_id"])["messages"] if m["delivery"] == "sent"],
                     "the greeting sent")
    assert [(m["author"], m["body"], m["greeting"]) for m in shown] == [("assistant", greeting, True)], shown
    messages = history(s, chat["chat_id"])["messages"]
    assert [m["author"] for m in messages] == ["client", "assistant"] and messages[0]["body"] == "/start", messages
    assert env.send.calls[0] == {"provider": "telegram", "account": BOT, "recipient": str(GUEST_A), "text": greeting}
    assert not env.model.calls, "the greeting must not call the model"
    # Telegram may deliver the same message again: the core's deduplication keeps one greeting.
    env.telegram.push(GUEST_A, 1, "/start")
    time.sleep(2)
    assert len(env.send.calls) == 1 and len(history(s, chat["chat_id"])["messages"]) == 2
    listed = conversation_of(s, "1222")
    assert listed["preview"] == greeting and listed["last_author"] == "assistant", listed
    return chat["chat_id"]


def check_assistant_reply(s, env, chat_id):
    env.telegram.push(GUEST_A, 2, GUEST_TEXT)
    def replied():
        rows = history(s, chat_id)["messages"]
        return [m for m in rows if m["author"] == "assistant" and not m["greeting"] and m["delivery"] == "sent"]
    reply = wait_for(replied, "the assistant's reply sent")[0]
    assert env.model.calls and reply["body"] in env.send.texts(), (env.model.calls, reply)
    rows = history(s, chat_id)["messages"]
    assert GUEST_TEXT in [m["body"] for m in rows if m["author"] == "client"], rows
    assert history(s, chat_id)["mode"] == "auto"


def check_closed(s, chat_id, case_id, channel_id):
    """Who must not see or act: the employee, the other organization's administrator, a guest token."""
    relogin(s, "employee_b")
    assert all(c["chat_id"] != chat_id for c in get(s, "part1/inbox")["conversations"])
    get(s, f"part1/inbox/{chat_id}", 404)
    post(s, f"part1/inbox/{chat_id}/takeover", {"event_id": str(uuid4())}, 403)
    get(s, f"part1/intake/{case_id}/dialogue", 404)
    post(s, f"part1/intake/{case_id}/dialogue", {"facts": {}, "event_id": str(uuid4())}, 404)
    get(s, f"part1/channels/{channel_id}/greeting", 403)
    get(s, f"part1/channels/{channel_id}/runtime", 403)
    relogin(s, "admin2")
    steppe = s.base + "/api/steppe-hostel/"
    get(s, "part1/inbox", 403)
    get(s, f"part1/inbox/{chat_id}", 404, base=steppe)
    post(s, f"part1/inbox/{chat_id}/takeover", {"event_id": str(uuid4())}, 404, base=steppe)
    get(s, f"part1/intake/{case_id}/dialogue", 404, base=steppe)
    get(s, f"part1/channels/{channel_id}/greeting", 404, base=steppe)
    relogin(s, "demo")
    guest = s.post("chats", {"profile": "hotel"}).json()
    token = {"X-Chat-Token": guest["token"]}
    for path in ("part1/inbox", f"part1/inbox/{chat_id}", f"part1/channels/{channel_id}/greeting"):
        assert s.page.request.get(s.api_url + path, headers=token).status == 403, path


def check_takeover_and_reply(s, env, chat_id, case_id):
    early = post(s, f"part1/intake/{case_id}/dialogue", {"facts": {}, "event_id": str(uuid4())}, 409)
    assert early["error"] == "assistant_leads" and early["detail"], early
    event = str(uuid4())
    taken = post(s, f"part1/inbox/{chat_id}/takeover", {"event_id": event})
    assert taken["mode"] == "human" and taken["duplicate"] is False, taken
    assert post(s, f"part1/inbox/{chat_id}/takeover", {"event_id": event})["duplicate"] is True
    again = post(s, f"part1/inbox/{chat_id}/takeover", {"event_id": str(uuid4())}, 409)
    assert again["error"] == "already_transferred", again
    state = history(s, chat_id)
    assert state["can_reply"] and not state["can_takeover"] and state["owner_name"] == "demo", state
    text = "Здравствуйте! Это администратор, уточню ранний заезд."
    post(s, f"chats/{chat_id}", {"action": "reply", "event_id": str(uuid4()), "text": text, "case_id": case_id})
    wait_for(lambda: [m for m in history(s, chat_id)["messages"]
                      if m["author"] == "employee" and m["delivery"] == "sent" and m["author_name"] == "demo"],
             "the administrator's reply sent")
    assert env.send.calls[-1]["text"] == text and env.send.calls[-1]["recipient"] == str(GUEST_A)


def check_request(s, chat_id, case_id):
    form = get(s, f"part1/intake/{case_id}/dialogue")
    assert form["allowed"] and form["case_number"] == 1 and not form["staff_record"]["staff"], form
    ids = {f["id"] for f in form["fields"]}
    facts = {**form["facts"], **({"adults": 2} if "adults" in ids else {})}
    event = str(uuid4())
    body = {"facts": facts, "comment": "Из диалога в Telegram", "event_id": event}
    made = post(s, f"part1/intake/{case_id}/dialogue", body)
    assert made["staff"] and made["source"] == "channel" and made["chat_id"] == chat_id, made
    assert post(s, f"part1/intake/{case_id}/dialogue", body)["duplicate"] is True
    second = post(s, f"part1/intake/{case_id}/dialogue", {**body, "event_id": str(uuid4())}, 409)
    assert second["error"] == "already_staff_intake" and second["detail"], second
    system = [m["body"] for m in history(s, chat_id)["messages"] if m["author"] == "system"]
    assert system.count("Создана заявка №1") == 1, system
    assert get(s, f"part1/intake/{case_id}")["staff"] is True
    bad = post(s, f"part1/intake/{case_id}/dialogue", {"facts": {"unknown": 1}, "event_id": str(uuid4())}, 409)
    assert bad["error"] == "already_staff_intake", bad
    listed = next(c for c in get(s, "part1/inbox?filter=mine")["conversations"] if c["chat_id"] == chat_id)
    assert listed["mode"] == "human" and listed["cases"][0]["request"] is True, listed
    assert listed["preview"] == "Создана заявка №1" and listed["channel"] == "telegram", listed
    assert all(c["chat_id"] != chat_id for c in get(s, "part1/inbox?filter=assistant")["conversations"])


def check_greeting_setting(s, env, channel_id, organization):
    path = f"part1/channels/{channel_id}/greeting"
    assert get(s, path)["default"] is True
    changed = post(s, path, {"text": NEW_GREETING})
    assert changed["default"] is False and changed["preview"].startswith("Привет! Я ИИ-ассистент " + organization), changed
    assert post(s, path, {"text": NEW_GREETING}, 409)["error"] == "greeting_unchanged"
    post(s, path, {"text": "   "}, 400)
    env.telegram.push(GUEST_B, 1, "/start")
    expected = NEW_GREETING.replace("{организация}", organization)
    wait_for(lambda: expected in env.send.texts(), "the changed greeting sent to the second guest")
    chat = wait_for(lambda: conversation_of(s, "3444"), "the second guest's conversation")
    assert chat["mode"] == "auto" and chat["openable"], chat


def check_runtime(s, env, channel_id):
    response = s.page.request.get(s.api_url + f"part1/channels/{channel_id}/runtime")
    state = response.json()
    assert state["running"] and state["telegram"]["forwarded"] >= 4 and state["loop"]["greetings"] == 2, state
    assert state["telegram"]["bot"] == "nomad_stub_bot" and state["model"]["enabled"], state
    assert env.secret not in response.text() and "stub_token_never_sent" not in response.text()


def check_web_entry(s):
    chat = s.post("chats", {"profile": "hotel"}).json()
    row = next(c for c in get(s, "part1/inbox?limit=50")["conversations"] if c["chat_id"] == chat["id"])
    assert row["channel"] == "web" and row["display_name"] == "Веб-гость", row


def in_thread(function, *args):
    """Django refuses the ORM in the thread that runs Playwright's event loop: run setup code beside it."""
    from django.db import connection
    result = {}

    def target():
        try:
            result["value"] = function(*args)
        except Exception as error:  # noqa: BLE001  re-raised in the caller
            result["error"] = error
        finally:
            connection.close()
    worker = threading.Thread(target=target)
    worker.start()
    worker.join(60)
    if "error" in result:
        raise result["error"]
    return result["value"]


def check_manual_setup(s, env):
    """The manual stand's own setup with fakes: channel created and enabled for the bot, model adapter installed."""
    from stand_channels import DEFAULT_MODEL, StandSettings, configure_model, model_alias, start_telegram
    other = "7000000002"
    settings = StandSettings(token=f"{other}:stub_manual_token_never_sent", key=None, model=DEFAULT_MODEL)
    runtime = in_thread(start_telegram, settings, int(s.base.rsplit(":", 1)[1]), SLUG, FakeTelegram(other))
    try:
        row = next(c for c in get(s, "channels")["channels"] if c["account"] == other)
        assert row["enabled"] and row["verification_configured"] and row["token_configured"], row
        assert get(s, f"part1/channels/{row['id']}/runtime")["running"] is True
    finally:
        runtime.stop()
        for key in [k for k in os.environ if k.startswith(f"AXON_CHANNEL_{UUID(row['id']).hex.upper()}_")]:
            del os.environ[key]
    restore = in_thread(configure_model, StandSettings(token=None, key="stub-key-never-sent", model=DEFAULT_MODEL), SLUG)
    try:
        assert os.environ["AXON_OPENAI_MODEL"] == model_alias(DEFAULT_MODEL) and env.provider._post is not env.model
    finally:
        restore()
        os.environ.update(env.env)
    assert env.provider._post is env.model


def run_p5(s):
    from channel_loop import ChannelRuntime
    relogin(s, "demo")
    organization = get(s, "part1/me")["organization"]
    channel_id = telegram_channel(s)
    tenant_id = s.owner_sql(f"SELECT id FROM axon_organization WHERE slug = '{SLUG}'")[0][0]
    port = int(s.base.rsplit(":", 1)[1])
    with Environment(s, channel_id, tenant_id) as env:
        assert post(s, f"channels/{channel_id}", {"enabled": True})["enabled"] is True
        runtime = ChannelRuntime(SLUG, channel_id, api=env.telegram, port=port, secret=env.secret,
                                 bot="nomad_stub_bot", poll_seconds=1, idle=0.2)
        runtime.start()
        try:
            chat_id = check_greeting(s, env, organization)
            check_assistant_reply(s, env, chat_id)
            case_id = history(s, chat_id)["cases"][0]["id"]
            check_closed(s, chat_id, case_id, channel_id)
            check_takeover_and_reply(s, env, chat_id, case_id)
            check_request(s, chat_id, case_id)
            check_greeting_setting(s, env, channel_id, organization)
            check_runtime(s, env, channel_id)
            check_web_entry(s)
            check_manual_setup(s, env)
            # Package B: the staff UI («Диалоги», the Telegram block of «Каналы») over the same fakes.
            run_ui(s, env, organization)
        finally:
            runtime.stop()
    print("PASS p5: Telegram polling into the core's webhook (secret, dedup), /start greeting without a model call "
          "in history and sent, assistant reply through the channel loop (stub model), «Диалоги» list and history, "
          "takeover (idempotent, admin only) and the administrator's reply delivered, request from the dialogue with "
          "«Создана заявка №1», greeting setting, runtime status without secrets, employee_b/admin2/guest refused; UI: «Диалоги» live list and thread, labels, delivery, takeover, reply, "
          "request from the dialogue, «Открыть карточку», keyboard/Escape/widths, greeting editor and runtime in «Каналы»",
          flush=True)
