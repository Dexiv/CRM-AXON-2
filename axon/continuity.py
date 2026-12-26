"""Staff service observations and guest-owned presets. Neither proves identity."""
from datetime import timedelta

from django.conf import settings
from django.core import signing
from django.core.exceptions import PermissionDenied
from django.utils import timezone

from architecture.profiles.validator import keys, require
from . import aftercare_state, http_security, opening, workflow
from .confirmations import LockedCase, reviewer
from .core.common import Conflict, digest
from .models import Audit, Case, Conversation, Message, Outbox
from .registry import turn_class
from .views import RateLimited, endpoint

TOPIC = "service.observed"


def policy(chat):
    return chat.version.config.get("assistant", {}).get("continuity", {})


def options(chat):
    config = policy(chat)
    enabled = []
    if config.get("states"):
        enabled.append("service")
    if config.get("preferences"):
        enabled.append("again")
    if len(enabled)==2:
        enabled.append("both")
    return enabled


def latest(chat, case):
    return Outbox.objects.filter(tenant=chat.tenant, conversation=chat, topic=TOPIC,
                                 payload__case=str(case.pk)).order_by("-payload__revision").first()


def confirmation(locked):
    if not locked.request or any(aftercare_state.restrictions(locked.case)):
        return None
    if any(o.state in ("unknown", "pending") for o in locked.ops):
        return None
    valid = [o for o in locked.confirmations if o.state=="succeeded" and o.receipt
             and o.offer_id==locked.request.offer_id]
    return valid[0] if len(valid)==1 else None


def current(chat, case):
    """Expired, revoked, disputed and never observed all mean unverified."""
    row = latest(chat,case)
    if not row:
        return None
    item = row.payload
    rule = policy(chat).get("states",{}).get(item["state"])
    if (not rule or not timedelta(0) <= timezone.now()-row.created_at < timedelta(minutes=rule["minutes"])
            or item["version"]!=str(chat.version_id)):
        return None
    op = confirmation(LockedCase(chat.tenant,case.pk))
    if op and str(op.pk)==item["confirmation"]:
        return row
    return None


@endpoint("GET","POST")
def observe(request, data, tenant, case_id):
    actor = reviewer(request, tenant)
    locked = LockedCase(tenant,case_id,actor.pk)
    chat,case = locked.chat,locked.case
    if locked.actor.user_id!=request.user.pk:
        raise PermissionDenied
    states = policy(chat).get("states")
    require(states and turn_class(chat.version.config).priced,"continuity")
    previous = latest(chat, case)
    revision = previous.payload["revision"] if previous else 0
    last = previous.payload["state"] if previous else None
    if request.method=="GET":
        return dict(revision=revision,last=last,current=bool(current(chat,case)))
    keys(data,{"event_id","expected_revision","state","confirmation_id"},"observation")
    event = workflow.canonical_id(data["event_id"])
    workflow.guard_input_event(chat,event)
    state = data["state"]
    require(type(data["expected_revision"]) is int and
            (state is None or type(state) is str and state in states),"observation")
    key = f"{chat.pk}/{event}"
    signature = digest([TOPIC,str(actor.pk),str(case.pk),data])
    prior = Outbox.objects.filter(tenant=tenant,event_key=key).first()
    if prior:
        if prior.topic!=TOPIC or prior.payload.get("digest")!=signature:
            raise Conflict("event_collision")
        return dict(duplicate=True,applied_revision=prior.payload["revision"])
    if Message.objects.filter(tenant=tenant,conversation=chat,event_id=event+"/client").exists():
        raise Conflict("event_collision")
    if data["expected_revision"]!=revision:
        raise Conflict("stale_revision")
    if state is None:
        require(last and data["confirmation_id"] is None,"revoke")
    else:
        op = confirmation(locked)
        if not op or str(op.pk)!=data["confirmation_id"]:
            raise Conflict("confirmation_required")
        if (last or "start") not in states[state]["from"]:
            raise Conflict("transition")
        if op.offer.evidence["source"]=="fixture" and not (settings.LOCAL and settings.AXON_FIXTURES):
            raise PermissionDenied
    payload = dict(case=str(case.pk),version=str(chat.version_id),state=state,
                   revision=revision+1,confirmation=data["confirmation_id"],digest=signature,event=event)
    Audit.objects.create(tenant=tenant,actor=actor,topic=TOPIC,payload=payload)
    Outbox.objects.create(tenant=tenant,conversation=chat,epoch=chat.epoch,
                          topic=TOPIC,event_key=key,payload=payload)
    return dict(duplicate=False,applied_revision=revision+1)


def preference_values(chat, case):
    turn = turn_class(chat.version.config)(chat,None,case=case)
    allowed = set(policy(chat).get("preferences",())) - turn.private_inputs() - turn.hidden
    return {f["id"]:case.fields[f["id"]] for f in turn.profile["fields"]
            if f["id"] in allowed and f["type"]=="choice" and case.fields.get(f["id"]) in f["values"]}


