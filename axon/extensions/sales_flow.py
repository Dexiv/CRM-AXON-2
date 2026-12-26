"""Optional request flow for businesses that issue verified quotes."""
from datetime import date, timedelta
from dataclasses import replace
from decimal import Decimal

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone

from architecture import gate
from architecture.memory import reducer
from architecture.profiles.validator import guest_count_conflict, require, valid_value
from .. import aftercare_state, studio, quote_policy
from ..core.common import Conflict
from ..core.reply_style import amount
from ..models import Audit, CaseEvent, Customer, Offer, Operation
from ..workflow import Turn, canonical_id, closed_at
from . import sales, hotel_voice, question_voice
from . import session_comparison, session_voice
from .session_voice import preview as _session_preview_text
from .sales import basis


def date_question(prompt, *, pending):
    """Split the legacy starter prompt at display time, leaving pinned versions intact."""
    if prompt == "Если день и месяц уже указали, достаточно года. Когда планируете заехать?":
        return "Какой год вы имеете в виду?" if pending else "Когда планируете заехать?"
    return prompt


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


def check_current(locked, offer):
    # Only new attempts need a live, freshly priced offer. Lookup always uses
    # the original ticket even when the quote has since expired.
    active = studio.current(locked.tenant, locked.chat.version)
    customer = Customer.objects.select_for_update().get(tenant=locked.tenant, pk=locked.chat.customer_id)
    now = timezone.now()
    config=studio.live_config(locked.chat.version, active)
    rates, _ = quote_policy.guard_rates(locked.tenant,config,locked.case.fields,
                    sales.confirmed(active,customer,locked.chat),timezone.localdate(now).isoformat(),sales.options,force=offer.evidence.get("inventory_scope")=="local_demo")
    if quote_policy.standard_preference(locked.tenant,locked.case) or offer.evidence.get("rate_preference")=="standard":
        rates,_=quote_policy.regular_only(config,rates,"no_match",locked.case.fields)
    if (now >= offer.expires_at or not verified(offer, active, rates, locked.case.fields)):
        raise Conflict("recheck_required")


def current_offer(chat, case, state):
    """Reconnect after a lost response without issuing a second offer."""
    if case.stage != "offered" or not state.offer_id or closed_at(chat) or aftercare_state.frozen_draft(case):
        return None
    active = studio.current(chat.tenant, chat.version)
    now = timezone.now()
    if not reducer.live_offer(state, int(now.timestamp())):
        return None
    offer = Offer.objects.get(tenant=chat.tenant, case=case, pk=state.offer_id)
    try:
        rates, _ = sales.options(studio.live_config(chat.version, active), values(state),
                                  sales.confirmed(active, chat.customer, chat), timezone.localdate(now).isoformat())
    except (ValueError, Conflict):
        return None
    return visible(offer) if verified(offer, active, rates, values(state)) else None


def _stay_scope(calc):
    return hotel_voice.stay_scope(calc, "ru")


def quote_text(offer, *, replacement=False, displayed_choice=False, estimate_only=False, language="ru", active=None):
    lang = language if language in ("en", "ky") else "ru"
    if offer.evidence["calculation"]["unit"] == "participant":
        return session_voice.quote(offer, lang, active=active, displayed_choice=displayed_choice,
                                   estimate_only=estimate_only, replacement=replacement)
    return hotel_voice.quote_text(offer, lang, active=active, replacement=replacement, estimate_only=estimate_only)


def delivery_allowed(chat, msg, trace=None):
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
        # Calendar prompts are not quotes, but may still cite a dated campaign.
        calendar = chat.version.config.get("assistant", {}).get("calendar", {})
        if calendar.get("events"):
            from .periods import event_delivery_allowed
            if trace is None:
                trace = Audit.objects.filter(tenant_id=chat.tenant_id, topic="case.command",
                                             payload__case=str(case.pk), payload__event=command
                                             ).values_list("payload", flat=True).first()
            if not trace or trace.get("case") != str(case.pk) or trace.get("event") != command:
                return False
            token = trace.get("calendar", {}).get("expressions", {}).get(calendar["start"], "")
            if token.startswith("@event."):
                return event_delivery_allowed(chat, token[7:], msg.body)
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
                and msg.body == quote_text(offer, displayed_choice=bool((trace or {}).get("displayed_choice")),
                                          language=(trace or {}).get("reply_language", "ru"),
                                          active=studio.current(chat.tenant, chat.version),
                                          estimate_only=bool((trace or {}).get("estimate_only"))))
    except (ValueError, Conflict, Offer.DoesNotExist):
        return False


