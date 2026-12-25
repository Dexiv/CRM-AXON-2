"""Versioning and publishing. Only registered process types can be selected by data."""
from django.conf import settings
from django.db import connection

from architecture.profiles import validator
from .registry import service, template
from .core.common import Conflict, digest
from .models import Profile, ProfileVersion, Audit


def validate(code, config):
    if isinstance(config, dict) and "phrases" in config and not settings.AXON_SIMULATOR:
        raise ValueError("legacy_phrases_require_migration")
    service(config).validate(code, config)
    if "assistant" in config:
        from .knowledge import normalize, static_answer
        for topic in config["assistant"].get("guides", {}).values():
            for text in topic["answers"].values():
                if not static_answer(normalize(text)):
                    raise ValueError("unsafe_guide")
        for group in ("questions", "followup_questions"):
            for question in config["assistant"].get(group, {}).values():
                if not static_answer(normalize(question)):
                    raise ValueError("unsafe_question")
        for row in config["assistant"].get("question_translations", {}).values():
            for question in row.values():
                if not static_answer(normalize(question)):
                    raise ValueError("unsafe_question")


def script_on_terms(script, active):
    config = {**active.config, "profile": script.config["profile"]}
    for key in ("phrases", "assistant", "pipeline"):
        config.pop(key, None)
        if key in script.config:
            config[key] = script.config[key]
    return config


def change(tenant, actor, code, data):
    """Caller authorized an admin and opened an atomic transaction."""
    validator.string(code, validator.ID, "code")
    action = data.get("action")
    props = {"create": "template", "save": "config", "publish": None, "rollback": "number"}
    validator.require(isinstance(action, str) and action in props, "action")
    validator.keys(data, ["action", "revision"] + ([props[action]] if props[action] else []), "body")
    if action == "create":
        obj, made = Profile.objects.get_or_create(tenant=tenant, code=code)
        if not made:
            raise Conflict("already_exists")
    else:
        obj = Profile.objects.select_for_update().get(tenant=tenant, code=code)
    if type(data["revision"]) is not int or data["revision"] != obj.draft_revision:
        raise Conflict("stale_draft")
    if action == "create":
        obj.draft = template(data["template"], code)
    elif action == "save":
        obj.draft = data["config"]
    elif action == "rollback":
        validator.require(type(data["number"]) is int and 1 <= data["number"] < 2**31, "number")
        old = ProfileVersion.objects.get(tenant=tenant, profile=obj, number=data["number"])
        # Rolling back a conversation script must never reopen closed sales.
        obj.draft = script_on_terms(old, obj.active)
    validate(code, obj.draft)
    if obj.active_id and (service(obj.active.config) != service(obj.draft) or
                          service(obj.draft).service_id(obj.active.config) != service(obj.draft).service_id(obj.draft)):
        raise ValueError("adapter_change")
    if action in ("publish", "rollback"):
        obj.active = ProfileVersion.objects.create(
            tenant=tenant, profile=obj, published_by=actor, config=obj.draft,
            number=(obj.active.number + 1 if obj.active_id else 1), digest=digest(obj.draft))
    obj.draft_revision += 1
    obj.save()
    Audit.objects.create(tenant=tenant, actor=actor, topic="profile." + action, payload={
        "code": code, "digest": digest(obj.draft), "revision": obj.draft_revision,
        "active": obj.active.number if obj.active_id else None, "from": data.get("number")})
    return obj


def current(tenant, pinned):
    # Multiple chats can read in parallel. A publication waits for the decision.
    with connection.cursor() as cursor:
        cursor.execute("SELECT active_id FROM axon_profile WHERE tenant_id=%s AND id=%s FOR SHARE",
                       [tenant.id, pinned.profile_id])
        active_id, = cursor.fetchone()
    active = ProfileVersion.objects.get(tenant=tenant, id=active_id)
    return active


def live_config(pinned, active):
    config = script_on_terms(pinned, active)
    try:
        validate(config["profile"]["id"], config)
    except ValueError:
        raise Conflict("profile_changed") from None
    return config

