"""Read-only what-if pricing for a submitted web request. No offer or consent."""
from decimal import Decimal

from django.core.exceptions import ObjectDoesNotExist
from django.utils import timezone

from architecture.memory import reducer
from .. import aftercare_state, studio
from ..core.common import Conflict, digest
from ..deals import locked_submission
from ..models import Customer, Offer
from ..registry import turn_class
from . import sales


def estimate(chat, case, patch):
    """Caller holds the conversation and case locks in a tenant transaction.

    Return internal evidence. Only the simulated total and currency are for
    display. A missing estimate does not establish that inventory is sold out.
    """
    if (chat.mode != "auto" or chat.pending_input or case.stage != "requested"
            or type(patch) is not dict or not patch or None in patch.values()
            or hasattr(chat, "channel_thread")):
        return None
    try:
        adapter = turn_class(chat.version.config)
        if not adapter.priced:
            return None
        return _estimate(adapter(chat, None, case=case), patch)
    except (Conflict, ValueError, ObjectDoesNotExist):
        return None


def _accepted(chat, case):
    aftercare_state.available(case)
    operations, proof = locked_submission(chat, case, None)
    if not proof:
        return None
    request = next(op for op in operations if str(op.pk) == proof["record"])
    offer = Offer.objects.get(tenant=chat.tenant, case=case, pk=request.offer_id)
    evidence = offer.evidence
    if (not isinstance(evidence, dict) or evidence.get("source") != "fixture" or not evidence.get("version")
            or not evidence.get("digest") or "selection" not in evidence
            or not isinstance(evidence.get("item"), dict) or evidence["item"].get("total") != str(offer.total)):
        return None
    return offer


def _estimate(turn, patch):
    chat, case = turn.chat, turn.case
    private = turn.hidden | turn.private_inputs()
    if private.intersection(patch):
        return None
    offer = _accepted(chat, case)
    if not offer:
        return None

    # Mirror aftercare.replacement's two field events without creating a child,
    # inheriting a contact, or running a turn that can persist messages.
    turn.customer = Customer.objects.select_for_update().get(tenant=chat.tenant, pk=chat.customer_id)
    turn.active = studio.current(chat.tenant, chat.version)
    turn.now = timezone.now()
    scope = reducer.Scope(str(chat.tenant_id), str(chat.pk), "preview", turn.profile["id"], chat.version.number)
    known = {k: v for k, v in case.fields.items() if k not in private}
    state = reducer.start(scope, turn.profile)
    state = reducer.apply(state, reducer.Event(scope, "seed", 1, "fields", known))
    turn.state = reducer.apply(state, reducer.Event(scope, "change", 2, "fields", patch))
    checked, hint = sales.validated_patch(state, patch, timezone.localdate(turn.now))
    facts = turn.facts()
    if (hint or checked != patch or facts == known or sales.missing(turn.state)
            or any(facts.get(k) != v for k, v in patch.items())):
        return None
    sales.quote_stage(turn.profile, facts)
    rates, _ = turn.rates()
    if not rates or turn.active.digest != digest(turn.active.config):
        return None

    chosen = _choose(turn, offer.evidence, known, facts, rates)
    if chosen is None:
        return None
    total = rates[chosen]["total"]
    calculation = sales.basis(turn.active.config, chosen, facts)
    if (offer.currency != turn.profile["currency"] or
            Decimal(calculation["amount"]) * calculation["quantity"] != Decimal(total)):
        return None
    policy = turn.active.config["policy"] or {"campaigns": []}
    rule = next((r for r in policy["campaigns"] if chosen in r["rates"]), {})
    return dict(kind="estimate", case=str(case.pk), offer=str(offer.pk), source="fixture",
                difference=str(Decimal(total) - offer.total),
                version=str(turn.active.pk), digest=turn.active.digest, observed=turn.now.isoformat(),
                rate_id=chosen, calculation=calculation, campaign=rule.get("id"), grant=rule.get("entitlement"),
                total=total, currency=turn.profile["currency"], simulation=True)


def _choose(turn, evidence, known, facts, rates):
    # Match SalesTurn.record_fields and quote. An explicit choice must still
    # apply to this product and publication, within its original 15 minutes.
    selection = evidence["selection"]
    if selection is None:
        return min(rates, key=lambda k: (Decimal(rates[k]["total"]), k))
    if (not isinstance(selection, dict) or selection.get("version") != str(turn.active.pk)
            or type(selection.get("at")) is not int
            or not 0 <= int(turn.now.timestamp()) - selection["at"] < 900
            or type(selection.get("id")) is not str or selection["id"] != evidence.get("rate_id")
            or selection["id"] not in rates
            or any(k in known and known[k] != facts.get(k)
                   for k in ("category", "service", "kind", "session_id"))):
        return None
    return selection["id"]
