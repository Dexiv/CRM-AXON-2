import json
from functools import wraps

from django.contrib import auth
from django.conf import settings
from django.core import signing
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied, RequestDataTooBig
from django.db import connection, transaction
from django.db.models import Count, Q
from django.http import JsonResponse
from django.middleware.csrf import get_token
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from architecture.profiles.validator import keys, require, unique_object, MAX_BYTES
from . import case_scope, diagnostics, studio, workflow
from .registry import turn_class
from .models import (Organization, Membership, Profile, ProfileVersion, Customer, Conversation,
                     Case, Message, ChannelThread, ChannelInput)

SALT = "axon.guest.v1"


class ProfileError(Exception):
    """A validation failure intended for the authenticated profile editor."""


def read_json(request):
    if request.method == "GET":
        return {}
    require(request.content_type == "application/json" and len(request.body) <= MAX_BYTES, "body")
    data = json.loads(request.body.decode("utf-8"), object_pairs_hook=unique_object)
    require(type(data) is dict, "json")
    encoded = json.dumps(data, ensure_ascii=False, allow_nan=False).encode()
    require(b"\\u0000" not in encoded, "null_byte")
    return data


def endpoint(*methods):
    def decorate(view):
        @never_cache
        @require_http_methods(methods)
        @wraps(view)
        def invoke(request, **kwargs):
            pending_id = None
            try:
                data = read_json(request)
                slug = kwargs.pop("slug", None)
                for phase in range(2):
                    with transaction.atomic():
                        if slug is not None:
                            org = Organization.objects.get(slug=slug, enabled=True)
                            with connection.cursor() as cursor:
                                cursor.execute("SELECT set_config('axon.tenant_id',%s,true)", [str(org.pk)])
                            kwargs["tenant"] = org
                        payload = view(request, data, **kwargs)
                        if not isinstance(payload, workflow.Pending):
                            return JsonResponse(payload, json_dumps_params={"ensure_ascii": False})
                    if phase:
                        raise studio.Conflict("stale_interpretation")
                    pending_id = data["event_id"]
                    kwargs["resolved"] = diagnostics.resolve(payload, org)
            except ProfileError as error:
                return JsonResponse({"error": "invalid_profile", "detail": str(error)}, status=400)
            except case_scope.SelectionRequired as error:
                return JsonResponse({"error": str(error), "selection_required": True, "cases": error.choices,
                                     "question": "О какой заявке идёт речь?"}, status=409)
            except studio.Conflict as error:
                return JsonResponse({"error": str(error)}, status=409)
            except (PermissionDenied, signing.BadSignature):
                return JsonResponse({"error": "denied"}, status=403)
            except ObjectDoesNotExist:
                return JsonResponse({"error": "not_found"}, status=404)
            except RequestDataTooBig:
                return JsonResponse({"error": "too_large"}, status=413)
            except (ValueError, RecursionError, OverflowError, RuntimeError) as exc:
                if pending_id:
                    # The failed write has rolled back. Finish only the matching durable turn.
                    from .recovery import abort_turn
                    from .channels.http import scope
                    with transaction.atomic():
                        result = abort_turn(scope(slug), kwargs["chat_id"], pending_id, "turn_failed")
                    if result is not None:
                        return JsonResponse(result)
                    return JsonResponse({"error": "stale_interpretation"}, status=409)
                if isinstance(exc, RuntimeError) and not isinstance(exc, RecursionError):
                    raise
                return JsonResponse({"error": "invalid_input"}, status=400)
        return invoke
    return decorate


def member(request, tenant, admin=False):
    if not request.user.is_authenticated:
        raise PermissionDenied
    actor = Membership.objects.filter(tenant=tenant, user=request.user, enabled=True).first()
    if not actor or (admin and actor.role != "admin"):
        raise PermissionDenied
    return actor


@endpoint("GET")
def csrf(request, data):
    return {"csrf": get_token(request)}


