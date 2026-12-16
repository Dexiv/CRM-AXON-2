"""Admin authoring of collection steps. No arbitrary transitions, prices or provider calls."""
from copy import deepcopy
from datetime import date
from uuid import uuid4

from architecture.profiles.validator import LABEL, keys, require, string
from . import editor, studio
from .core import model_transport, reasoning
from .core.common import Conflict, digest
from .core.instructions import public_field
from .models import Profile, ProfileVersion
from .views import ProfileError, endpoint, member

GENERAL = {"title", "steps", "fields", "private"}


def exposed(config):
    p = config["profile"]
    if p["schema_version"] == 2:
        return {k: p[k] for k in GENERAL}
    return {"steps": config.get("assistant", {}).get("collection_steps", [])}


def outside(config):
    immutable = deepcopy(config)
    if immutable["profile"]["schema_version"] == 2:
        for key in GENERAL:
            del immutable["profile"][key]
    else:
        immutable.get("assistant", {}).pop("collection_steps", None)
    return editor.locked(immutable)


def protected(profile):
    """Preserve private steps and the full chain that decides their activation."""
    fields = {spec["id"]: spec for spec in profile["fields"]}
    owners = {key: step for step in profile["steps"] for key in step["fields"]}
    private = set(profile["private"])
    steps = {}
    guarded = {}
    for key in private:
        step = owners[key]
        steps[step["id"]] = step
        for k in step["fields"]:
            guarded[k] = fields[k]
        while step["when"] is not None:
            parent = step["when"]["field"]
            step = owners[parent]
            guarded[parent] = fields[parent]
            steps.setdefault(step["id"], {"when": step["when"]})
    return steps, guarded


def check_boundary(original, config):
    require(outside(original) == outside(config), "builder.hidden")
    old, new = original["profile"], config["profile"]
    if old["schema_version"] != 2:
        return
    require(set(old["private"]) <= set(new["private"]), "builder.protected")
    steps, guarded = protected(old)
    updated = {s["id"]: s for s in new["steps"]}
    fields = {f["id"]: f for f in new["fields"]}
    for step_id, values in steps.items():
        step = updated.get(step_id)
        require(step is not None and (step == values if "id" in values else
                step["when"] == values["when"] and step.get("action", "collect") == "collect"),
                "builder.protected")
    for key, field in guarded.items():
        previous_owner = next(s["id"] for s in old["steps"] if key in s["fields"])
        require(fields.get(key) == field and key in updated[previous_owner]["fields"],
                "builder.protected")
    for field in new["fields"]:
        require(field["id"] in new["private"] or public_field(field, ()), "builder.private_required")


def permitted(obj, config):
    if obj.active_id:
        check_boundary(obj.active.config, config)
    else:
        # First publication here is limited to a complete generic intake.
        require(config["profile"]["schema_version"] == 2, "builder.hidden")
        template = studio.template("general", obj.code)
        require(outside(template) == outside(config), "builder.hidden")
    check_boundary(obj.draft, config)


def describe(obj):
    state = editor.describe(obj)
    try:
        permitted(obj, obj.draft)
        publishable = True
    except ValueError:
        publishable = False
    p = obj.draft["profile"]
    general = p["schema_version"] == 2
    steps, fields = protected(p) if general else ({}, {})
    return dict(state, flow=exposed(obj.draft), general=general, publishable=publishable,
                fixed_steps=[k for k, v in steps.items() if "id" in v],
                fixed_conditions=list(steps), fixed_fields=list(fields),
                versions=list(ProfileVersion.objects.filter(tenant=obj.tenant, profile=obj)
                              .order_by("-number").values("number", "created_at")[:25]))


