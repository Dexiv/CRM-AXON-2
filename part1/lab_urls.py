"""Only loaded by the local, temporary stand. No changes to axon.urls."""
import os
from pathlib import Path

from django.http import FileResponse
from django.urls import path
from django.utils.timezone import localdate
from tools.smoke import itinerary
from django.views.decorators.cache import never_cache
from django.views.static import serve

from architecture.profiles.validator import keys, require
from axon import aftercare, confirmations, continuity, customers, deals, studio, views
from axon.core import pipeline
from axon.channels import deliveries, http as channel_http, review, routing
from axon.models import Audit, Membership, Profile, ProfileVersion
from django.core.exceptions import PermissionDenied
from comparison import snapshot
from process_rehearsal import rehearse, review_guard
from scenarios import NOTE, STATE, evaluate, latest, save as save_scenarios
from experiment import TASKS
from queue_view import page as queue_page
from exchange import apply_import, export_snapshot, parse_import
from funnel import check_boundary, contract_fields, diagnose, public_fields
from general import profile_entries
from case_form import case_form
from detail import explained
import booking
import channel_greeting
import channel_loop
import dialogue_request
import handoff_context
import directory
import inbox
import report
import operations_status
from runtime_health import live, ready
import room_nights
import service
import staff_intake
import takeover
import team_admin
import transfer
import web_chat
from axon import inventory_http

DIST = Path(__file__).parent / "dist"


def compatibility(config):
    """A scenario must still be expressible with the draft profile's public inputs."""
    valid = studio.service(config).valid
    def check(item):
        snapshot({k: item[k] for k in ("role",) + STATE}, config["profile"], valid)
    return check


def guard_publication(obj, tenant, note, candidate, review=None):
    """Server-side re-check of the saved scenario set, inside the publishing transaction.

    Publication and rollback share it: both put a new configuration in front of clients.
    """
    state = latest(tenant, obj.code)
    review_guard(obj,state,review)
    if candidate == obj.active.config:
        raise studio.Conflict("unchanged")
    if not state["confirmed"]:
        raise studio.Conflict("scenarios_unconfirmed")
    # A version without a workflow fails the required success scenarios instead of crashing.
    outcome = evaluate(obj.active.config.get("pipeline"), candidate.get("pipeline"), state["scenarios"],
                       compatible=compatibility(candidate))
    if outcome["failures"]:
        raise studio.Conflict("required_route")
    if outcome["warnings"] and not note:
        raise studio.Conflict("reason_required")
    return state, outcome



@views.endpoint("GET", "POST")
def profile_editor(request, data, tenant, code):
    actor = views.member(request, tenant, admin=True)
    require(code in ("hotel", "sport"), "code")
    try:
        published = None
        if request.method == "POST":
            require(data.get("action") in ("save", "publish", "check", "rollback", "rehearse_process"), "action")
            obj = Profile.objects.select_for_update().get(tenant=tenant, code=code)
            if type(data.get("revision")) is not int or data["revision"] != obj.draft_revision:
                raise studio.Conflict("stale_draft")
            if data["action"] in ("publish", "rollback"):
                rollback = data["action"] == "rollback"
                require(data.keys() <= {"action", "revision", "note", "review"} | ({"number"} if rollback else set()), "body")
                require("review" not in data or type(data["review"]) is dict,"review")
                note = data.get("note")
                require(note is None or (type(note) is str and 0 < len(note.strip()) <= 500), "note")
                if rollback:
                    require(type(data.get("number")) is int and obj.active_id, "number")
                    old = ProfileVersion.objects.get(tenant=tenant, profile=obj, number=data["number"])
                    candidate = studio.script_on_terms(old, obj.active)
                else:
                    candidate = obj.draft
                published = (note.strip() if note else None, *guard_publication(obj, tenant, note, candidate, data.get("review")),
                             data.get("number"))
                data = {key: data[key] for key in ("action", "revision", "number") if key in data}
            else:
                if data["action"]=="rehearse_process":
                    require(not os.getenv("LAB_EXPERIMENT"),"experiment")
                    keys(data,{"action","revision","config","example"},"body")
                    result=rehearse(code,obj.draft,data["config"],data["example"],
                                    validate=studio.validate,service=studio.service)
                    return {**result,"revision":obj.draft_revision,"active":obj.active.number}
                keys(data, {"action", "revision", "config"}, "body")
                if data["action"] == "check":
                    # Dry run: the same validation as save; only the outcome goes to the audit log.
                    outcome = diagnose(code, obj.draft, data["config"], studio.validate)
                    Audit.objects.create(tenant=tenant, actor=actor, topic="part1.check",
                                         payload={"code": code, "ok": outcome["ok"], "error": outcome.get("error")})
                    return {**outcome, "revision": obj.draft_revision}
                check_boundary(obj.draft, data["config"])
        result = views.edit(request, data, tenant, actor, code)
        obj = Profile.objects.select_related("active").get(tenant=tenant, code=code)
        if published:
            note, state, outcome, source = published
            Audit.objects.create(tenant=tenant, actor=actor, topic=NOTE, payload={
                "code": code, "version": obj.active.number, "note": note, "rollback_from": source,
                "warnings": outcome["warnings"], "scenarios_version": state["version"]})
        return {**result, "public_fields": public_fields(obj.draft["profile"]),
                "contract": contract_fields(obj.draft["profile"]),
                "published": obj.active.config.get("pipeline") if obj.active_id else None,
                "published_config": obj.active.config if obj.active_id else None}
    except ValueError as error:
        raise views.ProfileError(str(error)[:160]) from None


