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
from axon import deals, studio, views
from axon.core import pipeline
from axon.models import Audit, Membership, Profile
from django.core.exceptions import PermissionDenied
from comparison import snapshot
from scenarios import NOTE, STATE, evaluate, latest, save as save_scenarios
from experiment import TASKS
from funnel import check_boundary, contract_fields, diagnose, public_fields

DIST = Path(__file__).parent / "dist"


def compatibility(config):
    """A scenario must still be expressible with the draft profile's public inputs."""
    valid = studio.service(config).valid
    def check(item):
        snapshot({k: item[k] for k in ("role",) + STATE}, config["profile"], valid)
    return check


def guard_publication(obj, tenant, note):
    """Server-side re-check of the saved scenario set, inside the publishing transaction."""
    if obj.draft == obj.active.config:
        raise studio.Conflict("unchanged")
    state = latest(tenant, obj.code)
    if not state["confirmed"]:
        raise studio.Conflict("scenarios_unconfirmed")
    outcome = evaluate(obj.active.config.get("pipeline"), obj.draft["pipeline"], state["scenarios"],
                       compatible=compatibility(obj.draft))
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
            require(data.get("action") in ("save", "publish", "check"), "action")
            obj = Profile.objects.select_for_update().get(tenant=tenant, code=code)
            if type(data.get("revision")) is not int or data["revision"] != obj.draft_revision:
                raise studio.Conflict("stale_draft")
            if data["action"] == "publish":
                require(data.keys() <= {"action", "revision", "note"}, "body")
                note = data.get("note")
                require(note is None or (type(note) is str and 0 < len(note.strip()) <= 500), "note")
                published = (note.strip() if note else None, *guard_publication(obj, tenant, note))
                data = {"action": "publish", "revision": data["revision"]}
            else:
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
            note, state, outcome = published
            Audit.objects.create(tenant=tenant, actor=actor, topic=NOTE, payload={
                "code": code, "version": obj.active.number, "note": note,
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
    profiles = Profile.objects.filter(tenant=tenant, code__in=("hotel", "sport"), active__isnull=False).order_by("code")
    task = os.environ.get("LAB_EXPERIMENT")
    experiment = {"task": task, "interface": os.environ["LAB_INTERFACE"], "code": TASKS[task]["code"]} if task else None
    return {"role": actor.role, "member": actor.pk, "name": request.user.username, "organization": tenant.name,
            "arrival": arrival.isoformat(), "experiment": experiment,
            "profiles": [{"code": p.code, "title": p.draft["profile"]["title"]} for p in profiles
                         if not experiment or p.code == experiment["code"]]}


@views.endpoint("GET")
def memberships(request, data):
    """The signed-in user's organizations. The membership registry is read without a tenant context."""
    if not request.user.is_authenticated:
        raise PermissionDenied
    rows = (Membership.objects.filter(user=request.user, enabled=True, tenant__enabled=True)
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


@never_cache
def index(request):
    return FileResponse((DIST / "index.html").open("rb"), content_type="text/html")


urlpatterns = [
    path("part1/", index),
    path("part1/assets/<str:path>", serve, {"document_root": DIST / "assets"}),
    path("api/part1/memberships", memberships),
    path("api/<slug:slug>/part1/me", context),
    path("api/<slug:slug>/part1/<slug:code>/compare", comparison),
    path("api/<slug:slug>/part1/<slug:code>/scenarios", scenario_set),
    path("api/csrf", views.csrf),
    path("api/login", views.login),
    path("api/logout", views.logout),
    path("api/<slug:slug>/profiles/<slug:code>", profile_editor),
    path("api/<slug:slug>/chats", views.chats),
    path("api/<slug:slug>/chats/<uuid:chat_id>", views.chat),
    path("api/<slug:slug>/cases", views.cases),
    path("api/<slug:slug>/cases/<uuid:case_id>/deal", deals.detail),
]
