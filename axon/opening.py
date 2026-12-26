"""Web guest creation within the endpoint's tenant-scoped transaction."""
from datetime import timedelta
from hashlib import sha256
import re
from secrets import compare_digest

from django.conf import settings
from django.core import signing
from django.core.exceptions import PermissionDenied
from django.db import connection
from django.db.models import F
from django.utils import timezone
from django.utils.crypto import salted_hmac

from architecture.profiles.validator import keys, require
from . import workflow
from .core.common import Conflict
from .models import Aftercare, Case, Conversation, Customer, Profile
from .registry import turn_class

SALT = "axon.guest.v1"
MAX_AGE = 86400
DRAFT_WINDOW = timedelta(days=7)


class OpeningSigner(signing.TimestampSigner):
    """Rebuild the original guest token without storing it or renewing its lifetime."""

    def __init__(self, created_at):
        super().__init__(salt=SALT)
        self.created_at = created_at

    def timestamp(self):
        return signing.b62_encode(int(self.created_at.timestamp()))


def binding(tenant, key, cookie):
    # Clients generate 32 fresh random bytes per opening and encode them as lowercase hex.
    require(type(key) is str and re.fullmatch("[0-9a-f]{64}", key), "opening_key")
    if not cookie:
        raise PermissionDenied
    digest = sha256(tenant.pk.bytes + bytes.fromhex(key)).digest()
    # The middleware validates CSRF. Treat the cookie as opaque. A rotated cookie
    # must neither unlock the existing conversation nor create a second one.
    browser = _browser(digest, cookie)
    # A transaction lock also covers the interval before a conversation exists.
    # The unique index and lookup use the entire digest, even for colliding locks.
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s)", [int.from_bytes(digest[:8], "big", signed=True)])
    return digest.hex(), browser


def _browser(digest, cookie):
    return salted_hmac("axon.opening.v1", digest + cookie.encode(), algorithm="sha256").hexdigest()


def start(tenant, data, cookie):
    keyed = "opening_key" in data
    if getattr(settings,"AXON_REQUIRE_BROWSER_BOUND_GUEST",False):
        require(keyed,"opening_key")
    expected = {"profile", "opening_key"} if keyed else {"profile"}
    if keyed and "remember_draft" in data:
        require(type(data["remember_draft"]) is bool, "remember_draft")
        expected.add("remember_draft")
    keys(data, expected, "chats")
    code = data["profile"]
    require(type(code) is str, "profile")
    digest = browser = chat = None
    if keyed:
        digest, browser = binding(tenant, data["opening_key"], cookie)
        chat = Conversation.objects.select_for_update().filter(tenant=tenant, opening_digest=digest).first()

    duplicate = chat is not None
    if duplicate:
        if chat.guest_reset_digest or not compare_digest(browser, chat.opening_browser):
            raise PermissionDenied
        case = Case.objects.get(tenant=tenant, conversation=chat, number=1)
    else:
        profile = Profile.objects.get(tenant=tenant, code=code, active__isnull=False)
        customer = Customer.objects.create(tenant=tenant, name="Веб-гость")
        chat = Conversation.objects.create(tenant=tenant, customer=customer, version=profile.active,
                                           opening_digest=digest, opening_browser=browser)
        # Explicit opt-in at creation only. Neither retries nor later visits
        # can enable or extend the grant, even after a forget request.
        if data.get("remember_draft"):
            chat.draft_access_until = chat.created_at + DRAFT_WINDOW
            chat.save(update_fields=["draft_access_until"])
        config = chat.version.config
        case = Case.objects.create(tenant=tenant, conversation=chat, stage=turn_class(config).initial(config))

    identity = [str(tenant.pk), str(chat.pk)]
    if keyed:
        token = OpeningSigner(chat.created_at).sign_object(identity)
        signing.loads(token, salt=SALT, max_age=MAX_AGE)
        if duplicate and chat.version.profile.code != code:
            raise Conflict("event_collision")
    else:
        token = signing.dumps(identity, salt=SALT)
    return {**workflow.status(chat, case), "token": token, "fields": chat.version.config["profile"]["fields"],
            **({"duplicate": True} if duplicate else {}),
            **({"draft_access_until": chat.draft_access_until} if data.get("remember_draft") else {})}


