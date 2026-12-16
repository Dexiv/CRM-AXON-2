"""Optional request flow for businesses that issue verified quotes."""
from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone

from architecture import gate
from architecture.memory import reducer
from architecture.profiles.validator import guest_count_conflict, require, valid_value
from .. import studio
from ..core.common import Conflict
from ..models import Audit, CaseEvent, Offer, Operation
from ..workflow import Turn, canonical_id
from . import sales
from .sales import basis


def values(state):
    return {k: v.value for k, v in state.fields.items()}


def load(chat, case):
    version = chat.version
    p = version.config["profile"]
    scope = reducer.Scope(str(chat.tenant_id), str(chat.pk), str(case.pk), p["id"], version.number)
    history = CaseEvent.objects.filter(tenant_id=chat.tenant_id, case=case).order_by("seq")
    state = reducer.replay(scope, (
        (reducer.Event(scope, row.event_id, row.seq, row.kind, row.payload),
         int(row.recorded_at.timestamp())) for row in history), p)
    if (state.seq, state.mode, values(state)) != (case.revision, chat.mode, case.fields):
        raise Conflict("projection_mismatch")
    return state


def visible(offer):
    return {**offer.evidence["item"], "rate_id": offer.evidence["rate_id"],
            "calculation": offer.evidence["calculation"],
            "currency": offer.currency, "expires_at": offer.expires_at, "id": offer.id,
            "simulation": True}


def verified(offer, active, rates, facts):
    evidence = offer.evidence
    return (evidence["version"] == str(active.pk) and evidence["digest"] == active.digest
            and rates.get(evidence["rate_id"]) == evidence["item"]
            and evidence["calculation"] == basis(active.config, evidence["rate_id"], facts)
            and Decimal(evidence["item"]["total"]) == offer.total
            and offer.currency == active.config["profile"]["currency"])


def current_offer(chat, case, state):
    """Reconnect after a lost response without issuing a second offer."""
    if case.stage != "offered" or not state.offer_id:
        return None
    active = studio.current(chat.tenant, chat.version)
    now = timezone.now()
    if not reducer.live_offer(state, int(now.timestamp())):
        return None
    offer = Offer.objects.get(tenant=chat.tenant, case=case, pk=state.offer_id)
    try:
        rates, _ = sales.options(studio.live_config(chat.version, active), values(state),
                                  sales.confirmed(active, chat.customer), timezone.localdate(now).isoformat())
    except (ValueError, Conflict):
        return None
    return visible(offer) if verified(offer, active, rates, values(state)) else None


def quote_text(offer):
    item = offer.evidence["item"]
    calc = offer.evidence["calculation"]
    if calc["unit"] == "participant":
        scope = f"Участников — {calc['quantity']}."
        if calc["session"]:
            scope += f" Код занятия — {calc['session']}."
    elif calc["unit"] in ("night", "package"):
        scope = (f"Заезд {calc['check_in']}, выезд {calc['check_out']}. "
                 f"Ночей — {calc['nights']}, номеров — {calc['rooms']}, взрослых — {calc['adults']}.")
        if calc["children_ages"] == "none":
            scope += " Без детей."
    else:
        raise ValueError("unknown_quote_unit")
    return (f"Тестовый расчёт. {item['label']}. {scope} Итого {item['total']} {offer.currency}. "
            f"{item['terms'].rstrip('.')}. Можно отправить заявку на проверку.")


def delivery_allowed(chat, msg):
    """Called with the chat locked. Never authorize a price from its text alone."""
    if (msg.tenant_id != chat.tenant_id or msg.conversation_id != chat.pk
            or msg.author != "assistant" or chat.mode != "auto" or chat.pending_input):
        return False
    # The offer event and the generated message share a command ID. Both are immutable.
    command, separator, author = msg.event_id.rpartition("/")
    if not command or not separator or author != "assistant":
        return False
    case = chat.cases.filter(tenant_id=chat.tenant_id, number=msg.case_number).first()
    if case is None:
        return False
    event = CaseEvent.objects.filter(tenant_id=chat.tenant_id, case=case, kind="offer",
                                     event_id=command + "/offer").first()
    if not event:
        # Clarifications are not quotes and must work without a pricing source.
        return True
    try:
        state = load(chat, case)
        if state.offer_id != event.payload["offer_id"]:
            return False
        live = current_offer(chat, case, state)
        if not live or live.get("simulation") is not False:
            return False
        offer = Offer.objects.get(tenant_id=chat.tenant_id, case=case, pk=state.offer_id)
        return (offer.evidence.get("source") not in (None, "", "fixture")
                and msg.body == quote_text(offer))
    except (ValueError, Conflict, Offer.DoesNotExist):
        return False