def check_model_input(config):
    """Check a synthetic empty case. Real facts and free text are checked at runtime."""
    profile = config["profile"]
    if profile["schema_version"] != 2:
        return
    # All public definitions travel in every request. Only the current group's
    # missing fields are repeated in the output schema.
    public = editor.public_specs(config)
    groups = [[k for k in s["fields"] if k in public] for s in profile["steps"]]
    context = {"fields": list(public.values()), "private": set(), "facts": {}, "asked": [],
               "missing": max(groups, key=lambda keys: sum(len(k) + 3 for k in keys))}
    packet = reasoning.packet("Пример", context, config.get("assistant", {}), date.today(), {})
    from .core.consultation import topics
    guides = topics(config.get("assistant", {}), public)
    if guides:
        packet["guides"] = guides
    model_transport.preflight(packet)


def candidate(obj, flow, settings):
    keys(settings, editor.EDITABLE, "builder.settings")
    current = obj.draft
    config = {**current, "assistant": {**current.get("assistant", {}), **settings}}
    if current["profile"]["schema_version"] == 2:
        keys(flow, GENERAL, "builder.flow")
        config["profile"] = {**current["profile"], **flow}
    else:
        keys(flow, {"steps"}, "builder.flow")
        if flow["steps"] != [] or "collection_steps" in config["assistant"]:
            config["assistant"]["collection_steps"] = flow["steps"]
    studio.validate(obj.code, config)
    permitted(obj, config)
    check_model_input(config)
    return config


@endpoint("POST")
def create(request, data, tenant):
    actor = member(request, tenant, admin=True)
    try:
        keys(data, {"title"}, "builder.create")
        string(data["title"], LABEL, "builder.title")
        code = "flow_" + uuid4().hex
        obj = studio.change(tenant, actor, code, {"action": "create", "template": "general", "revision": 0})
        # A new intake has no assumed contact or industry-specific requirements.
        profile = obj.draft["profile"]
        obj.draft["assistant"] = editor.editable_settings({})
        profile.update(title=data["title"], private=[], fields=[
            {"id": "subject", "title": "Тема", "type": "text", "max_length": 300}],
            steps=[{"id": "details", "title": "Заявка", "when": None, "fields": ["subject"]}])
        studio.change(tenant, actor, code, {"action": "save", "revision": obj.draft_revision,
                                            "config": obj.draft})
        return {"code": code}
    except ValueError as error:
        raise ProfileError(str(error)[:160]) from None


@endpoint("GET", "POST")
def build(request, data, tenant, code):
    actor = member(request, tenant, admin=True)
    action = data.get("action")
    query = Profile.objects.filter(tenant=tenant, code=code)
    if request.method == "POST" and action in ("save", "publish"):
        query = query.select_for_update()
    obj = query.get()
    try:
        require("phrases" not in obj.draft, "profile_migration_required")
        if request.method == "GET":
            return describe(obj)
        options = {"check": {"flow", "settings", "facts", "suggested"}, "restore": {"number"},
                   "save": {"flow", "settings"}, "publish": set()}
        require(type(action) is str and action in options, "builder.action")
        keys(data, {"action", "revision"} | options[action], "builder.request")
        if type(data["revision"]) is not int or obj.draft_revision != data["revision"]:
            raise Conflict("stale_draft")
        command = {"action": action, "revision": obj.draft_revision}
        if action == "restore":
            # Reapply only visible settings in memory. No draft or live writes.
            number = data["number"]
            require(type(number) is int and 1 <= number < 2**31, "builder.version")
            old = ProfileVersion.objects.get(tenant=tenant, profile=obj, number=number).config
            require("phrases" not in old, "profile_migration_required")
            settings = editor.editable_settings(old.get("assistant", {}))
            flow = exposed(old)
            candidate(obj, flow, settings)
            return {"flow": flow, "settings": settings}
        if action == "publish":
            permitted(obj, obj.draft)
            check_model_input(obj.draft)
            require(not obj.active_id or obj.active.digest != digest(obj.draft), "editor.already_published")
        else:
            config = candidate(obj, data["flow"], data["settings"])
            if action == "check":
                obj.draft = config
                return editor.preview(obj, actor, data["facts"], data["suggested"])
            command["config"] = config
        return describe(studio.change(tenant, actor, code, command))
    except ValueError as error:
        raise ProfileError(str(error)[:160]) from None

