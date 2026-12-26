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
from . import case_scope, diagnostics, http_security, opening, studio, workflow
from .registry import turn_class
from .models import (Organization, Membership, Profile, ProfileVersion, Conversation,
                     Case, Message, ChannelThread, ChannelInput)


class ProfileError(Exception):
    """A validation failure intended for the authenticated profile editor."""


class RateLimited(Exception):
    """Conversation quota exhausted before reserving a model turn."""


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
            except (RateLimited,http_security.Throttled):
                return JsonResponse({"error":"rate_limited"},status=429,headers={"Retry-After":"60"})
            except http_security.GuardUnavailable:
                return JsonResponse({"error":"security_unavailable"},status=503,headers={"Retry-After":"60"})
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
    http_security.staff_principal(request)
    actor = Membership.objects.filter(tenant=tenant, user=request.user, enabled=True, user__is_active=True).first()
    if not actor or (admin and actor.role != "admin"):
        raise PermissionDenied
    return actor


@endpoint("GET")
def csrf(request, data):
    return {"csrf": get_token(request)}


@endpoint("POST")
def login(request, data):
    if "X-Chat-Token" in request.headers:
        raise PermissionDenied
    http_security.login_peer(request)
    keys(data, ("username", "password"), "login")
    require(all(type(x) is str and 0 < len(x) <= 512 for x in data.values()), "credentials")
    bucket=http_security.login_account(request,data["username"])
    user = auth.authenticate(request, **data)
    if not user:
        raise PermissionDenied
    http_security.login_success(bucket)
    auth.login(request, user)
    return {"csrf": get_token(request)}


@endpoint("POST")
def logout(request, data):
    if "X-Chat-Token" in request.headers:
        raise PermissionDenied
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
    http_security.guest_open(request)
    return opening.start(tenant, data, request.COOKIES.get(settings.CSRF_COOKIE_NAME))


@endpoint("POST")
def draft_access(request, data, tenant, chat_id):
    http_security.guest_write(request)
    return opening.draft_access(tenant, chat_id, data, request.headers.get("X-Chat-Token"),
                                request.COOKIES.get(settings.CSRF_COOKIE_NAME))


def open_sales(tenant):
    """Routing hints only. Replay consent under lock before assigning a chat."""
    from django.db.models import Exists, OuterRef, Subquery
    from .models import Aftercare, DealTransition, Operation, Submission
    from .deals import later_submission
    operations = Operation.objects.filter(tenant=tenant, case_id=OuterRef("pk"))
    submitted = Submission.objects.filter(tenant=tenant, case_id=OuterRef("pk"))
    changes = Aftercare.objects.filter(tenant=tenant).order_by("-revision")
    # Taking a sale switches the entire conversation to human mode. Do not
    # interrupt consent on another case's draft. A newer revision ends that hold.
    newer = changes.filter(case_id=OuterRef("case_id"), revision__gt=OuterRef("revision"))
    drafts = changes.filter(case__conversation_id=OuterRef("conversation_id"),
                            state="draft").exclude(Exists(newer))
    decisions = DealTransition.objects.filter(tenant=tenant, case_id=OuterRef("pk")).order_by("-revision")
    # A new submission following a lost deal still needs review.
    terminal = decisions.annotate(done=Q(target_kind="completed") |
                                  (Q(target_kind="lost") & ~Exists(later_submission())))
    return Case.objects.filter(
        tenant=tenant, assignee=None, conversation__tenant=tenant, conversation__owner=None, conversation__mode="auto",
        conversation__channel_thread__closed_at__isnull=True,
    ).alias(
        outgoing=Subquery(changes.filter(case_id=OuterRef("pk")).values("state")[:1]),
        incoming=Subquery(changes.filter(replacement_id=OuterRef("pk")).values("state")[:1]),
        finished=Subquery(terminal.values("done")[:1]),
    ).filter(
        ~Exists(drafts),
        Q(outgoing__isnull=True) | Q(outgoing__in=("rejected", "withdrawn")),
        Q(incoming__isnull=True) | Q(incoming="approved"),
        Q(finished__isnull=True) | Q(finished=False),
        ~Exists(operations.filter(state__in=("pending", "unknown"))),
        ~Exists(operations.filter(kind__in=("reserve", "manual_confirm"), state="succeeded")),
    ).filter(
        (Q(stage="requested") & Exists(operations.filter(kind="request", state="succeeded")))
        | (Q(stage="submitted") & Exists(submitted))
    )


def accessible(tenant, actor, *, queue=False):
    cases = Case.objects.filter(tenant=tenant)
    if actor.role != "admin":
        allowed = Q(assignee=actor)
        if queue == "sales":
            allowed |= Q(pk__in=open_sales(tenant).values("pk"))
        elif queue:
            allowed |= Q(assignee=None, conversation__mode="waiting")
        cases = cases.filter(allowed)
    return cases


_REVIEW_LABELS = {
    "prepare": {"ru": "Пересчитать и открыть форму", "en": "Recalculate and open form",
                "ky": "Кайра эсептеп, форманы ачуу"},
    "review": {"ru": "Проверить данные заявки", "en": "Review request details",
               "ky": "Өтүнмөнүн маалыматтарын текшерүү"},
}