@views.endpoint("GET")
def context(request, data, tenant):
    actor = views.member(request, tenant)
    arrival, _, _ = itinerary(localdate())
    rows = Profile.objects.filter(tenant=tenant, active__isnull=False).values_list("code", "active__config__profile")
    task = os.environ.get("LAB_EXPERIMENT")
    experiment = {"task": task, "interface": os.environ["LAB_INTERFACE"], "code": TASKS[task]["code"]} if task else None
    return {"role": actor.role, "member": actor.pk, "name": request.user.username, "organization": tenant.name,
            "arrival": arrival.isoformat(), "experiment": experiment,
            "profiles": [p for p in profile_entries(rows) if not experiment or p["code"] == experiment["code"]]}


@views.endpoint("GET")
def memberships(request, data):
    """The signed-in user's organizations. The membership registry is read without a tenant context."""
    from axon.http_security import staff_principal
    staff_principal(request)
    rows = (Membership.objects.filter(user=request.user, enabled=True, tenant__enabled=True,user__is_active=True)
            .select_related("tenant").order_by("tenant__name"))
    return {"name": request.user.username,
            "memberships": [{"slug": m.tenant.slug, "name": m.tenant.name, "role": m.role} for m in rows]}


@views.endpoint("POST")
def comparison(request, data, tenant, code):
    views.member(request, tenant, admin=True)
    keys(data, {"revision", "active", "version"}, "body")
    profile = Profile.objects.select_related("active").get(
        tenant=tenant, code=code, active__isnull=False)
    require(all(type(data[k]) is int for k in ("active", "revision", "version")), "revision")
    if data["revision"] != profile.draft_revision or data["active"] != profile.active.number:
        raise studio.Conflict("stale_draft")
    state = latest(tenant, code)
    if data["version"] != state["version"]:
        raise studio.Conflict("stale_scenarios")
    base, candidate = profile.active.config, profile.draft
    graph = candidate.get("pipeline")
    require(graph is not None, "pipeline")
    pipeline.validate(candidate["profile"], graph)
    outcome = evaluate(base.get("pipeline"), graph, state["scenarios"], compatible=compatibility(candidate))
    return {"revision": profile.draft_revision, "active": profile.active.number, "version": state["version"],
            "confirmed": state["confirmed"], "previous": base.get("pipeline"), **outcome}


@views.endpoint("GET")
def export_profile(request, data, tenant, code):
    """The published snapshot's editable parts, for another organization."""
    views.member(request, tenant, admin=True)
    require(code in ("hotel", "sport"), "code")
    obj = Profile.objects.select_related("active").get(tenant=tenant, code=code, active__isnull=False)
    return export_snapshot(code, obj.active.number, obj.active.config)


@views.endpoint("POST")
def import_profile(request, data, tenant, code):
    """Preview by default; with apply the checked file replaces the editable parts of the draft."""
    actor = views.member(request, tenant, admin=True)
    require(code in ("hotel", "sport"), "code")
    keys(data, {"revision", "file", "apply"}, "body")
    require(type(data["apply"]) is bool, "apply")
    obj = Profile.objects.select_for_update().get(tenant=tenant, code=code)
    if type(data["revision"]) is not int or data["revision"] != obj.draft_revision:
        raise studio.Conflict("stale_draft")
    try:
        editable = parse_import(data["file"], code)
    except ValueError as error:
        return {"ok": False, "error": str(error)[:160], "stages": [], "applied": False, "revision": obj.draft_revision}
    outcome = diagnose(code, obj.draft, apply_import(obj.draft, editable), studio.validate)
    if not data["apply"] or not outcome["ok"]:
        return {**outcome, "editable": editable, "applied": False, "revision": obj.draft_revision}
    saved = studio.change(tenant, actor, code, {"action": "save", "revision": obj.draft_revision,
                                                "config": apply_import(obj.draft, editable)})
    Audit.objects.create(tenant=tenant, actor=actor, topic="part1.import",
                         payload={"code": code, "source_version": data["file"]["source_version"]})
    return {"ok": True, "applied": True, "revision": saved.draft_revision}


