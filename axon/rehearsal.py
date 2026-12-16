"""Run the installed handlers on a synthetic draft. Never commit or dispatch a test chat."""
from dataclasses import replace
from uuid import uuid4

from django.db import transaction

from architecture.profiles.validator import keys, require
from .core import reasoning
from .core.common import Conflict, digest
from .models import Case, Conversation, Customer, KnowledgeEdition, Message, Profile, ProfileVersion
from .registry import turn_class
from .studio import validate
from .workflow import Pending


def prepare(obj, actor):
    # Independent rows also isolate the profile locks used for live terms.
    # No deployment hook, credential, real customer, grants or actual channel.
    tenant = obj.tenant
    profile = Profile.objects.create(tenant=tenant, code="trial_" + uuid4().hex, draft=obj.draft)
    version = ProfileVersion.objects.create(tenant=tenant, profile=profile, number=1,
        config=obj.draft, digest=digest(obj.draft), published_by=actor)
    profile.active = version
    profile.save(update_fields=["active"])
    edition = KnowledgeEdition.objects.filter(tenant=tenant, profile=obj).order_by("-number").first()
    if edition:
        KnowledgeEdition.objects.create(tenant=tenant, profile=profile, number=edition.number,
            digest=edition.digest, entries=edition.entries, published_by=actor)
    customer = Customer.objects.create(tenant=tenant, name="Тестовое обращение")
    chat = Conversation.objects.create(tenant=tenant, customer=customer, version=version)
    engine = turn_class(obj.draft)
    Case.objects.create(tenant=tenant, conversation=chat, stage=engine.initial(obj.draft))
    return chat, engine, (edition.number if edition else None)


def simulate(chat, engine, text, proposal=None):
    data = {"event_id": str(uuid4()), "action": "message", "text": text}
    turn = engine(chat, None, data)
    require(proposal is None or not turn.simulator, "proposals_require_model_profile")
    source = "legacy_simulator" if turn.simulator else "model_disabled_in_preview"
    verification_required = False
    result = turn.run()
    require(proposal is None or isinstance(result, Pending), "unexpected_proposal")
    if isinstance(result, Pending):
        if proposal is None:
            # Even opted-in organizations cannot call providers inside a preview.
            resolved = replace(result, external=False).resolve()
        else:
            # Never accept a context, an authorization, or a pre-validated patch
            # from the editor. Rebuild the packet at each step of the trial.
            source = "scripted_proposals"
            checked = reasoning.checked(result.context, proposal, 1)
            verification_required = bool(reasoning.uncertain_changes(
                result.context, proposal["changes"], result.priced))
            resolved = (result.turn_id, checked, source, {"calls": [], "external_cost": 0, "elapsed_ms": 0})
        turn = engine(chat, None, data)
        result = turn.run(resolved)
    reason = turn.state.reason
    trace = turn.trace
    offer = result.get("offer")
    context = turn.context() if result["mode"] == "auto" else None
    notification = Message.objects.filter(tenant=chat.tenant, conversation=chat, author="system",
        event_id=turn.event_id + "/system").values_list("body", flat=True).first()
    return {
        "engine": source, "verification_required": verification_required,
        "mode": result["mode"], "stage": result["stage"], "revision": result["revision"],
        "fields": turn.facts(), "reply": result.get("reply"), "asked": trace.get("asked"),
        "missing": result.get("missing", context["missing"] if context else []),
        "reason": reason or result.get("reason"), "notification": notification,
        "interpretation": trace.get("interpretation"), "knowledge": result.get("knowledge"),
        "date_hint": trace.get("date_hint"), "awaiting_year": "dates" in turn.case.focus,
        "recheck": turn.case.focus.get("recheck", []),
        "calculation": ({k: offer[k] for k in ("total", "currency", "rate_id", "simulation")}
                        if offer else None),
    }


def preview(obj, actor, data):
    keys(data, {"action", "revision", "messages"} | (data.keys() & {"proposals"}), "test_chat")
    if type(data["revision"]) is not int or data["revision"] != obj.draft_revision:
        raise Conflict("stale_draft")
    messages = data["messages"]
    require(type(messages) is list and 1 <= len(messages) <= 20
            and all(type(m) is str and m.strip() and len(m) <= 8000 for m in messages), "messages")
    proposals = data.get("proposals")
    if "proposals" in data:
        require(type(proposals) is list and len(proposals) == len(messages), "proposals")
        for i, proposal in enumerate(proposals):
            keys(proposal, ("intent", "changes", "ask"), f"proposals[{i}]")
    validate(obj.code, obj.draft)
    steps = []
    with transaction.atomic():
        try:
            chat, engine, knowledge = prepare(obj, actor)
            for i, text in enumerate(messages):
                if proposals is None:
                    result = simulate(chat, engine, text)
                else:
                    try:
                        result = simulate(chat, engine, text, proposals[i])
                    except ValueError:
                        raise ValueError(f"proposals[{i}]") from None
                steps.append(result)
                if result["mode"] != "auto":
                    break
        finally:
            transaction.set_rollback(True)
    return {"simulation": True, "engine": steps[0]["engine"],
            "revision": obj.draft_revision, "digest": digest(obj.draft),
            "knowledge": knowledge, "steps": steps, "skipped": len(messages) - len(steps)}