def _review_action(turn, result, thread):
    """Label an existing guest action without issuing a quote or authorizing submission."""
    if (not turn.priced or turn.actor or thread or isinstance(result, workflow.Pending)
            or result.get("mode") != "auto" or result.get("interpreting") or result.get("closed_at")):
        return
    # An alternative takes precedence over the base offer. A failed comparison
    # must not suggest opening the original form when the guest reconnects.
    if result.get("choice_id"):
        step = "prepare"
    elif (result.get("offer") and not result.get("review_required")
          and not any(turn.case.focus.get(k) for k in
                      ("comparisons", "outside_chat", "unpriced_alternative", "unread_offer"))):
        step = "review"
    else:
        return
    result["review_action"] = {"step": step, "label": _REVIEW_LABELS[step][turn.reply_language]}


@endpoint("GET", "POST")
def chat(request, data, tenant, chat_id, resolved=None):
    if data.get("action") in ("new_case", "recover_owner", "close"):
        require("case_id" not in request.GET and "case_id" not in data, "conversation_command")
    token = request.headers.get("X-Chat-Token")
    resumed = False
    if token is not None:
        if request.method=="POST":
            http_security.guest_write(request)
        resumed = opening.guest_session(token, tenant, chat_id)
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
        queue = "sales" if data.get("action") == "take_request" else data.get("action") == "take"
        if not accessible(tenant, actor, queue=queue).filter(conversation_id=chat_id).exists():
            raise ObjectDoesNotExist
        if data.get("action") == "close":
            from .channels.lifecycle import close_thread
            return close_thread(tenant, chat_id, actor, data)
    obj = Conversation.objects.select_for_update().get(tenant=tenant, pk=chat_id)
    if token is not None:
        if getattr(settings,"AXON_REQUIRE_BROWSER_BOUND_GUEST",False):
            opening.require_opening_browser(obj,request.COOKIES.get(settings.CSRF_COOKIE_NAME))
        if request.method=="POST":
            http_security.guest_write(request,obj.pk)
    if resumed:
        opening.require_browser(obj, request.COOKIES.get(settings.CSRF_COOKIE_NAME))
        if data.get("action") == "new_case" or not opening.single_lineage(obj):
            raise PermissionDenied
    if not actor and obj.guest_reset_digest:
        return opening.reset_response(obj, data, duplicate=True)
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
    from . import followup
    if data.get("action") == "confirm_intent":
        return followup.confirm(obj, actor, data, thread)
    if (data.get("action") == "message" and actor is None and not thread and "reply_to_seq" not in data
            and turn_class(obj.version.config).priced):
        result = followup.read(obj, data, rows, selector, resolved)
        if obj.guest_reset_digest:
            return opening.reset_response(obj, data)
        if result is not None:
            return result
    case = case_scope.select(obj, rows, selector, data, actor)

    def shared_history(selected=None):
        # A reading can be unassigned or compare several cases even when
        # the answer is attached to just one. Require access to the whole chat.
        if actor and actor.role != "admin" and obj.cases.filter(tenant=tenant).exclude(pk__in=rows).exists():
            return {}
        return followup.detail(obj, selected)

    if case is None:
        require(request.method == "GET", "command")
        return {"id": obj.pk, "mode": obj.mode, "version": obj.version.number, "selection_required": True,
                "cases": case_scope.index(rows.order_by("number")), **shared_history()}
    turn = turn_class(obj.version.config)(obj, actor, data, case=case)
    if request.method == "POST":
        from . import aftercare
        if data.get("action") in aftercare.GUEST:
            return aftercare.guest(obj, case, actor, data, thread)
        result = turn.run(resolved)
        if not actor and obj.guest_reset_digest:
            return opening.reset_response(obj, data)
        _review_action(turn, result, thread)
        if (turn.priced and data.get("action") == "accept" and not result.get("duplicate")
                and case.number > 1):
            aftercare.submitted(obj, case, data["event_id"])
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
              **(shared_history(case) if not thread and turn.priced else {}),
              "messages": list(history.filter(seq__gt=after).values(
                  "seq", "author", "body", "created_at")[:100])}
    _review_action(turn, result, thread)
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
            if actor.role=="admin":
                # Continuity of a channel account is not proof of a person's identity.
                result["channel"]["returning_contact"]=ChannelThread.objects.filter(
                    tenant=tenant, channel_id=thread.channel_id, sender=thread.sender,
                    conversation__customer_id=obj.customer_id, closed_at__lte=obj.created_at
                ).exclude(pk=thread.pk).exists()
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
    if "queue" in request.GET:
        require(request.GET.getlist("queue") == ["sales"] and set(request.GET) <= {"queue", "offset"}
                and len(request.GET.getlist("offset")) <= 1, "sales_queue")
        offset = int(request.GET.get("offset", 0))
        require(0 <= offset < 10**7, "offset")
        # Do not expose customer identity, fields, or even allow searching them.
        rows = open_sales(tenant).order_by("updated_at", "id")[offset:offset+100]
        from django.db.models import F
        return {"cases": list(rows.values("id", "stage", "updated_at", chat_id=F("conversation_id")))}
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