@views.endpoint("GET")
def queue(request, data, tenant):
    """Keyset-paginated work queue: see queue_view."""
    return queue_page(request, tenant)


@views.endpoint("GET")
def versions(request, data, tenant, code):
    """Version log with a safe composition: workflow, catalog and fields, not the assistant or policy."""
    views.member(request, tenant, admin=True)
    require(code in ("hotel", "sport"), "code")
    profile = Profile.objects.get(tenant=tenant, code=code)
    notes = {p["version"]: p for p in Audit.objects.filter(tenant=tenant, topic=NOTE, payload__code=code)
             .values_list("payload", flat=True)}
    rows = (ProfileVersion.objects.filter(tenant=tenant, profile=profile)
            .select_related("published_by__user").order_by("-number"))
    return {"active": profile.active.number if profile.active_id else None, "versions": [{
        "number": v.number, "digest": v.digest, "created_at": v.created_at.isoformat(),
        "author": v.published_by.user.username if v.published_by_id else None,
        "note": notes.get(v.number, {}).get("note"), "rollback_from": notes.get(v.number, {}).get("rollback_from"),
        "composition": {"pipeline": v.config.get("pipeline"), "catalog": v.config.get("catalog"),
                        "fields": v.config["profile"]["fields"]}} for v in rows]}


@views.endpoint("GET", "POST")
def scenario_set(request, data, tenant, code):
    actor = views.member(request, tenant, admin=True)
    require(code in ("hotel", "sport"), "code")
    if request.method == "GET":
        return latest(tenant, code)
    obj = Profile.objects.get(tenant=tenant, code=code)
    try:
        return save_scenarios(tenant, actor, code, data, studio.service(obj.draft).valid)
    except ValueError as error:
        raise views.ProfileError(str(error)[:160]) from None


@views.endpoint("GET")
def chat_form(request, data, tenant, chat_id):
    """Field titles and private keys of the conversation's version: see case_form."""
    return case_form(request, tenant, chat_id)


@views.endpoint("GET")
def case_booking(request, data, tenant, case_id):
    """AXON 0.77 booking of a case for its card (admin or assignee): see booking."""
    return booking.case_booking(request, tenant, case_id)


@views.endpoint("GET", "POST")
def case_service(request, data, tenant, case_id):
    """E03: due date and team notes of a case: see service."""
    return service.case_service(request, data, tenant, case_id)


@views.endpoint("GET")
def notifications(request, data, tenant):
    """E03: «Назначено мне», «Мои просроченные», conversations handed to me."""
    return service.notifications(request, tenant)


@views.endpoint("GET", "POST")
def transfers(request, data, tenant):
    """E05: GET previews conversations (?chat=…), POST hands them to an enabled colleague: see transfer."""
    if "X-Chat-Token" in request.headers:
        raise PermissionDenied
    actor = views.member(request, tenant)
    if request.method == "GET":
        require(set(request.GET) <= {"chat"}, "query")
        return transfer.preview(tenant, actor, request.GET.getlist("chat"))
    return transfer.batch(tenant, actor, data)


@views.endpoint("GET")
def team(request, data, tenant):
    """E05: enabled colleagues as transfer targets."""
    if "X-Chat-Token" in request.headers:
        raise PermissionDenied
    views.member(request, tenant)
    return transfer.team(tenant)


@views.endpoint("GET")
def summary(request, data, tenant):
    """E06: counts on the queue's own rows and rules: see report."""
    return report.summary(request, tenant)


@views.endpoint("GET")
def export_queue(request, data, tenant):
    """E06: one CSV page of the queue."""
    return report.export_queue(request, tenant)


@views.endpoint("GET")
def journal(request, data, tenant):
    """E06: the audit journal as JSON pages, administrator only, secrets hidden."""
    return report.journal(request, tenant)


@explained
@views.endpoint("GET", "POST")
def intake(request, data, tenant):
    """E01: an employee creates a conversation on behalf of a new or existing customer: see staff_intake."""
    return staff_intake.intake(request, data, tenant)