class SalesTurn(Turn):
    priced = True

    @staticmethod
    def initial(config):
        return "intake"

    guest = {"quote": ({"fields", "rate_id"}, set()), "accept": ({"fields"}, {"offer_id"})}
    staff = {"grant": (set(), {"entitlement", "enabled", "reason"})}

    def restore(self):
        return load(self.chat, self.case)

    def submission_record(self, operations):
        record = next((op for op in operations if op.kind == "request" and op.state == "succeeded"), None)
        if record and record.receipt == str(self.case.pk):
            return record, "consent", "accept", {"offer_id": str(record.offer_id)}

    def facts(self):
        return values(self.state)

    def issued_selection(self, offer_id, *, withdrawn=False):
        """The issued offer is the durable record of an explicit catalogue choice."""
        offer = Offer.objects.get(tenant=self.tenant, case=self.case, pk=offer_id)
        # Older offers do not record how their rate was chosen. Requiring a
        # new selection prevents an implicit change during an upgrade.
        selection = offer.evidence.get("selection", {"reselect": True})
        if selection is None and withdrawn:
            return {"id": offer.evidence["rate_id"], "version": offer.evidence["version"],
                    "at": int(offer.created_at.timestamp()), "explicit": False}
        return selection

    def record_fields(self, patch, *, explicit=None):
        previous = self.state.fields
        previous_offer = self.state.offer_id
        self.event("fields", patch)
        # An omitted category is normally unrestricted. Withdrawing a known
        # category must not offer the same room again via the cheapest rate.
        if "category" in previous and "category" not in self.state.fields:
            self.case.focus["required_choice"] = "category"
        # Ignore internal resets (e.g. an invalid date) when looking for a
        # withdrawal. Only explicit nulls in a model proposal or form count.
        withdrawn = (previous_offer is not None and self.state.offer_id is None and explicit is not None
                     and any(key in previous and value is None for key, value in explicit.items()))
        if previous_offer and self.action != "accept":
            selection = self.issued_selection(previous_offer, withdrawn=withdrawn)
            if selection is not None:
                self.case.focus["pending_rate"] = selection
        # A changed product requires a fresh selection even if the customer
        # later changes back. A new explicit choice can follow below.
        if "pending_rate" in self.case.focus and any(
                key in previous and previous[key] != self.state.fields.get(key)
                for key in ("category", "service", "kind", "session_id")):
            self.case.focus["pending_rate"] = {"reselect": True}
        # A fresh explicit value (including the same count) answers the question.
        # Cleared fields are handled by the profile's normal required-field rules.
        remaining = [k for k in self.case.focus.pop("recheck", ())
                     if k in self.state.fields and k not in patch]
        if remaining:
            self.case.focus["recheck"] = remaining

    def reconcile_total(self, patch):
        # Only a reply to a delivered conflict question can reopen the breakdown.
        if (self.simulator or not isinstance(patch, dict) or type(patch.get("guest_count")) is not int
                or self.asked(self.context()) != ["guest_count"]):
            return patch
        facts, specs = self.facts(), self.state.specs
        if not guest_count_conflict(facts, specs):
            return patch
        components = ("adults", "children_ages")
        if any(patch.get(k) is not None and not valid_value(specs[k], patch[k]) for k in components):
            return patch  # The normal field validator rejects malformed form input.
        updated = {k: v for k, v in (facts | patch).items() if v is not None}
        supplied = {k: v for k, v in patch.items() if v is not None}
        if patch["guest_count"] != facts["guest_count"]:
            # A correction of just the total can also reconcile a partial party.
            # Carry its known component in the event so old events replay unchanged.
            known = {k: facts[k] for k in components if k in facts}
            if len(known) == 1 and known.keys().isdisjoint(patch) and not guest_count_conflict(updated, specs):
                return {**patch, **known}
            return patch
        if not guest_count_conflict(updated, specs) or guest_count_conflict(supplied, specs):
            return patch
        # Reaffirmed total, possibly alongside dates, category or a new component.
        # Never drop an explicit correction or infer an absent child from arithmetic.
        return {**patch, **{k: None for k in components if k in facts and k not in patch}}

    def needed(self):
        # A previously unknown product cannot fall back to a cheaper alternative
        # just because its identifier was optional in the original request.
        required = self.case.focus.get("required_choice")
        needs = list(dict.fromkeys([*self.case.focus.get("recheck", ()), *sales.missing(self.state)]))
        if required and required not in self.state.fields and required not in needs:
            needs.insert(0, required)
        return needs

    def context(self):
        if self.case.stage == "requested":
            return None
        facts = self.facts()
        for key in self.case.focus.get("recheck", ()):
            facts.pop(key, None)
        lexicon = None
        if self.simulator:
            from ..lab import phrases
            lexicon = phrases.vocabulary(self.chat.version.config.get("phrases"), sales.language(self.profile))
        return {"fields": self.profile["fields"], "facts": facts,
                "missing": self.needed(), "lexicon": lexicon,
                "today": timezone.localdate(self.now),
                "private": {k for k in self.state.specs if k == "contact" or k.startswith("custom_")}}

    def apply_consultation(self, key, patch):
        # All projections happen before writing. A topic is not a product
        # selection. Never allow fallback pricing of an undecided option.
        if self.case.stage != "intake":
            raise ValueError("not_in_intake")
        choice = self.state.specs[key]["type"] == "choice"
        previous = self.case.focus.get("required_choice")
        if choice and previous and previous != key and key not in sales.missing(self.state):
            raise ValueError("ambiguous_selection")
        if patch:
            validated, hint = sales.validated_patch(self.state, patch, timezone.localdate(self.now))
            candidate = self.project("fields", validated)
            if (hint or values(candidate) != self.facts() | patch or not sales.missing(candidate)):
                raise ValueError("not_independent")
            self.record_fields(validated, explicit=patch)
            if previous in patch:
                self.case.focus.pop("required_choice", None)
        if choice and key in self.state.fields:
            self.case.focus["recheck"] = [key]
        elif choice and key not in sales.missing(self.state):
            self.case.focus["required_choice"] = key

    def clarify_once(self, hint=None):
        needs = self.needed()
        if not needs or not (self.next_question or hint) or self.case.focus.get("clarified"):
            self.handoff("unresolved_request")
            return
        self.case.focus["clarified"] = True
        self.extra["missing"] = needs
        self.message("assistant", " ".join(part for part in (hint, self.question(needs)) if part))

    def on_proposal(self, proposal):
        if self.simulator and proposal and proposal.dates:
            from ..lab.sales_dialogue import defer_dates
            defer_dates(self, proposal.dates, proposal.patch)
            return
        dates = self.case.focus.pop("dates", None)
        if (proposal and proposal.intent == "clarify" and self.case.stage == "intake"
                and not self.state.offer_id):
            if self.simulator:
                from ..lab.sales_dialogue import clarify
                return clarify(self, proposal)
            return self.clarify_once()
        if not proposal or proposal.intent != "update":
            reason = proposal.reason if proposal and proposal.intent == "handoff" else "free_text"
            self.handoff(reason)
            return
        if not self.simulator and self.state.offer_id:
            previous = self.facts()
            if all(previous.get(k) == v for k, v in proposal.patch.items()):
                # A restatement alone cannot justify a replacement quote or extend its expiry.
                self.handoff("unresolved_offer_change")
                return
        self.active = studio.current(self.tenant, self.chat.version)
        self.now = timezone.now()
        try:
            patch = proposal.patch
            if self.simulator:
                from ..lab.sales_dialogue import legacy_values
                patch = legacy_values(patch)
            patch, hint = sales.validated_patch(self.state, patch, timezone.localdate(self.now))
            patch = self.reconcile_total(patch)
            candidate = self.project("fields", patch)
            if proposal.dismissed and (hint or values(candidate) != self.facts() | proposal.patch
                                       or proposal.dismissed not in sales.missing(candidate)):
                self.handoff("verification_failed")
                return
        except ValueError:
            self.handoff("inconsistent_fields")
            return
        if not self.simulator and candidate.fields == self.state.fields:
            # Only an explicit recheck can make a repeated value new evidence.
            if self.state.offer_id:
                self.handoff("unresolved_offer_change")
                return
            if not any(patch.get(key) is not None for key in self.case.focus.get("recheck", ())):
                return self.clarify_once(hint)
        if not self.simulator and self.review_resets(values(candidate), self.context()["private"]):
            return
        self.record_fields(patch, explicit=None if self.simulator else proposal.patch)
        if (self.simulator and dates and not set(dates["keys"]).intersection(patch)
                and dates["revision"] + 1 == self.state.seq
                and 0 <= int(self.now.timestamp()) - dates["at"] < 900
                and all(self.origin.get(k) == v for k, v in dates["source"].items())):
            self.case.focus["dates"] = {**dates, "revision": self.state.seq, "prompt": self.event_id}
            self.extra["missing"] = self.needed()
            self.message("assistant", " ".join(x for x in (hint, "Уточните год для этих дат.") if x))
            return
        # First-phase input is already committed. If current terms no longer fit
        # the pinned contract, preserve accepted fields and finalize the handoff.
        before = self.state
        try:
            with transaction.atomic():
                self.quote(hint=hint)
        except (ValueError, Conflict):
            self.state = before
            self.case.stage = "intake"
            self.extra.clear()
            self.handoff("pricing_unavailable")

    def local_turn(self, context, text):
        from ..lab.sales_dialogue import local_turn
        return local_turn(self, context, text)

    def project(self, kind, payload):
        row = reducer.Event(self.state.scope, self.event_id + "/" + kind, self.state.seq + 1,
                            kind, payload)
        return reducer.apply(self.state, row, now=int(self.now.timestamp()))

    def detail(self):
        result = {"offer": None if self.chat.pending_input else current_offer(self.chat, self.case, self.state),
                  "recheck": self.case.focus.get("recheck", [])}
        if self.actor:
            result.update(
                entitlements=sales.confirmed(studio.current(self.tenant, self.chat.version), self.chat.customer),
                offer_history=list(Offer.objects.filter(tenant=self.tenant, case=self.case)
                                   .order_by("-created_at").values(
                                       "id", "evidence", "expires_at", "currency", "total")[:20]),
                operations=list(Operation.objects.filter(tenant=self.tenant, case=self.case).values(
                    "kind", "state", "created_at", "id", "offer_id")))
        return result

    def execute(self):
        self.active = studio.current(self.tenant, self.chat.version)
        self.now = timezone.now()
        if self.action in ("quote", "accept"):
            if self.chat.mode != "auto" or self.case.stage == "requested":
                raise Conflict("automation_stopped")
            dates = self.recent("dates") if self.simulator else None
            if "fields" in self.data:
                fields = self.data["fields"]
                self.record_fields(self.reconcile_total(fields) if self.action == "quote" else fields,
                                   explicit=fields)
            if self.action == "quote":
                if "rate_id" in self.data:
                    self.select_rate(self.data["rate_id"])
                if dates and not set(dates["keys"]).intersection(self.data.get("fields", {})):
                    dates["revision"] = self.state.seq
                    self.extra["missing"] = self.needed()
                    self.message("client", "Подобрать вариант")
                    self.message("assistant", "Для расчёта нужен год поездки.")
                    return
                self.quote()
            else:
                self.accept()
        elif self.action == "grant":
            self.grant()

    def grant(self):
        if self.actor.role != "admin":
            raise PermissionDenied
        key, enabled, reason = (self.data[k] for k in ("entitlement", "enabled", "reason"))
        require(type(key) is str and type(enabled) is bool and type(reason) is str
                and reason.strip() and len(reason) <= 200, "grant")
        previous = self.customer.entitlements
        grants = [g for g in previous if isinstance(g, dict) and g.get("key") != key]
        scopes = sales.grant_scopes(self.active)
        if enabled:
            require(key in scopes, "grant")
            grants.append({"key": key, "scope": scopes[key]})
        else:
            require(any(isinstance(g, dict) and g.get("key") == key for g in previous), "grant")
        self.customer.entitlements = grants
        self.customer.save(update_fields=["entitlements"])
        Audit.objects.create(tenant=self.tenant, actor=self.actor, topic="customer.grant", payload={
            "customer": str(self.customer.pk), "entitlement": key, "enabled": enabled, "reason": reason,
            "version": str(self.active.pk), "scope": scopes.get(key)})

    def rates(self):
        return sales.options(studio.live_config(self.chat.version, self.active),
                              values(self.state), sales.confirmed(self.active, self.customer),
                              timezone.localdate(self.now).isoformat())

    def select_rate(self, requested):
        """Remember only a catalogue key, never an amount or untrusted input."""
        require(type(requested) is str and len(requested) <= 96 and requested.strip(), "rate")
        if requested in self.active.config["catalog"]:
            self.case.focus["pending_rate"] = {
                "id": requested, "version": str(self.active.pk), "at": int(self.now.timestamp()),
                "explicit": True}
        else:
            self.case.focus["pending_rate"] = {"reselect": True}

    @property
    def collection_steps(self):
        return self.chat.version.config.get("assistant", {}).get("collection_steps", ())

    def remember_question(self, keys):
        super().remember_question(keys)
        for step in self.collection_steps:
            if self.trace.get("asked") in step["fields"]:
                self.trace["collection_stage"] = step["id"]
                break

    def question(self, needs):
        if not needs:
            return ""
        if "guest_count" in needs and "guest_count" in self.state.fields:
            self.remember_question(["guest_count"])
            question = self.question_text(["guest_count"], "Сколько всего гостей приедет?")
            if not {"adults", "children_ages"} <= self.state.fields.keys():
                return "Общее число гостей не совпадает с возможным составом группы. " + question
            return "Общее число гостей не совпадает с числом взрослых и детей. " + question
        if self.case.focus.get("required_choice") == needs[0]:
            self.set_aside.discard(needs[0])
            self.remember_question(needs[:1])
            spec = self.state.specs[needs[0]]
            choices = ", ".join(spec["values"][:5])
            return self.question_text(needs[:1], f"Что указать в поле «{spec['title']}»? Варианты — {choices}.")
        priority = (*self.case.focus.get("recheck", ()), *self.pending_dates, self.dispute)
        candidates = sales.collection_candidates(self.state, needs, self.collection_steps, priority)
        keys = self.select_questions(candidates, 2)
        self.remember_question(keys)
        labels = [self.state.specs[k]["title"] for k in keys]
        return self.question_text(keys, "Уточните, пожалуйста, " + " и ".join(f"«{t}»" for t in labels) + ".")

    def quote(self, *, hint=None):
        selection = self.case.focus.get("pending_rate")
        if selection is None and self.state.offer_id and "fields" not in self.data:
            selection = self.issued_selection(self.state.offer_id)
        required = self.case.focus.get("required_choice")
        recheck = self.case.focus.get("recheck")
        expected_total = self.case.focus.get("party_total")
        self.case.focus = {"required_choice": required} if required and required not in self.state.fields else {}
        if selection is not None:
            # Expiry and republication require a fresh choice, never a fallback
            # to the cheapest alternative. Clarifications do not extend the TTL.
            if (selection.get("version") != str(self.active.pk)
                    or not 0 <= int(self.now.timestamp()) - selection["at"] < 900):
                selection = {"reselect": True}
            self.case.focus["pending_rate"] = selection
        if recheck:
            self.case.focus["recheck"] = recheck
        if expected_total and self.simulator:
            from ..lab import stay_context
            actual = stay_context.confirmed_total(self.facts())
            if actual is None:
                self.case.focus["party_total"] = expected_total
            elif actual != expected_total:
                self.case.focus["recheck"] = list(dict.fromkeys(
                    [*(recheck or ()), "adults", "children_ages"]))
                self.trace["party_conflict"] = {"expected": expected_total, "actual": actual}
                hint = f"Сначала гостей было {expected_total}, по новым данным получается {actual}."
        if self.action != "message":
            self.message("client", "Подобрать вариант")
        if self.state.offer_id:
            self.event("invalidate", {"offer_id": self.state.offer_id})
        self.case.stage = "intake"
        needs = self.needed()
        if needs or hint:
            self.extra["missing"] = needs
            question = self.question(needs)
            self.message("assistant", " ".join(part for part in (hint, question) if part))
            return
        # This extension currently has only a simulator. Even a negative result
        # would be an inventory claim if it reached a real messaging channel.
        if self.external_channel:
            self.handoff("pricing_unavailable")
            return
        stage = sales.quote_stage(self.profile, values(self.state))
        rates, reason = self.rates()
        chosen = selection.get("id") if selection is not None else None
        if not rates or (selection is not None and chosen not in rates):
            if reason in ("source_unavailable", "campaign_conflict"):
                self.extra["reason"] = "source_unavailable"
                self.handoff(reason)
                return
            self.extra["reason"] = reason if reason in ("package_dates", "sales_closed") else "no_match"
            if selection is not None and self.extra["reason"] == "no_match":
                self.message("assistant", "Не удалось проверить выбранный тариф. "
                             "Выберите тариф заново или обратитесь к сотруднику.")
                return
            self.message("assistant", {
                "package_dates": "На эти даты действуют пакетные условия. Уточните даты заезда и выезда.",
                "sales_closed": "Продажи пакета закрыты. Подберём другие даты?",
            }.get(self.extra["reason"], "Подтверждённого варианта нет. Уточним запрос или позовём сотрудника?"))
            return
        chosen = chosen or min(rates, key=lambda k: (Decimal(rates[k]["total"]), k))
        item = rates[chosen]
        config = self.active.config
        policy = config["policy"] or {"campaigns": []}
        rule = next((r for r in policy["campaigns"] if chosen in r["rates"]), {})
        calculation = basis(config, chosen, values(self.state))
        if Decimal(calculation["amount"]) * calculation["quantity"] != Decimal(item["total"]):
            raise Conflict("calculation_mismatch")
        # Pending selections from 0.17 have no origin flag. Preserve them
        # conservatively and keep the original time, even after a new quote.
        binding = selection if selection and selection.get("explicit", True) else None
        offer = Offer.objects.create(tenant=self.tenant, case=self.case, total=Decimal(item["total"]),
                                     currency=self.profile["currency"], expires_at=self.now + timedelta(minutes=5),
                                     evidence={"source": "fixture", "version": str(self.active.pk),
                                               "selection": binding,
                                               "campaign": rule.get("id"), "grant": rule.get("entitlement"),
                                               "calculation": calculation,
                                               "digest": self.active.digest, "item": item, "rate_id": chosen,
                                               "based_on": self.state.seq, "observed": self.now.isoformat()})
        self.event("offer", {"offer_id": str(offer.id), "based_on": self.state.seq,
                             "expires_at": int(offer.expires_at.timestamp())})
        self.case.stage = stage
        self.case.focus.pop("pending_rate", None)
        self.extra.update(offer=visible(offer), choices=sorted(rates),
                          missing=reducer.missing(self.state, "request"))
        self.message("assistant", quote_text(offer))

    def accept(self):
        oid = canonical_id(self.data["offer_id"])
        if oid != self.state.offer_id or not reducer.live_offer(self.state, int(self.now.timestamp())):
            raise Conflict("offer_expired_or_replaced")
        require(not reducer.missing(self.state, "request"), "missing_fields")
        offer = Offer.objects.get(tenant=self.tenant, case=self.case, pk=oid)
        rates, _ = self.rates()
        if not verified(offer, self.active, rates, values(self.state)):
            raise Conflict("recheck_required")
        self.event("consent", {"offer_id": oid})
        intent = gate.submit(self.state, self.profile, self.case.stage, now=int(self.now.timestamp()),
                             verified_offer_id=oid, verified_seq=self.state.seq,
                             permitted=frozenset({"request"}))
        op = Operation.objects.create(tenant=self.tenant, case=self.case, offer=offer, kind="request",
                                      state="succeeded", action_key=self.key, receipt=str(self.case.pk))
        self.case.stage = intent.next_stage
        self.customer.contacts = {"contact": self.state.fields["contact"].value}
        self.customer.save(update_fields=["contacts"])
        self.extra["operation"] = str(op.pk)
        self.message("client", "Согласен отправить заявку")
        self.message("assistant", "Заявка передана на рассмотрение. Подтверждения бронирования пока нет.")