class SalesTurn(Turn):
    priced = True
    replacement_quote = False

    def message(self, author, body):
        # A choice belongs to the last question only. Both phases of a client
        # turn must see it. A new question installs its own keys after delivery.
        if author != "client":
            from .comparisons import KEY
            self.case.focus.pop("draft_help", None)
            self.case.focus.pop("review_option", None)
            if "delivery_failure" in self.trace:
                session_comparison.interrupt(self)
            else:
                self.case.focus.get(KEY, {}).pop("choice", None)
                self.case.focus.get(KEY, {}).pop("priced", None)
                shown = self.case.focus.get("displayed_option")
                if shown and shown["event"] != self.event_id:
                    self.case.focus.pop("displayed_option")
        if author == "assistant" and "preview" in self.trace and session_comparison.KEY in self.case.focus:
            session_comparison.offer_review(self)
            if "choice_id" in self.extra and (lang := self.trace.get("repeated_preview")):
                body += session_comparison.review_hint(lang)
        super().message(author, body)

    def date_boundaries(self):
        if self.profile["adapter"] == "exely":
            return {"check_in": "start", "check_out": "end"}
        return {}

    @staticmethod
    def initial(config):
        return "intake"

    guest = {"quote": ({"fields", "rate_id", "choice_id"}, set()),
             "accept": ({"fields", "reuse_contact"}, {"offer_id"})}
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

    def private_inputs(self):
        return {s["id"] for s in self.profile["fields"] if s["id"] == "contact"
                or s["id"].startswith("custom_")}

    def validate_replacement(self, patch):
        """Exercise the adapter on a new request in memory, without a quote or consent."""
        hidden = self.hidden | self.private_inputs()
        known = {k:v for k,v in self.facts().items() if k not in hidden}
        scope = self.state.scope
        state = reducer.start(scope, self.profile)
        state = reducer.apply(state, reducer.Event(scope, "seed/fields", 1, "fields", known))
        checked, hint = sales.validated_patch(state, patch, timezone.localdate())
        require(not hint and checked == patch, "ambiguous_replacement")
        updated = reducer.apply(state, reducer.Event(scope, "change/fields", 2, "fields", patch))
        require(all(values(updated).get(k) == v for k,v in patch.items()), "invalid_replacement")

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
                "private": self.private_inputs()}

    def has_local_estimate(self):
        return super().has_local_estimate() or (
            self.case.stage == "intake" and session_comparison.KEY in self.case.focus
        )

    def model_packet(self, context, text):
        packet = super().model_packet(context, text)
        from . import periods
        periods.attach(self,packet)
        if reducer.live_offer(self.state, int(self.now.timestamp())):
            # No offer ID, price or acceptance capability crosses this boundary.
            packet["draft_quote"] = True
            periods.attach_duration(self, packet)
        elif self.case.stage == "intake" and not self.state.offer_id:
            # Capability to collect inputs is independent of source availability.
            # The quote path still checks the channel and requires a verified rate.
            packet["quote_intake"] = True
            if (session_comparison.KEY in self.case.focus and not packet["asked"]
                    and "participants" in packet["facts"] and (view := session_comparison.view(self))):
                packet["comparison"] = view
                if view["awaiting_quantity"]:
                    # This is the one explicit question actually shown to the
                    # customer. Bind a bare reply to a read-only comparison.
                    packet["asked"] = view["fields"]
            shown = self.recent("displayed_option")
            if (shown and not self.external_channel and not self.origin and not self.reply_event
                    and packet["asked"] == packet["missing"] == [shown["key"]]
                    and self.delivered_question(self.recent("question")) == shown["event"]):
                packet["single_option"] = shown["key"]
        if self.state.offer_id and self.case.stage == "offered":
            from . import comparisons
            comparisons.attach(self, packet)
            if packet.get("draft_quote") and self.case.focus.get("draft_help"):
                from .draft_help import pending
                if pending(self) and current_offer(self.chat, self.case, self.state):
                    packet["help_offered"] = True
        return packet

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

    def answer_read_only(self, proposal):
        # Resolve an answer to a hypothetical before applying CRM edit policy.
        return session_comparison.answer_pending(self, proposal)

    def on_proposal(self, proposal):
        if proposal and proposal.reason in ("choose_displayed", "disputed_display") and not self.simulator:
            self.choose_displayed(proposal.reason == "choose_displayed")
            return
        if proposal and proposal.comparison and not self.simulator:
            from . import comparisons
            comparison = proposal.comparison
            if proposal.reply_language:
                comparison = replace(comparison, language=self.reply_language)
            if self.case.stage == "intake" and not self.state.offer_id:
                session_comparison.respond(self, comparison)
            else:
                comparisons.respond(self, comparison)
            return
        if proposal and proposal.preview_end and not self.simulator:
            self.preview_duration(proposal.preview_end)
            return
        if proposal and proposal.price_reply and not self.simulator:
            from ..core.price_dialogue import REPLIES
            topic, language = proposal.price_reply
            if proposal.reply_language:
                language = self.reply_language
            if topic == "unclear" and session_comparison.view(self):
                session_comparison.ask_quantity(self, language)
                return
            if ((topic == "submit" and self.unread_offer()) or
                    (not proposal.discussing_lapsed_quote and not current_offer(self.chat, self.case, self.state))):
                topic = "expired"
            if topic == "help":
                from .draft_help import pending
                if question := pending(self):
                    self.trace["help_question_event"] = question
                    self.handoff("model_handoff")
                    return
                topic = "unconfirmed"
            # No quote refresh, no consent and no user-provided text in the response.
            self.trace["price_dialogue"] = {"topic":topic, "language":language}
            self.message("assistant", REPLIES[topic][language])
            if topic == "inclusion":
                self.case.focus["draft_help"] = dict(self.focus_item(str(self.state.offer_id)),
                                                     epoch=self.chat.epoch)
            return
        if (proposal and not self.simulator and self.state.offer_id
                and (proposal.review_period or proposal.intent == "update")):
            from . import comparisons
            if comparisons.review_required(self.case, self.state):
                # A date clarification must not revive the previous group either.
                preferred = self.case.focus.get(comparisons.KEY, {}).get("preferred")
                self.message("assistant", "Сначала выберите вариант для пересчёта, чтобы сохранить нужные условия.")
                if preferred:
                    comparisons._offer_review(self, preferred)
                return
        if proposal and proposal.review_period and not self.simulator:
            if (not reducer.live_offer(self.state, int(self.now.timestamp())) or self.reply_event
                    or self.origin or proposal.patch or proposal.intent != "clarify"
                    or not set(proposal.review_period) <= self.facts().keys()):
                self.handoff("unresolved_offer_change")
                return
            self.active = studio.current(self.tenant, self.chat.version)
            self.case.focus["recheck"] = list(proposal.review_period)
            self.trace["period_recheck"] = list(proposal.review_period)
            self.quote()
            return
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
            calendar=self.chat.version.config.get("assistant",{}).get("calendar")
            if (calendar and proposal.reason=="model_clarification" and not self.facts()
                    and not self.next_question and not self.case.focus.get("clarified")
                    and not self.case.focus.get("arrival_option") and not self.origin
                    and calendar["start"] in self.needed() and not self.reply_event):
                self.case.focus["clarified"]=True
                self.extra["missing"]=self.needed()
                self.remember_question([calendar["start"]])
                self.message("assistant","Подскажите, пожалуйста, с какого по какое число вам удобно?")
                return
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
        from .periods import current_window, interrupted_question
        recap = None if self.simulator or hint else interrupted_question(self, proposal.patch, values(candidate))
        self.record_fields(patch, explicit=None if self.simulator else proposal.patch)
        if self.period_rechecks:
            stored = [k for k in self.period_rechecks if k in self.state.fields]
            if stored:
                self.trace["period_recheck"] = stored
                self.case.focus["recheck"] = list(dict.fromkeys(
                    [*self.case.focus.get("recheck", ()), *stored]))
        if (self.simulator and dates and not set(dates["keys"]).intersection(patch)
                and dates["revision"] + 1 == self.state.seq
                and 0 <= int(self.now.timestamp()) - dates["at"] < 900
                and all(self.origin.get(k) == v for k, v in dates["source"].items())):
            self.case.focus["dates"] = {**dates, "revision": self.state.seq, "prompt": self.event_id}
            self.extra["missing"] = self.needed()
            year = question_voice.notice(self, "year", "Уточните год для этих дат.")
            self.message("assistant", " ".join(x for x in (hint, year) if x))
            return
        # First-phase input is already committed. If current terms no longer fit
        # the pinned contract, preserve accepted fields and finalize the handoff.
        before = self.state
        window = None
        if (not self.simulator and not hint and not proposal.dismissed
                and self.case.focus.get("date_window") and proposal.patch
                and all(value is not None and self.state.specs[key]["type"] != "date"
                        for key, value in proposal.patch.items())
                and not any(self.state.specs[key]["type"] == "date" for key in self.facts())):
            window = current_window(self)
        try:
            with transaction.atomic():
                if proposal.estimate_only or self.price_inquiry:
                    self.trace["estimate_only"] = True
                self.quote(hint=hint, recap=recap)
                if (window and self.case.stage == "intake" and not self.state.offer_id
                        and self.extra.get("missing") and not self.case.focus.get("recheck")
                        and not self.case.focus.get("required_choice")):
                    self.case.focus["date_window"] = window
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

    def unread_offer(self):
        return bool(self.state.offer_id and self.case.focus.get("unread_offer") == str(self.state.offer_id))

    def detail(self):
        from .comparisons import resume_choice, review_required
        blocked = self.unread_offer() or review_required(self.case, self.state)
        result = {"offer": None if self.chat.pending_input or blocked else current_offer(self.chat, self.case, self.state),
                  "recheck": self.case.focus.get("recheck", [])}
        if blocked:
            result["review_required"] = True
        if choice := resume_choice(self):
            result["choice_id"] = choice
        if self.case.stage == "requested":
            accepted = Operation.objects.filter(tenant=self.tenant, case=self.case, kind="request",
                                                state="succeeded").values_list("offer_id", flat=True).first()
            result["aftercare"] = aftercare_state.snapshot(aftercare_state.last(self.case), accepted)
        if self.case.number > 1 and (link := aftercare_state.origin(self.case)):
            result["change_of"] = aftercare_state.snapshot(link)
        if self.actor:
            result.update(
                entitlements=sales.confirmed(studio.current(self.tenant, self.chat.version), self.chat.customer, self.chat),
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
            if self.action == "accept" and self.unread_offer():
                raise Conflict("recheck_required")
            from . import comparisons
            if "choice_id" in self.data:
                require("case_id" in self.data and not {"fields", "rate_id"}.intersection(self.data),
                        "choice_scope")
                comparisons.prepare(self)
                return
            if self.action == "quote" and session_comparison.needs_quantity(self):
                patch = self.data.get("fields")
                if not isinstance(patch, dict) or "participants" not in patch:
                    raise Conflict("option_review_required")
            # Check before writing contact data or advancing the event sequence.
            if comparisons.review_required(self.case, self.state):
                patch = self.data.get("fields", {})
                # The base offer no longer represents the customer's choice.
                # A partial edit must not silently inherit its previous terms.
                facts = self.facts()
                public = self.state.specs.keys() - self.hidden - self.private_inputs()
                if (self.action == "accept" or not isinstance(patch, dict)
                        or not (facts.keys() & public) <= patch.keys()
                        or not any(facts.get(k) != patch[k] for k in public & patch.keys())):
                    raise Conflict("option_review_required")
            dates = self.recent("dates") if self.simulator else None
            fields = self.data.get("fields", {})
            if "reuse_contact" in self.data:
                from ..aftercare import original_contact
                require(self.data["reuse_contact"] is True and type(fields) is dict
                        and "contact" not in fields, "reuse_contact")
                fields = dict(fields, contact=original_contact(self.case))
            if "fields" in self.data or "reuse_contact" in self.data:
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
            grants.append(sales.grant_record(self.chat,key,scopes[key]))
        else:
            require(any(isinstance(g, dict) and g.get("key") == key for g in previous), "grant")
        self.customer.entitlements = grants
        self.customer.save(update_fields=["entitlements"])
        Audit.objects.create(tenant=self.tenant, actor=self.actor, topic="customer.grant", payload={
            "customer": str(self.customer.pk), "conversation":str(self.chat.pk),
            "entitlement": key, "enabled": enabled, "reason": reason,
            "version": str(self.active.pk), "scope": scopes.get(key)})

    def preview_duration(self, end):
        """Reprice the same rate on a copy. No offer event, TTL renewal or selection."""
        current = current_offer(self.chat, self.case, self.state)
        if self.external_channel or not current:
            self.message("assistant", question_voice.notice(self, "recheck", "Для сравнения сначала нужно обновить расчёт."))
            return
        self.now = timezone.now()
        self.active = studio.current(self.tenant, self.chat.version)
        config = studio.live_config(self.chat.version, self.active)
        calendar = config["assistant"]["calendar"]
        facts = self.facts() | {calendar["end"]: end}
        sales.quote_stage(config["profile"], facts)
        rates, _ = sales.options(config, facts, sales.confirmed(self.active, self.customer, self.chat),
                                 timezone.localdate(self.now).isoformat())
        key = current["rate_id"]
        if key not in rates:
            self.message("assistant", "На этот срок не удалось подтвердить тот же тариф. "
                         "В исходном расчёте оставил прежние даты.")
            return
        item = rates[key]
        calculation = basis(config, key, facts)
        if Decimal(calculation["amount"]) * calculation["quantity"] != Decimal(item["total"]):
            raise Conflict("calculation_mismatch")
        self.trace["preview"] = {"version": str(self.active.pk), "source": "fixture",
                                 "rates": [key], "at": self.now.isoformat(), "end": end, "total": item["total"]}
        cost = amount(item["total"], current["currency"])
        terms = ""
        if current["terms"] != item["terms"]:
            evidence = dict(item=item, calculation=calculation, rate_id=key,
                            version=str(self.active.pk), digest=self.active.digest)
            _, terms = hotel_voice.published(evidence, self.active, self.reply_language)
        self.message("assistant", hotel_voice.preview_text(calculation, cost, terms, self.reply_language))

    def rates(self,*,evidence=None,force_inventory=False):
        config=studio.live_config(self.chat.version,self.active)
        facts=values(self.state)
        rates,reason=quote_policy.guard_rates(self.tenant,config,facts,sales.confirmed(self.active,self.customer,self.chat),
                        timezone.localdate(self.now).isoformat(),sales.options,evidence=evidence,force=force_inventory)
        if self.state.adapter=="exely" and quote_policy.standard_preference(self.tenant,self.case):
            return quote_policy.regular_only(config,rates,reason,facts)
        return rates,reason

    def choose_displayed(self, agreed):
        """Resolve after the network round trip without stranding a pending input."""
        from copy import deepcopy
        before, focus = self.state, deepcopy(self.case.focus)
        try:
            with transaction.atomic():
                self._resolve_display(agreed)
        except (Conflict, ValueError):
            self.state, self.case.focus, self.case.stage = before, focus, "intake"
            self.extra.clear()
            self.trace.pop("displayed_choice", None)
            self.handoff("pricing_unavailable")

    def _resolve_display(self, agreed):
        """A reply names the displayed option, never an arbitrary catalog row."""
        from ..core.questions import review_fields
        self.now = timezone.now()
        self.active = studio.current(self.tenant, self.chat.version)
        shown = self.recent("displayed_option")
        question = self.recent("question")
        if (not shown or not question or self.delivered_question(question) != shown["event"]
                or self.state.adapter != "sport" or self.case.stage != "intake" or self.state.offer_id
                or self.needed() != ["session_id"] or self.external_channel or self.origin or self.reply_event
                or "session_id" in self.hidden or shown["key"] != "session_id"):
            self.handoff("verification_failed")
            return
        config = studio.live_config(self.chat.version, self.active)
        rows = sales.session_preview(config, self.facts(), timezone.localdate(self.now).isoformat())
        if (not agreed or shown["version"] != str(self.active.pk) or len(rows) != 1
                or rows[0][:2] != (shown["value"], shown["rate"])
                or not 0 <= int(self.now.timestamp()) - shown["at"] < 300):
            if not agreed and shown.get("retried"):
                self.handoff("unresolved_request")
                return
            self.extra["missing"] = self.needed()
            self.message("assistant", self.question(self.needed(), preview=True))
            if not agreed and "displayed_option" in self.case.focus:
                self.case.focus["displayed_option"]["retried"] = True
            return
        patch = {"session_id": shown["value"]}
        if review_fields(self.chat.version.config.get("assistant", {}), self.facts(), patch):
            self.handoff("profile_review")
            return
        self.trace["displayed_choice"] = shown["event"]
        self.record_fields(patch)
        self.select_rate(shown["rate"], explicit=False)
        self.quote()

    def select_rate(self, requested, *, explicit=True):
        """Remember only a catalogue key, never an amount or untrusted input."""
        require(type(requested) is str and len(requested) <= 96 and requested.strip(), "rate")
        if requested in self.active.config["catalog"]:
            self.case.focus["pending_rate"] = {
                "id": requested, "version": str(self.active.pk), "at": int(self.now.timestamp()),
                "explicit": explicit}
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

    def question(self, needs, *, preview=False):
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
        prompt = self.question_text(keys, "Уточните, пожалуйста, " + " и ".join(f"«{t}»" for t in labels) + ".")
        if (preview and needs == ["session_id"] and keys == ["session_id"] and self.state.adapter == "sport"
                and not self.external_channel and not self.simulator and not self.case.focus.get("pending_rate")
                and not self.case.focus.get("recheck") and not self.numeric_hint
                and "session_id" not in self.hidden | self.set_aside
                and not self.chat.version.config.get("assistant", {}).get("questions", {}).get("session_id")):
            config = studio.live_config(self.chat.version, self.active)
            rows = sales.session_preview(config, self.facts(), timezone.localdate(self.now).isoformat())
            if rows:
                self.trace["preview"] = {"version": str(self.active.pk), "source": "fixture",
                                         "rates": [key for _, key, _ in rows], "at": self.now.isoformat()}
                implicit = len(rows) == 1 and not self.origin and not self.reply_event
                if self.price_inquiry:
                    # No selection was solicited. A later bare yes must not bind to this price.
                    if implicit:
                        session_comparison.remember(self, rows[0])
                    self.case.focus.pop("question", None)
                    self.case.focus.pop("displayed_option", None)
                    self.trace.pop("asked", None)
                    self.trace.pop("collection_stage", None)
                elif implicit:
                    slot, rate, _ = rows[0]
                    self.case.focus["displayed_option"] = dict(self.focus_item("session_id"),
                            value=slot, rate=rate, version=str(self.active.pk))
                return _session_preview_text(rows, self.profile["currency"], implicit=implicit,
                                             language=self.reply_language, catalog=config["catalog"],
                                             price_only=self.price_inquiry,
                                             solo=self.facts()["participants"] == 1)
        if len(keys) == 1 and self.state.specs[keys[0]]["type"] == "date":
            return date_question(prompt, pending=keys[0] in self.pending_dates)
        return prompt

    def quote(self, *, hint=None, recap=None):
        selection = self.case.focus.get("pending_rate")
        if selection is None and self.state.offer_id and "fields" not in self.data:
            selection = self.issued_selection(self.state.offer_id)
        required = self.case.focus.get("required_choice")
        recheck = self.case.focus.get("recheck")
        expected_total = self.case.focus.get("party_total")
        unread = self.unread_offer()
        standard = self.state.adapter=="exely" and quote_policy.standard_preference(self.tenant,self.case)
        preference=self.case.focus.get("stay_rate_preference") if standard else None
        self.case.focus = {"required_choice": required} if required and required not in self.state.fields else {}
        if standard:
            self.case.focus["stay_rate_preference"]=preference or {"value":"standard","stay":{}}
        if unread:
            self.case.focus["unread_offer"] = str(self.state.offer_id)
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
        if (not self.external_channel and "rooms" not in needs
                and sales.unsupported_rooms(self.state.adapter, self.facts())):
            self.extra["reason"] = "unsupported_room_count"
            notice = hotel_voice.room_limit(self.reply_language, partial=bool(needs))
            if not needs:
                self.message("assistant", notice)
                return
            hint = " ".join(part for part in (notice, hint) if part)
        if needs or hint:
            self.extra["missing"] = needs
            question = self.question(needs, preview=not hint)
            if (recap and self.trace.get("asked")==recap[0] and recap[0] in needs
                    and not self.numeric_hint and not self.pending_dates and not self.dispute
                    and not self.case.focus.get("secure_prompt") and not self.trace.get("period_recheck")):
                key,first,last=recap
                variants=self.chat.version.config["assistant"].get("followup_questions",{})
                question = question_voice.recap_text(self, first, last, variants.get(key, question))
                self.trace["period_recap"]=True
            if (needs and self.trace.get("period_recheck") and not self.proposed_fields
                    and self.trace.get("asked") in self.trace["period_recheck"]):
                question = question_voice.notice(self, "year", "Уточните, пожалуйста, год для новых дат.")
            self.message("assistant", " ".join(part for part in (hint, question) if part))
            return
        # This extension currently has only a simulator. Even a negative result
        # would be an inventory claim if it reached a real messaging channel.
        if self.external_channel:
            self.handoff("pricing_unavailable")
            return
        facts = values(self.state)
        stage = sales.quote_stage(self.profile, facts)
        local = quote_policy.local_read(self.tenant,facts) if self.state.adapter=="exely" else None
        config = studio.live_config(self.chat.version,self.active)
        metadata = quote_policy.public_evidence(self.tenant,config,facts,evidence=local) if self.state.adapter=="exely" else {}
        if metadata:
            self.extra.update(metadata,rate_preference="standard" if standard else "any")
        rates, reason = self.rates(evidence=local)
        chosen = selection.get("id") if selection is not None else None
        if standard:
            self.extra["rate_preference"]="standard"
            if chosen and chosen not in config["policy"]["regular_rates"]:
                # No explicit package selection until a separate affirmative reset
                # of the guest's standard-only preference.
                rates={}
                reason="mandatory_package" if metadata.get("package_policy")=="mandatory" else "standard_rate_unavailable"
        if not rates or (selection is not None and chosen not in rates):
            if reason in ("source_unavailable", "campaign_conflict"):
                self.extra["reason"] = "source_unavailable"
                self.handoff(reason)
                return
            if reason=="capacity_mismatch" and metadata:
                self.extra["reason"]="capacity_mismatch"
                maximum,guests=metadata["capacity_max"],metadata["guests"]
                text={"en":f"The local room capacity is {maximum}, but the request has {guests} guests. "
                           "Keep your dates and check a larger room or ask staff about multiple rooms. No booking was made.",
                      "ky":f"Окуу фондунда бөлмөгө {maximum} конок батат, сурамда {guests} конок. "
                           "Күндөрдү өзгөртпөй чоңураак бөлмөнү текшериңиз же кызматкерден бир нече бөлмөнү сураңыз. Бронь жок.",
                      "ru":f"В учебном фонде выбранный номер вмещает до {maximum} гостей, а в запросе {guests}. "
                           "Не меняя даты, проверьте более вместительную категорию или уточните у сотрудника размещение в нескольких номерах. Бронь не создана."}
                suffix={"ru":" В учебном фонде на те же даты подходит: ","en":" The demo inventory has a suitable category on the same dates: ",
                        "ky":" Ошол эле күндөргө окуу фондунда ылайыктуу түр: "}
                names=", ".join(row["label"] for row in metadata.get("same_stay_alternatives",[]))
                self.message("assistant",text.get(self.reply_language,text["ru"])+(suffix.get(self.reply_language,suffix["ru"])+names+"." if names else ""))
                return
            if metadata.get("package_policy")=="mandatory" and (standard or reason in ("package_dates","sales_closed","mandatory_package") or chosen in config["policy"]["regular_rates"]):
                self.extra["reason"]=reason if reason in ("package_dates","sales_closed") else "mandatory_package"
                text={"ru":"На эти даты в опубликованном учебном тарифе действует обязательный пакет. "
                           "Обычный тариф не подтверждён. Реальные условия Nomad Camp неизвестны; сотрудник может уточнить размещение на те же даты.",
                      "ky":"Бул күндөргө жарыяланган окуу тарифинде милдеттүү пакет каралган. Кадимки тариф ырасталган жок. "
                           "Nomad Camp мейманканасынын чыныгы шарттары белгисиз; ошол күндөргө кызматкерден тактаңыз.",
                      "en":"The published demo rate has a mandatory package for these dates. The regular rate is not verified. "
                           "Actual Nomad Camp terms are unknown; ask staff about your original dates."}
                self.message("assistant",text.get(self.reply_language,text["ru"]))
                return
            if standard:
                self.extra["reason"]="standard_rate_unavailable"
                text={"ru":"Обычный тариф по этому запросу не подтверждён. Пакет не выбран. "
                           "Сохраните параметры или уточните условия у сотрудника.",
                      "en":"A regular rate is not verified for this request. No package was selected. "
                           "Keep the details or ask staff about the terms.",
                      "ky":"Бул сурамга кадимки тариф ырасталган жок. Пакет тандалган жок. "
                           "Параметрлерди сактаңыз же кызматкерден шарттарды тактаңыз."}
                self.message("assistant",text.get(self.reply_language,text["ru"]))
                return
            self.extra["reason"] = reason if reason in ("package_dates", "sales_closed") else "no_match"
            if reason == "stay_unavailable" and selection is None:
                self.message("assistant", hotel_voice.stay_unavailable(self.facts(), self.reply_language))
                return
            if selection is not None and self.extra["reason"] == "no_match":
                self.message("assistant", "Не удалось проверить выбранный тариф. "
                             "Выберите тариф заново или обратитесь к сотруднику.")
                return
            if self.extra["reason"] == "no_match" and self.state.adapter == "exely":
                facts = self.facts()
                start, end = (date.fromisoformat(facts[k]) for k in ("check_in", "check_out"))
                category = " " + facts["category"] if facts.get("category") else ""
                self.message("assistant", f"С {start:%d.%m.%Y} по {end:%d.%m.%Y} не удалось подтвердить "
                             f"стоимость{category} для вашей группы. Если даты гибкие, напишите другой период, я проверю.")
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
                                               "based_on": self.state.seq, "observed": self.now.isoformat(),
                                               **({"inventory_scope":"local_demo"} if local is not None else {}),
                                               **({"rate_preference":"standard"} if standard else {})})
        self.event("offer", {"offer_id": str(offer.id), "based_on": self.state.seq,
                             "expires_at": int(offer.expires_at.timestamp())})
        self.case.stage = stage
        self.case.focus.pop("pending_rate", None)
        self.case.focus.pop("unread_offer", None)
        self.extra.update(offer=visible(offer), choices=sorted(rates),
                          missing=reducer.missing(self.state, "request"))
        self.trace["reply_language"] = self.reply_language
        self.message("assistant", quote_text(offer, replacement=self.replacement_quote,
                                             language=self.reply_language, active=self.active,
                                             estimate_only=bool(self.trace.get("estimate_only")),
                                             displayed_choice=bool(self.trace.get("displayed_choice"))))

    def accept(self):
        oid = canonical_id(self.data["offer_id"])
        if oid != self.state.offer_id or not reducer.live_offer(self.state, int(self.now.timestamp())):
            raise Conflict("offer_expired_or_replaced")
        require(not reducer.missing(self.state, "request"), "missing_fields")
        offer = Offer.objects.get(tenant=self.tenant, case=self.case, pk=oid)
        rates, _ = self.rates(force_inventory=offer.evidence.get("inventory_scope")=="local_demo")
        if not verified(offer, self.active, rates, values(self.state)):
            raise Conflict("recheck_required")
        self.event("consent", {"offer_id": oid})
        intent = gate.submit(self.state, self.profile, self.case.stage, now=int(self.now.timestamp()),
                             verified_offer_id=oid, verified_seq=self.state.seq,
                             permitted=frozenset({"request"}))
        op = Operation.objects.create(tenant=self.tenant, case=self.case, offer=offer, kind="request",
                                      state="succeeded", action_key=self.key, receipt=str(self.case.pk))
        self.case.stage = intent.next_stage
        link = aftercare_state.origin(self.case) if self.case.number > 1 else None
        if not link:
            self.customer.contacts = {"contact": self.state.fields["contact"].value}
            self.customer.save(update_fields=["contacts"])
        self.extra["operation"] = str(op.pk)
        if link:
            self.message("client", "Согласен отправить запрос на изменение")
            self.message("assistant", "Изменения отправлены на рассмотрение. Пока действует исходная заявка.")
            return
        self.message("client", "Согласен отправить заявку")
        self.message("assistant",sales.request_receipt(self.profile,offer.evidence["source"]))