@explained
@views.endpoint("GET", "POST")
def case_intake(request, data, tenant, case_id):
    """E01: the staff snapshot of a case, its correction and new submission."""
    return staff_intake.case_intake(request, data, tenant, case_id)


@views.endpoint("GET")
def customer_list(request, data, tenant):
    """E04: customers this member may see, with contacts only where the core's contact rule allows."""
    if "X-Chat-Token" in request.headers:
        raise PermissionDenied
    return directory.directory(request, tenant, views.member(request, tenant))


@explained
@views.endpoint("GET", "POST")
def customer_editor(request, data, tenant, customer_id):
    """E04: one customer; POST edits name and contact on the version it was read at."""
    return directory.customer_view(request, data, tenant, customer_id)


@views.endpoint("GET")
def members(request, data, tenant):
    """E04: the organization's members for the administrator. The runtime role cannot write them: see team_admin."""
    if "X-Chat-Token" in request.headers:
        raise PermissionDenied
    return team_admin.listing(tenant, views.member(request, tenant, admin=True))


@explained
@views.endpoint("POST")
def member_check(request, data, tenant):
    """E04: dry run of a team change against the last-administrator rule; nothing is written."""
    if "X-Chat-Token" in request.headers:
        raise PermissionDenied
    views.member(request, tenant, admin=True)
    return team_admin.check(tenant, data)


@views.endpoint("GET")
def inbox_list(request, data, tenant):
    """«Диалоги»: conversations of every channel the actor may see: see inbox."""
    return inbox.listing(request, tenant)


@views.endpoint("GET")
def inbox_messages(request, data, tenant, chat_id):
    """«Диалоги»: the history of one conversation, cases the actor may open only."""
    return inbox.messages(request, tenant, chat_id)


@explained
@views.endpoint("POST")
def inbox_takeover(request, data, tenant, chat_id):
    """«Перехватить диалог» at the assistant: the administrator, through the core's handoff and take."""
    return takeover.takeover(request, data, tenant, chat_id)


@explained
@views.endpoint("GET", "POST")
def case_dialogue_request(request, data, tenant, case_id):
    """«Оформить заявку из диалога»: the E01 staff snapshot on the case of a channel dialogue."""
    return dialogue_request.dialogue_request(request, data, tenant, case_id)


@explained
@views.endpoint("GET", "POST")
def channel_greeting_view(request, data, tenant, channel_id):
    """The bot's greeting on /start, per channel (administrator)."""
    return channel_greeting.greeting(request, data, tenant, channel_id)


@views.endpoint("GET")
def channel_runtime(request, data, tenant, channel_id):
    """Whether this stand polls and processes the channel, with counters (administrator)."""
    return channel_loop.runtime_status(request, tenant, channel_id)


@views.endpoint("GET")
def web_chat_greeting(request, data, tenant):
    """Web chat: the greeting of the visitor's page. Public and read-only, only the text: see web_chat."""
    return web_chat.public_greeting(request, tenant)


@never_cache
def index(request):
    return FileResponse((DIST / "index.html").open("rb"), content_type="text/html")


@never_cache
def chat_page(request):
    """The website visitor's web chat (second Vite entry): ?org=<slug>&profile=hotel|sport, checked by the page."""
    return FileResponse((DIST / "chat.html").open("rb"), content_type="text/html")