def guest_session(token, tenant, chat_id, *, recovery=False):
    """Only the draft endpoint can read a lapsed signature, never the chat itself."""
    signed = signing.loads(token, salt=SALT, max_age=DRAFT_WINDOW if recovery else MAX_AGE)
    identity = [str(tenant.pk), str(chat_id)]
    if signed == identity:
        return False
    if signed != [*identity, "resumed"]:
        raise PermissionDenied
    return True


def require_opening_browser(chat,cookie):
    """Original keyed guest session: signed chat token plus the opening's CSRF browser.
    No draft retention is required for this identity check.
    """
    if (not cookie or not chat.opening_digest or not chat.opening_browser
            or not compare_digest(chat.opening_browser,_browser(bytes.fromhex(chat.opening_digest),cookie))):
        raise PermissionDenied


def require_browser(chat, cookie):
    """Require the separate opt-in retention grant for resumed requests."""
    require_opening_browser(chat,cookie)
    if not chat.draft_access_until or not chat.created_at <= timezone.now() < chat.draft_access_until:
        raise PermissionDenied


def single_lineage(chat):
    """An already issued session may follow an amendment, never another enquiry.

    Every non-root case must have a server-recorded origin in this chat with
    a lower number. Strict descent and unique positive numbers imply a single
    finite tree rooted at case #1. The caller holds the conversation lock.
    """
    children = Aftercare.objects.filter(
        tenant_id=chat.tenant_id, state="draft", replacement__isnull=False,
        case__tenant_id=chat.tenant_id, case__conversation=chat,
        replacement__tenant_id=chat.tenant_id, replacement__conversation=chat,
        case__number__lt=F("replacement__number"),
    ).values("replacement_id")
    roots = chat.cases.filter(tenant_id=chat.tenant_id).exclude(pk__in=children)
    return list(roots.values_list("number", flat=True)[:2]) == [1]


def reset_response(chat, data, *, duplicate=False):
    """After a speaker switch the old guest session can only replay its closing notice."""
    from .core.addressing import RESTART
    from .core.common import digest
    if (data.get("action") != "message" or type(data.get("text")) is not str
            or not compare_digest(chat.guest_reset_digest, digest([data.get("event_id"), data.get("text")]))):
        raise PermissionDenied
    return dict(mode="ended", new_chat_required=True, reply=RESTART[chat.reply_language],
                duplicate=duplicate)


def draft_access(tenant, chat_id, data, token, cookie):
    keys(data, ("action", "opening_key"), "draft_access")
    require(data["action"] in ("resume", "forget", "end_session"), "draft_access")
    if not token:
        raise PermissionDenied
    ending = data["action"] == "end_session"
    resumed = guest_session(token, tenant, chat_id, recovery=not ending)
    digest, browser = binding(tenant, data["opening_key"], cookie)
    chat = Conversation.objects.select_for_update().filter(tenant=tenant, pk=chat_id).first()
    if (not chat or not chat.opening_digest or not compare_digest(chat.opening_digest, digest)
            or not compare_digest(chat.opening_browser, browser)):
        raise PermissionDenied
    if ending:
        # No interpretation or draft retention is needed to stop web access.
        if resumed:
            require_browser(chat, cookie)
        if chat.pending_input:
            raise Conflict("interpretation_pending")
        if not chat.guest_reset_digest:
            from .core.common import digest
            chat.guest_reset_digest = digest(["end_session", str(chat.pk)])
            chat.preferred_name = None
            chat.save(update_fields=["guest_reset_digest", "preferred_name"])
        return {"new_chat_required": True}
    if data["action"] == "forget":
        if chat.draft_access_until:
            chat.draft_access_until = None
            chat.save(update_fields=["draft_access_until"])
        return {"remembered": False}
    require_browser(chat, cookie)
    if (chat.guest_reset_digest or chat.mode != "auto" or chat.epoch or chat.pending_input or workflow.closed_at(chat)
            or getattr(chat, "channel_thread", None)
            or list(chat.cases.filter(tenant=tenant).values_list("stage", flat=True))
            not in (["intake"], ["offered"])):
        raise PermissionDenied
    # This response issues no form, customer data, quote, or consent.
    renewed = signing.dumps([str(tenant.pk), str(chat.pk), "resumed"], salt=SALT)
    return {"token": renewed, "draft_access_until": chat.draft_access_until}