@endpoint("POST")
def login(request, data):
    keys(data, ("username", "password"), "login")
    require(all(type(x) is str and 0 < len(x) <= 512 for x in data.values()), "credentials")
    user = auth.authenticate(request, **data)
    if not user:
        raise PermissionDenied
    auth.login(request, user)
    return {"csrf": get_token(request)}


@endpoint("POST")
def logout(request, data):
    auth.logout(request)
    return {"csrf": get_token(request)}


@endpoint("GET", "POST")
def knowledge(request, data, tenant, code):
    from .knowledge import edit as edit_knowledge
    actor = member(request, tenant, admin=True)
    number = request.GET.get("number")
    if number is not None:
        number = int(number)
        require(request.method == "GET" and 0 < number <= 2147483647, "number")
    try:
        return edit_knowledge(tenant, actor, code, data, read=request.method == "GET", number=number)
    except ValueError as error:
        raise ProfileError(str(error)[:160]) from None


@endpoint("GET", "POST")
def profile(request, data, tenant, code):
    actor = member(request, tenant, admin=True)
    try:
        return edit(request, data, tenant, actor, code)
    except ValueError as error:
        raise ProfileError(str(error)[:160]) from None


def edit(request, data, tenant, actor, code):
    if request.method == "GET" or data.get("action") in ("preview", "propose", "rehearse", "test_chat", "test_pipeline"):
        obj = Profile.objects.get(tenant=tenant, code=code)
        if request.method == "POST":
            service = studio.service(obj.draft)
            if data["action"] == "test_pipeline":
                from .core.pipeline import preview as preview_pipeline
                if type(data.get("revision")) is not int or data["revision"] != obj.draft_revision:
                    raise studio.Conflict("stale_draft")
                return preview_pipeline(obj.draft, data, service.valid)
            if data["action"] == "test_chat":
                from .rehearsal import preview
                return preview(obj, actor, data)
            if data["action"] == "rehearse":
                require(settings.AXON_SIMULATOR, "simulator_only")
                from .lab.phrases import rehearse
                return rehearse(obj, data, service)
            if data["action"] == "propose":
                require(hasattr(service, "propose"), "unsupported_action")
                return service.propose(obj, data, timezone.localdate().isoformat())
            return service.preview(obj, data, timezone.localdate().isoformat())
    else:
        obj = studio.change(tenant, actor, code, data)
    versions = ProfileVersion.objects.filter(tenant=tenant, profile=obj).order_by("-number")
    return {"revision": obj.draft_revision, "active": obj.active.number if obj.active_id else None,
            "config": obj.draft, "versions": list(versions.values(
                "number", "digest", "created_at", "published_by_id"))}


@endpoint("POST")
def chats(request, data, tenant):
    keys(data, ("profile",), "chats")
    require(type(data["profile"]) is str, "profile")
    p = Profile.objects.get(tenant=tenant, code=data["profile"], active__isnull=False)
    customer = Customer.objects.create(tenant=tenant, name="Веб-гость")
    chat = Conversation.objects.create(tenant=tenant, customer=customer, version=p.active)
    handler = turn_class(p.active.config)
    case = Case.objects.create(tenant=tenant, conversation=chat, stage=handler.initial(p.active.config))
    token = signing.dumps([str(tenant.id), str(chat.id)], salt=SALT)
    return {**workflow.status(chat, case), "token": token,
            "fields": p.active.config["profile"]["fields"]}


def accessible(tenant, actor, *, queue=False):
    cases = Case.objects.filter(tenant=tenant)
    if actor.role != "admin":
        allowed = Q(assignee=actor)
        if queue:
            allowed |= Q(assignee=None, conversation__mode="waiting")
        cases = cases.filter(allowed)
    return cases


