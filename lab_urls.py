"""Only loaded by the local, temporary stand. No changes to axon.urls."""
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
from axon.models import Profile
from comparison import compare, snapshot, trace
from funnel import check_boundary, contract_fields, diagnose, public_fields

DIST = Path(__file__).parent / "dist"


def guard_publication(obj):
    """The two positive and three negative examples are owned by the server."""
    if obj.draft == obj.active.config:
        raise studio.Conflict("unchanged")
    graph = obj.draft["pipeline"]
    facts = {"category": "Twin"} if obj.code == "hotel" else {"kind": "class"}
    state = dict(facts=facts, submitted=True, pending=False, unresolved=False, disputed=[])
    checks = [("employee", {}, True), ("admin", {}, True),
              ("employee", {"submitted": False}, False),
              ("employee", {"pending": True}, False),
              ("employee", {"unresolved": True}, False)]
    for role, patch, required in checks:
        result = trace(graph, role, {**state, **patch})
        if bool(result["path"]) != required:
            raise studio.Conflict("required_route")



@views.endpoint("GET", "POST")
def profile_editor(request, data, tenant, code):
    actor = views.member(request, tenant, admin=True)
    require(code in ("hotel", "sport"), "code")
    try:
        if request.method == "POST":
            require(data.get("action") in ("save", "publish", "check"), "action")
            obj = Profile.objects.select_for_update().get(tenant=tenant, code=code)
            if type(data.get("revision")) is not int or data["revision"] != obj.draft_revision:
                raise studio.Conflict("stale_draft")
            if data["action"] == "publish":
                guard_publication(obj)
            else:
                keys(data, {"action", "revision", "config"}, "body")
                if data["action"] == "check":
                    # Dry run: the same validation as save, nothing is written.
                    return {**diagnose(code, obj.draft, data["config"], studio.validate),
                            "revision": obj.draft_revision}
                check_boundary(obj.draft, data["config"])
        result = views.edit(request, data, tenant, actor, code)
        obj = Profile.objects.select_related("active").get(tenant=tenant, code=code)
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
    return {"role": actor.role, "member": actor.pk, "name": request.user.username,
            "arrival": arrival.isoformat()}


@views.endpoint("POST")
def comparison(request, data, tenant, code):
    views.member(request, tenant, admin=True)
    keys(data, {"revision", "active", "examples"}, "body")
    profile = Profile.objects.select_related("active").get(
        tenant=tenant, code=code, active__isnull=False)
    require(type(data["active"]) is int and type(data["revision"]) is int, "revision")
    if data["revision"] != profile.draft_revision or data["active"] != profile.active.number:
        raise studio.Conflict("stale_draft")
    samples = data["examples"]
    require(type(samples) is list and 1 <= len(samples) <= 64, "examples")
    base, candidate = profile.active.config, profile.draft
    graph = candidate.get("pipeline")
    require(graph is not None, "pipeline")
    pipeline.validate(candidate["profile"], graph)
    rows = []
    for example in samples:
        state = snapshot(example, candidate["profile"], studio.service(candidate).valid)
        # An old field can be absent, private or have different accepted values.
        try:
            snapshot(example, base["profile"], studio.service(base).valid)
        except ValueError:
            rows.append({"status": "incompatible"})
            continue
        rows.append(compare(base.get("pipeline"), graph, example["role"], state))
    return {"revision": profile.draft_revision, "active": profile.active.number,
            "previous": base.get("pipeline"), "results": rows}


@never_cache
def index(request):
    return FileResponse((DIST / "index.html").open("rb"), content_type="text/html")


urlpatterns = [
    path("part1/", index),
    path("part1/assets/<str:path>", serve, {"document_root": DIST / "assets"}),
    path("api/<slug:slug>/part1/me", context),
    path("api/<slug:slug>/part1/<slug:code>/compare", comparison),
    path("api/csrf", views.csrf),
    path("api/login", views.login),
    path("api/logout", views.logout),
    path("api/<slug:slug>/profiles/<slug:code>", profile_editor),
    path("api/<slug:slug>/chats", views.chats),
    path("api/<slug:slug>/chats/<uuid:chat_id>", views.chat),
    path("api/<slug:slug>/cases", views.cases),
    path("api/<slug:slug>/cases/<uuid:case_id>/deal", deals.detail),
]