@endpoint("POST")
def preference(request, data, tenant, chat_id):
    # Only a signed suggestion of public choices. Never an identifier, retrieval
    # key, published offer, proof of payment, or right to read the source case.
    http_security.guest_write(request)
    token = request.headers.get("X-Chat-Token")
    if not token or signing.loads(token,salt=opening.SALT,max_age=opening.MAX_AGE)!=[str(tenant.pk),str(chat_id)]:
        raise PermissionDenied
    chat = Conversation.objects.select_for_update().get(tenant=tenant,pk=chat_id)
    if getattr(settings,"AXON_REQUIRE_BROWSER_BOUND_GUEST",False):
        opening.require_opening_browser(chat,request.COOKIES.get(settings.CSRF_COOKIE_NAME))
    http_security.guest_write(request,chat.pk)
    if chat.guest_reset_digest:
        raise PermissionDenied
    if chat.mode!="auto" or chat.pending_input or getattr(chat,"channel_thread",None):
        raise Conflict("unavailable")
    cfg=policy(chat)
    require(cfg.get("preferences") and turn_class(chat.version.config).priced,"continuity")
    action=data.get("action")
    require(action in ("save","apply"),"preference")
    keys(data,{"action","case_id","fields"} | ({"preset","event_id"} if action=="apply" else set()),"preference")
    case=Case.objects.select_for_update().get(tenant=tenant,conversation=chat,
                                              pk=workflow.canonical_id(data["case_id"]))
    fields=data["fields"]
    require(type(fields) is dict and fields and fields.keys() <= set(cfg["preferences"])
            and all(type(v) is str for v in fields.values()),"fields")
    salt=f"axon.preference.v1/{tenant.pk}/{chat.version_id}"
    if action=="save":
        if not LockedCase(tenant,case.pk).request or any(aftercare_state.restrictions(case)):
            raise Conflict("request_required")
        known=preference_values(chat,case)
        require(all(known.get(k)==v for k,v in fields.items()),"choice")
        return dict(preset=signing.dumps(fields,salt=salt),fields=fields,days=cfg["days"])
    ticket=data["preset"]
    if not isinstance(ticket,str) or len(ticket)>4096:
        raise PermissionDenied
    try:
        restored=signing.loads(ticket,salt=salt,max_age=cfg["days"]*86400)
    except (ValueError,OverflowError):
        raise PermissionDenied from None
    if restored!=fields:
        raise PermissionDenied
    event=workflow.canonical_id(data["event_id"])
    key=f"{chat.pk}/{event}"
    signature=digest(["apply",str(case.pk),fields])
    applied=Outbox.objects.filter(tenant=tenant,conversation=chat,event_key=key).first()
    if applied:
        if not Audit.objects.filter(tenant=tenant,topic="preference.applied",
                                    payload__case=str(case.pk),payload__event=event,
                                    payload__signature=signature).exists():
            raise Conflict("event_collision")
        return dict(duplicate=True,case_id=case.pk)
    if (case.revision or case.fields or aftercare_state.origin(case)
            or Message.objects.filter(tenant=tenant,conversation=chat,case_number=case.number).exists()):
        raise Conflict("empty_case_required")
    cmd=dict(action="quote",case_id=str(case.pk),event_id=event,fields=fields)
    result=turn_class(chat.version.config)(chat,None,cmd,case=case).run()
    Audit.objects.create(tenant=tenant,topic="preference.applied",
                         payload=dict(event=event,case=str(case.pk),fields=sorted(fields),signature=signature))
    return result


def answer(chat,case,kind,lang,*,single=False):
    """Render only after resolving an authorized case under the chat lock."""
    source=dict(kind=kind,case=str(case.pk),version=str(chat.version_id))
    parts=[]
    n=case.number
    if kind in ("service","both"):
        ref = {
            "ru": "вашей заявке" if single else f"заявке №{n}",
            "en": "your request" if single else f"request #{n}",
            "ky": "өтүнмөңүздүн" if single else f"№{n} өтүнмөнүн",
        }[lang]
        row=current(chat,case)
        if row:
            rule=policy(chat)["states"][row.payload["state"]]
            label=rule["labels"][lang]
            source["observation"]=row.payload["revision"]
            parts.append({"ru":f"По {ref} сотрудник отметил статус «{label}».",
                          "en":f"Our team marked {ref} as “{label}”.",
                          "ky":f"Кызматкер {ref} абалын «{label}» деп белгиледи."}[lang])
        else:
            parts.append({"ru":f"Пока не могу подтвердить текущий статус по {ref}.",
                          "en":f"I can’t verify the current status of {ref} yet.",
                          "ky":f"{ref.capitalize()} азыркы абалын тактай албай жатам."}[lang])
    if kind in ("again","both"):
        ref = {
            "ru": "Текущая заявка" if single else f"Заявка №{n}",
            "en": "Your current request" if single else f"Request #{n}",
            "ky": "Учурдагы өтүнмөңүз" if single else f"№{n} өтүнмө",
        }[lang]
        parts.append({"ru":f"Для нового заказа откройте отдельную заявку. {ref} останется без изменений.",
                      "en":f"Start a separate request for the new order. {ref} will stay as it is.",
                      "ky":f"Жаңы буйрутма үчүн өзүнчө өтүнмө ачыңыз. {ref} өзгөрбөйт."}[lang])
    return " ".join(parts),source