@endpoint("GET", "POST")
def chat(request, data, tenant, chat_id, resolved=None):
    if data.get("action") in ("new_case", "recover_owner", "close"):
        require("case_id" not in request.GET and "case_id" not in data, "conversation_command")
    token = request.headers.get("X-Chat-Token")
    if token is not None:
        if signing.loads(token, salt=SALT, max_age=86400) != [str(tenant.id), str(chat_id)]:
            raise PermissionDenied
        actor = None
    else:
        actor = member(request, tenant)
        if data.get("action") == "new_case":
            raise PermissionDenied
        if data.get("action") == "recover_owner":
            if actor.role != "admin":
                raise PermissionDenied
            from .ownership import recover_owner
            return recover_owner(tenant, chat_id, actor, data)
        queue = data.get("action") == "take"
        if not accessible(tenant, actor, queue=queue).filter(conversation_id=chat_id).exists():
            raise ObjectDoesNotExist
        if data.get("action") == "close":
            from .channels.lifecycle import close_thread
            return close_thread(tenant, chat_id, actor, data)
    obj = Conversation.objects.select_for_update().get(tenant=tenant, pk=chat_id)
    if actor:
        actor = member(request, tenant)
        if not accessible(tenant, actor, queue=queue).filter(conversation=obj).exists():
            raise ObjectDoesNotExist
    thread = ChannelThread.objects.filter(tenant=tenant, conversation=obj).select_related("channel").first()
    if data.get("action") == "new_case":
        return case_scope.create(obj, actor, data, thread)
    rows = accessible(tenant, actor, queue=queue) if actor else Case.objects.filter(tenant=tenant)
    rows = rows.filter(conversation=obj)
    if request.method == "POST":
        require("case_id" not in data or type(data["case_id"]) is str, "case_id")
        require("case_id" not in request.GET or request.GET.getlist("case_id") == [data.get("case_id")],
                "case_scope")
        selector = data.get("case_id")
    else:
        require(len(request.GET.getlist("case_id")) <= 1, "case_scope")
        selector = request.GET.get("case_id")
    case = case_scope.select(obj, rows, selector, data, actor)
    if case is None:
        require(request.method == "GET", "command")
        return {"id": obj.pk, "mode": obj.mode, "version": obj.version.number, "selection_required": True,
                "cases": case_scope.index(rows.order_by("number"))}
    turn = turn_class(obj.version.config)(obj, actor, data, case=case)
    if request.method == "POST":
        result = turn.run(resolved)
        if thread and actor and data.get("action") == "reply" and not result.get("duplicate"):
            from .channels.transport import fits
            from .channels.worker import enqueue
            require(fits(thread.channel.provider, data["text"]), "channel_length")
            if not thread.channel.enabled:
                raise studio.Conflict("channel_disabled")
            if ChannelInput.objects.filter(tenant=tenant, channel_id=thread.channel_id, sender=thread.sender,
                                           public=False, state__in=("review", "queued", "processing")).exists():
                raise studio.Conflict("input_pending")
            enqueue(thread, Message.objects.get(tenant=tenant, conversation=obj,
                                                event_id=data["event_id"] + "/employee"))
        return result
    turn.state = turn.restore()
    history = Message.objects.filter(tenant=tenant, conversation=obj, case_number=case.number).order_by("seq")
    after = int(request.GET.get("after", "0"))
    require(0 <= after < 2**63, "cursor")
    result = {**workflow.status(obj, case), "fields": case.fields,
              **turn.detail(),
              "messages": list(history.filter(seq__gt=after).values(
                  "seq", "author", "body", "created_at")[:100])}
    if actor:
        if actor.role == "admin":
            from .ownership import owner_status
            result.update(owner_status(obj))
        if thread:
            from .channels.http import annotate_refs
            pending = ChannelInput.objects.filter(
                tenant=tenant, channel_id=thread.channel_id, sender=thread.sender, public=False,
                state__in=("review", "processing", "queued"))
            pending = pending.filter(thread=thread) if thread.closed_at else pending.filter(
                Q(thread=thread) | Q(thread__isnull=True))
            result["channel"] = {"provider": thread.channel.provider, "id": thread.channel_id,
                                 "pending": pending.aggregate(total=Count("pk"),
                                                              review=Count("pk", filter=Q(state="review"))),
                                 "thread_id": thread.pk, "case_count": obj.cases.filter(tenant=tenant).count(),
                                 "last_seq": Message.objects.filter(tenant=tenant, conversation=obj)
                                 .order_by("-seq").values_list("seq", flat=True).first() or 0}
            result["channel_inputs"] = list(ChannelInput.objects.filter(
                tenant=tenant, thread=thread, case=case).order_by("-created_at", "-arrival", "-id").values(
                    "id", "kind", "refs", "occurred_at", "state", "group_head_id", "arrival")[:50])
            annotate_refs(thread.channel, result["channel_inputs"])
        from .customers import case_contacts
        contacts, source = case_contacts(tenant, actor, obj.customer, case)
        result.update(customer=obj.customer_id, contacts=contacts, contact_source=source,
                      reason=turn.state.reason,
                      owner=obj.owner_id,
                      changes=case_scope.history(tenant, actor, case))
    return result