urlpatterns = [
    path("_health/live", live),
    path("_health/ready", ready),
    path("part1/", index),
    path("part1/chat.html", chat_page),
    path("part1/assets/<str:path>", serve, {"document_root": DIST / "assets"}),
    path("api/part1/memberships", memberships),
    path("api/<slug:slug>/part1/me", context),
    path("api/<slug:slug>/part1/<slug:code>/compare", comparison),
    path("api/<slug:slug>/part1/<slug:code>/scenarios", scenario_set),
    path("api/<slug:slug>/part1/<slug:code>/versions", versions),
    path("api/<slug:slug>/part1/queue", queue),
    path("api/<slug:slug>/part1/inventory", inventory_http.availability),
    path("api/<slug:slug>/part1/inventory/holds", inventory_http.holds),
    path("api/<slug:slug>/part1/inventory/calendar", inventory_http.calendar),
    path("api/<slug:slug>/part1/room-nights", room_nights.summary),
    path("api/<slug:slug>/part1/availability/ask", views.endpoint("POST")(web_chat.availability_preview)),
    path("api/<slug:slug>/part1/chats/<uuid:chat_id>/form", chat_form),
    path("api/<slug:slug>/part1/cases/<uuid:case_id>/handoff-context", views.endpoint("GET")(handoff_context.context)),
    path("api/<slug:slug>/part1/cases/<uuid:case_id>/service", case_service),
    path("api/<slug:slug>/part1/cases/<uuid:case_id>/booking", case_booking),
    path("api/<slug:slug>/part1/notifications", notifications),
    path("api/<slug:slug>/part1/transfers", transfers),
    path("api/<slug:slug>/part1/team", team),
    path("api/<slug:slug>/part1/summary", summary),
    path("api/<slug:slug>/part1/operations", operations_status.status),
    path("api/<slug:slug>/diagnostics", views.summary),
    path("api/<slug:slug>/part1/export/queue", export_queue),
    path("api/<slug:slug>/part1/journal", journal),
    path("api/<slug:slug>/part1/intake", intake),
    path("api/<slug:slug>/part1/intake/<uuid:case_id>", case_intake),
    path("api/<slug:slug>/part1/intake/<uuid:case_id>/dialogue", case_dialogue_request),
    path("api/<slug:slug>/part1/inbox", inbox_list),
    path("api/<slug:slug>/part1/inbox/<uuid:chat_id>", inbox_messages),
    path("api/<slug:slug>/part1/inbox/<uuid:chat_id>/takeover", inbox_takeover),
    path("api/<slug:slug>/part1/channels/<uuid:channel_id>/greeting", channel_greeting_view),
    path("api/<slug:slug>/part1/channels/<uuid:channel_id>/runtime", channel_runtime),
    path("api/<slug:slug>/part1/web-chat", web_chat_greeting),
    path("api/<slug:slug>/part1/customers", customer_list),
    path("api/<slug:slug>/part1/customers/<uuid:customer_id>", customer_editor),
    path("api/<slug:slug>/part1/members", members),
    path("api/<slug:slug>/part1/members/check", member_check),
    path("api/<slug:slug>/part1/<slug:code>/export", export_profile),
    path("api/<slug:slug>/part1/<slug:code>/import", import_profile),
    path("api/csrf", views.csrf),
    path("api/login", views.login),
    path("api/logout", views.logout),
    path("api/<slug:slug>/profiles/<slug:code>", profile_editor),
    path("api/<slug:slug>/chats", views.chats),
    path("api/<slug:slug>/chats/<uuid:chat_id>", views.chat),
    path("api/<slug:slug>/cases", views.cases),
    path("api/<slug:slug>/cases/<uuid:case_id>/deal", deals.detail),
    path("api/<slug:slug>/customers/<uuid:customer_id>", customers.detail),
    # AXON 0.77, the same handlers as axon.urls: booking confirmation and post-submission changes (administrator),
    # service observations, and the guest's draft access and session end.
    path("api/<slug:slug>/confirmations", confirmations.queue),
    path("api/<slug:slug>/cases/<uuid:case_id>/confirmation", confirmations.detail),
    path("api/<slug:slug>/aftercare", aftercare.queue),
    path("api/<slug:slug>/cases/<uuid:case_id>/aftercare", aftercare.detail),
    path("api/<slug:slug>/cases/<uuid:case_id>/service", continuity.observe),
    path("api/<slug:slug>/chats/<uuid:chat_id>/draft-access", views.draft_access),
    path("api/<slug:slug>/chats/<uuid:chat_id>/preference", continuity.preference),
    path("api/<slug:slug>/channels", channel_http.channels),
    path("api/<slug:slug>/channels/<uuid:channel_id>", channel_http.toggle),
    path("api/<slug:slug>/channels/<uuid:channel_id>/review", review.queue),
    path("api/<slug:slug>/channels/<uuid:channel_id>/inbox/<uuid:input_id>/handoff", review.handoff),
    path("api/<slug:slug>/channels/<uuid:channel_id>/threads/<uuid:thread_id>/cases", routing.open_case),
    path("api/<slug:slug>/channels/<uuid:channel_id>/inbox/<uuid:input_id>/route", routing.route),
    # D06: delivery reconciliation, the same handlers as axon.urls.
    path("api/<slug:slug>/channels/<uuid:channel_id>/deliveries", deliveries.deliveries),
    path("api/<slug:slug>/channels/<uuid:channel_id>/deliveries/<uuid:delivery_id>/mark-unknown",
         deliveries.mark_unknown),
    path("api/<slug:slug>/channels/<uuid:channel_id>/deliveries/<uuid:delivery_id>/reconcile",
         deliveries.reconcile),
    # The callback address shown to the administrator is reversed from this name, as in axon.urls.
    path("hooks/<slug:slug>/<uuid:channel_id>", channel_http.hook, name="channel_hook"),
]