@endpoint("GET")
def summary(request, data, tenant):
    member(request, tenant, admin=True)
    limit = int(request.GET.get("limit", "500"))
    require(1 <= limit <= 2000, "limit")
    return diagnostics.report(tenant, limit)


@endpoint("GET")
def cases(request, data, tenant):
    from .deals import with_deal_stage
    from architecture.profiles.validator import ID, string
    if "X-Chat-Token" in request.headers:
        raise PermissionDenied
    actor = member(request, tenant)
    rows = with_deal_stage(accessible(tenant, actor, queue=True)).select_related(
        "conversation__customer", "conversation__channel_thread", "conversation__version__profile"
    ).defer("conversation__version__config", "conversation__version__profile__draft")
    for name in ("deal_stage", "deal_review", "profile", "version"):
        require(len(request.GET.getlist(name)) <= 1, name)
    if "profile" in request.GET:
        code = request.GET["profile"]
        string(code, ID, "profile")
        rows = rows.filter(conversation__version__profile__code=code)
    if "version" in request.GET:
        version = int(request.GET["version"])
        require("profile" in request.GET and 0 < version < 2**31, "version")
        rows = rows.filter(conversation__version__number=version)
    if "deal_review" in request.GET:
        flag = request.GET["deal_review"]
        require(flag in ("0", "1"), "deal_review")
        if actor.role != "admin":
            rows = rows.filter(assignee=actor)
        rows = rows.filter(deal_review=flag == "1")
    if "deal_stage" in request.GET:
        target = request.GET["deal_stage"]
        string(target, ID, "deal_stage")
        if actor.role != "admin":
            rows = rows.filter(assignee=actor)
        rows = rows.filter(deal_stage=target)
    closed = request.GET.get("closed", "0")
    require(closed in ("0", "1", "all"), "closed")
    if closed != "all":
        rows = rows.filter(conversation__channel_thread__closed_at__isnull=closed == "0")
    if stage := request.GET.get("stage"):
        rows = rows.filter(stage=stage)
    if mode := request.GET.get("mode"):
        rows = rows.filter(conversation__mode=mode)
    if search := request.GET.get("q"):
        from .customers import search_cases
        require(len(search) <= 100, "q")
        if actor.role != "admin":
            rows = rows.filter(assignee=actor)
        rows = search_cases(tenant, actor, rows, search)
    offset = int(request.GET.get("offset", 0))
    require(0 <= offset < 10**7, "offset")
    return {"cases": [{"id": row.id, "case_number": row.number, "chat_id": row.conversation_id, "stage": row.stage,
                       "deal_stage": row.deal_stage if actor.role == "admin" or row.assignee_id == actor.pk else None,
                       "deal_review": row.deal_review if actor.role == "admin" or row.assignee_id == actor.pk else None,
                       "profile": row.conversation.version.profile.code,
                       "version": row.conversation.version.number,
                       "closed_at": workflow.closed_at(row.conversation),
                       "mode": row.conversation.mode, "assignee": row.assignee_id,
                       "customer": (row.conversation.customer.name if actor.role == "admin"
                                    or row.assignee_id == actor.pk else None), "updated_at": row.updated_at}
                      for row in rows.order_by("-updated_at", "id")[offset:offset+100]]}

