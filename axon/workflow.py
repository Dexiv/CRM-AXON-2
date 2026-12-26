"""Storage, authorization boundaries, idempotency and ownership common to every process."""
import os
from time import monotonic
from dataclasses import dataclass
from functools import partial
from uuid import UUID
import re

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db.models import Max
from django.utils import timezone

from architecture.profiles.validator import require
from .core import consultation, deadline, intake_voice, reasoning
from .core.limits import MESSAGE_CHARS
from .core.evidence import broad_choice, calendar_fragments
from .core.instructions import public_field
from .core.questions import after_progress, choose, range_feedback, review_fields
from .core.proposal import Proposal
from .knowledge import lookup, mixed_answer
from .core.common import Conflict, digest
from .models import Audit, Case, CaseEvent, ChannelDelivery, ChannelInput, Customer, Message, Outbox


def canonical_id(value):
    require(isinstance(value, str) and str(UUID(value)) == value, "uuid")
    return value


def closed_at(chat):
    return getattr(getattr(chat, "channel_thread", None), "closed_at", None)


def guard_input_event(chat, event):
    """A webhook UUID is reserved even before a worker commits its client message."""
    thread = getattr(chat, "channel_thread", None)
    if thread and ChannelInput.objects.filter(tenant_id=chat.tenant_id, channel_id=thread.channel_id,
                                              sender=thread.sender, pk=event).exists():
        raise Conflict("event_collision")


def status(chat, case):
    return {"id": chat.pk, "case_id": case.pk, "case_number": case.number, "mode": chat.mode, "stage": case.stage,
            "revision": case.revision, "version": chat.version.number,
            "closed_at": closed_at(chat), "interpreting": chat.pending_input is not None}


GUEST = {"handoff": (set(), set()), "message": ({"reply_to_seq"}, {"text"})}
STAFF = {"take": (set(), set()), "take_request": (set(), {"case_id"}), "reply": (set(), {"text"})}


_NOT_SENT = {
    "ru": "Не удалось обработать последнее сообщение. Отправьте его ещё раз или позовите сотрудника.",
    "en": "I couldn’t process your last message. Please send it again or ask for a team member.",
    "ky": "Акыркы билдирүүңүздү иштете алган жокмун. Аны кайра жөнөтүңүз же кызматкерди чакырыңыз.",
}


def unsent_primary(proposal, usage):
    """A rejected request, failed verification or unknown POST is never a safe first read."""
    if (proposal.intent != "handoff" or proposal.reason != "provider_error"
            or proposal.attempts != 1 or proposal.patch or not usage or usage.get("calls") != []):
        return False
    checks = [(c["phase"], c["code"]) for c in usage.get("checks", ())]
    if checks[:1] == [("primary", "reconnect")]:
        checks = checks[1:]
    return checks in ([("primary", "connect_failed")], [("primary", "local_capacity")])


@dataclass(frozen=True)
class Pending:
    turn_id: str
    text: str
    context: dict
    external: bool = False
    simulator: bool = False
    priced: bool = False
    expires_at: float | None = None
    allow_omission_check: bool = False
    allow_topic_check: bool = False
    allow_period_check: bool = False
    allow_pair_check: bool = False

    def resolve(self):
        # No transaction is held. The provider receives neither ORM objects nor credentials.
        started = monotonic()
        calls = []
        checks = []
        if self.simulator:
            with deadline.turn(self.expires_at):
                provider, result = self.offline(calls)
                if deadline.expired():
                    result = Proposal("handoff", {}, "interpretation_timeout", result.attempts)
        elif not self.external:
            provider, result = "disabled", Proposal("handoff", {}, "model_disabled", 0)
        else:
            from .core import model_transport, validation_trace
            from .core.openai_provider import usage
            token = usage.set(calls)
            try:
                provider = "openai"
                verify = partial(model_transport.review, complete=self.priced, check_coverage=True)
                with (deadline.turn(self.expires_at), validation_trace.capture(self.context) as checks,
                      intake_voice.capture() as voices):
                    result = reasoning.interpret(self.context, model_transport.propose,
                        verify=verify, priced=self.priced, verify_consult=model_transport.check_consultation,
                        attribute_reader=model_transport.read_attribute,
                        pair_reader=model_transport.read_pair if self.allow_pair_check else None,
                        quantity_reader=model_transport.read_quantity,
                        verify_preview=model_transport.check_preview,
                        verify_comparison=model_transport.check_comparison,
                        statement_reader=model_transport.read_statement if self.allow_omission_check else None,
                        topic_reader=model_transport.read_topic if self.allow_topic_check else None,
                        period_reader=model_transport.read_period if self.allow_period_check else None,
                        omission_readers=(model_transport.check_omission, partial(
                            model_transport.check_omission, challenge=True))
                        if self.allow_omission_check else None,
                        verify_supplement=partial(model_transport.review, check_supplement=True),
                        verify_dismissal=partial(model_transport.review, check_dismissal=True))
                    result = intake_voice.attach(result, voices)
                    if deadline.expired():
                        result = Proposal("handoff", {}, "interpretation_timeout", result.attempts)
            finally:
                usage.reset(token)
        return self.turn_id, result, provider, {
            "elapsed_ms": int((monotonic() - started) * 1000), "calls": calls,
            "external_cost": None if calls else 0, "checks": checks}

    def offline(self, calls):
        from .lab import assistant
        provider = "local_rules_v4"
        params = dict(turn_id=self.turn_id, text=self.text, **self.context)
        result = assistant.interpret(assistant.local_provider, **params)
        eligible = not self.context.get("lexicon") or len(self.context["missing"]) == 1
        if self.external and eligible and result.intent == "clarify" and result.reason == "ambiguous":
            from .core.openai_provider import provide, usage
            token = usage.set(calls)
            try:
                provider = "openai"
                result = assistant.interpret(provide, **params)
            finally:
                usage.reset(token)
        return provider, result


class Turn:
    priced = False
    guest = {}
    staff = {}
    superseding = frozenset()

    def __init__(self, chat, actor, data=None, *, case=None):
        self.chat, self.actor, self.data = chat, actor, data
        self.tenant = chat.tenant
        self.case = case if case is not None else chat.case
        require(self.case.tenant_id == chat.tenant_id and self.case.conversation_id == chat.pk, "case_scope")
        self.profile = chat.version.config["profile"]
        self.hidden = {f["id"] for f in self.profile["fields"]
                       if not public_field(f, self.profile.get("private", ()))}
        self.extra = {}
        self.trace = {}
        self.origin = {}
        self.external_channel = False
        self.reply_event = None
        self.inbound_at = None
        self.manual_reason = None
        self.simulator = settings.AXON_SIMULATOR and "assistant" not in chat.version.config
        self.next_question = ""
        self.question_order = chat.version.config.get("assistant", {}).get("question_order", ())
        self.pending_dates = ()
        self.period_rechecks = ()
        self.explicit_period = False
        self.set_aside = set()
        self.declined = {}
        self.question_history = {}
        self.numeric_hint = {}
        self.proposed_fields = {}
        self.applied_fields = False
        self.reply_question = None
        self.mixed_answer = None
        self.reply_at = None
        self.pending_progress = None
        self.dispute = ""
        language = getattr(chat, "reply_language", None)
        self.reply_language = language if language in intake_voice.LANGUAGES else "ru"
        self.price_inquiry = False
        self.price_since = None

    def source_key(self):
        key = {k: self.origin.get(k) for k in ("kind", "key", "updated", "status")}
        if self.origin.get("digest"):
            key["digest"] = self.origin["digest"]
        return key

    def focus_item(self, key):
        return {"key": key, "revision": self.state.seq, "event": self.event_id,
                "at": int(self.now.timestamp()), "source": self.source_key()}

    def recent(self, name):
        item = self.reply_question if name == "question" and self.reply_question else self.case.focus.get(name)
        return item if self.current_item(item) else None

    def current_item(self, item):
        return (item and item["revision"] == self.state.seq and item["source"] == self.source_key()
                and 0 <= int((self.reply_at or self.now).timestamp()) - item["at"] < 900)

    def bind_reply(self, target, context):
        current = self.recent("question")
        if current and (sent := self.delivered_question(current)) and target == sent + "/assistant":
            return True
        # A mixed consultation can answer the latest question while an older
        # prompt remains explicitly replyable. Never use it for unquoted text.
        if not context or self.simulator:
            return False
        for item in self.case.focus.get("open_questions", []):
            if (self.current_item(item) and target == item["event"] + "/assistant"
                    and item["key"] in context["missing"] and item["key"] not in context["private"]
                    and item["key"] not in context["facts"] and self.question_delivered(item["event"])):
                self.reply_question = item
                self.trace["resumed_question"] = item["event"]
                return True
        return False

    def unanswered(self, context, proposal):
        """A quoted prompt can survive an unrelated addition, never a correction."""
        facts = context["facts"]
        # A customer may repeat the product while adding another property.
        # Require actual progress and reject any withdrawal or changed value.
        if (proposal.patch.keys() <= facts.keys()
                or any(v is None or (k in facts and facts[k] != v) for k, v in proposal.patch.items())
                or self.case.focus.get("recheck") or self.case.focus.get("required_choice")
                or self.pending_dates or getattr(self.state, "offer_id", None)):
            return []
        if not self.mixed_answer and self.uncovered_words(proposal):
            return []
        eligible = {s["id"] for s in context["fields"] if s["type"] not in ("date", "datetime")}
        eligible.intersection_update(context["missing"])
        eligible.difference_update(context["private"], context["facts"], proposal.patch)
        candidates = [self.case.focus.get("question"), *self.case.focus.get("open_questions", [])]
        return [item for item in candidates if self.current_item(item) and item["key"] in eligible
                and self.question_delivered(item["event"])]

    def keep_unanswered(self, earlier, current, facts):
        if (not earlier or not current or not self.applied_fields or self.state.mode != "auto"
                or self.case.focus.get("recheck") or self.case.focus.get("required_choice")
                or self.facts() != facts | self.proposed_fields):
            return
        remaining = set(self.extra.get("missing", ()))
        kept = []
        for item in earlier:
            if (item["event"] != current["event"] and item["key"] in remaining
                    and 0 <= int(self.now.timestamp()) - item["at"] < 900):
                remaining.remove(item["key"])
                # No old message, clarification, private value or renewed timestamp.
                saved = {**self.focus_item(item["key"]), "event": item["event"], "at": item["at"]}
                if item.get("price_inquiry"):
                    saved.update(price_inquiry=True, price_since=item.get("price_since", item["at"]))
                kept.append(saved)
        if kept:
            self.case.focus["open_questions"] = kept[:3]

    def capture_questions(self, context, proposal):
        """Carry public IDs and original timestamps, never text or message targets."""
        previous = self.recent("question")
        # A first explicit selection may resolve the choice that blocked
        # pricing. Remember only prior question IDs here. The actual gate
        # stays in force until validation and projection both succeed.
        required = self.case.focus.get("required_choice")
        unresolved = required and (required in context["facts"] or proposal.patch.get(required) is None)
        if (not previous or not proposal.patch or self.reply_event or self.mixed_answer
                or self.pending_dates or self.dispute or self.numeric_hint
                or self.case.focus.get("recheck") or unresolved
                or self.case.focus.get("pending_rate") or getattr(self.state, "offer_id", None)
                or self.case.focus.get("clarified") or previous.get("clarification")
                or self.origin.get("status") in ("unknown", "expired")
                or self.asked(context) != [previous["key"]]):
            return
        # Keep an explicit unresolved request anchored to the same question.
        if proposal.ask and (self.uncovered_words(proposal) or any(c in self.data["text"] for c in "?？؟")):
            return
        now = int(self.now.timestamp())
        public = set(context["missing"]) - set(context["private"])
        recent = [(previous["key"], previous["at"]), *previous.get("recent", ())]
        for key, at in recent:
            if key in public and 0 <= now - at < 900:
                self.question_history.setdefault(key, at)
            if len(self.question_history) == 4:
                break

    def remember_question(self, keys):
        self.case.focus.pop("question", None)
        if len(keys) != 1 or keys[0] in self.hidden or self.origin.get("status") in ("unknown", "expired"):
            return
        self.case.focus["question"] = self.focus_item(keys[0])
        if self.price_inquiry:
            self.case.focus["question"]["price_inquiry"] = True
            if self.price_since is not None:
                self.case.focus["question"]["price_since"] = self.price_since
        if self.applied_fields and self.question_history:
            pending = set(self.extra.get("missing", ())) - set(keys)
            recent = [[k, t] for k, t in self.question_history.items() if k in pending]
            if recent:
                self.case.focus["question"]["recent"] = recent
        self.trace["asked"] = keys[0]

    def select_questions(self, needs, width):
        if self.simulator:
            return needs[:width]
        required = []
        if needs and needs[0] in self.hidden:
            required.append(needs[0])
        if needs:
            # A secure form, a disputed value or an unfinished date takes
            # precedence over preferences. The process owns the list of needs.
            required.extend(self.case.focus.get("recheck", ()))
            if self.question_order or self.explicit_period:
                required.extend(self.pending_dates)
        if self.dispute and self.dispute in needs:
            required.append(self.dispute)
        if self.declined:
            # Filter preferences within the current collection step. Never
            # modify actual requirements or bypass mandatory reviews.
            blocked = self.declined.keys() - set(required) - set(self.pending_dates)
            alternatives = [k for k in needs if k not in blocked and (k not in self.hidden or k in required)]
            if alternatives:
                needs = alternatives
            elif needs:
                self.set_aside.update(blocked)
                needs = [k for k in needs if k in blocked] or needs
        if self.set_aside and not set(needs).intersection(self.question_order) and not required:
            others = [k for k in needs if k not in self.set_aside and k not in self.hidden]
            if others:
                needs = others
            elif self.trace.get("withdrawn_fields") and not self.declined.keys() & set(needs):
                # Unlike an abandoned clarification, removing an existing value
                # can leave a single mandatory choice blocking every next step.
                # Ask once for the replacement, without restoring the old value.
                self.set_aside.clear()
        key = choose(needs, self.question_order, self.next_question, required=required)
        if (self.trace.get("withdrawn_fields") and key not in self.declined
                and (key in self.question_order or key in required)):
            self.set_aside.discard(key)
        if key and self.applied_fields and self.question_history:
            default = key
            reason = "protected"
            if (not set(needs).intersection(required) and not set(needs).intersection(self.question_order)
                    and not self.pending_dates and not self.trace.get("invalidated_fields")
                    and not self.case.focus.get("required_choice")):
                policy = self.chat.version.config.get("assistant", {})
                key, reason = after_progress(key, needs, self.question_history, self.profile["fields"],
                                             self.hidden, policy.get("integer_lists", {}))
                if (reason == "no_safe_alternative" and self.pending_progress
                        and self.pending_progress[2] and self.pending_progress[0]["key"] in needs):
                    # Keep the last delivered question within the same active
                    # step. An older date question has no new reply authority.
                    key = self.pending_progress[0]["key"]
            if default not in self.hidden:
                self.trace["question_selection"] = {"default": default, "reason": reason}
        return [key] if key else []

    def uncovered_words(self, proposal):
        text = self.data["text"]
        return (proposal.coverage_gap or not reasoning.accounted_numbers(text, proposal) or
                (not proposal.verified_supplement
                 and any(ch.isalnum() for ch in reasoning.uncovered(text, proposal.spans))))

    def progress_target(self, context, proposal):
        """Capture a delivered prompt before a verified change resets focus."""
        previous = self.recent("question")
        if (not previous or not self.proposed_fields or self.reply_event or self.mixed_answer
                or previous.get("deferred") or self.pending_dates or getattr(self.state, "offer_id", None)
                or self.uncovered_words(proposal) or any(mark in self.data["text"] for mark in "?？؟")
                or self.case.focus.get("recheck") or self.case.focus.get("required_choice")
                or self.case.focus.get("clarified") or self.origin.get("status") in ("unknown", "expired")):
            return None
        key = previous["key"]
        facts = context["facts"]
        correction = (proposal.verified_correction and self.priced and not self.period_rechecks
                      and not previous.get("clarification") and not self.case.focus.get("pending_rate")
                      and not self.next_question and not self.declined and len(context["missing"]) > 1
                      and not set(context["missing"]).intersection(context["private"])
                      and not self.case.focus.get("secure_prompt"))
        if (key in context["private"] or key not in context["missing"] or key in facts
                or key in proposal.patch or (not correction and (proposal.patch.keys() <= facts.keys()
                or any(v is None or (k in facts and facts[k] != v) for k, v in proposal.patch.items())))
                or not any(f["id"] == key and f["type"] not in ("date", "datetime") for f in context["fields"])
                or not self.question_delivered(previous["event"])):
            return None
        latest = Message.objects.filter(tenant=self.tenant, conversation=self.chat,
            case_number=self.case.number, author="assistant").order_by("-seq").values_list("event_id", flat=True).first()
        if latest != previous["event"] + "/assistant":
            return None
        return previous, facts | proposal.patch, correction

    def acknowledge_progress(self, key):
        if not self.pending_progress:
            return False
        previous, expected, correction = self.pending_progress
        missing = self.extra.get("missing", [])
        # A verified aside with no safe alternative can keep the last question
        # open for one turn. Never relax an explicit priority or a clarification.
        hold = (len(missing) > 1 and key in missing and not previous.get("clarification")
                and (correction or self.trace.get("interpretation", {}).get("verified_supplement") is True)
                and self.trace.get("question_selection", {}).get("reason") == "no_safe_alternative"
                and not self.next_question and not self.set_aside
                and not self.case.focus.get("pending_rate"))
        if (key != previous["key"] or ((correction or missing != [key]) and not hold)
                or not self.applied_fields or self.state.mode != "auto" or self.facts() != expected
                or self.case.focus.get("recheck") or self.case.focus.get("required_choice")
                or self.trace.get("asked") != key or self.state.seq != previous["revision"] + 1
                or not 0 <= int(self.now.timestamp()) - previous["at"] < 900):
            return False
        # Keep the original reply target, without copying a previous utterance
        # into the next model request or granting another 15 minutes.
        held = dict(self.focus_item(key), event=previous["event"], at=previous["at"], deferred=True)
        if self.price_inquiry:
            held.update(price_inquiry=True, price_since=self.price_since or previous["at"])
        self.case.focus["question"] = held
        if hold:
            self.trace["kept_after_correction" if correction else "kept_after_supplement"] = True
            if previous.get("recent"):
                self.case.focus["question"]["recent"] = previous["recent"]
        self.trace.pop("asked")
        self.trace.pop("collection_stage", None)
        self.trace.update(deferred_question=key, deferred_event=previous["event"])
        return True

    def question_text(self, keys, default):
        from .extensions.question_voice import notice, question
        if self.simulator or len(keys) != 1:
            return default
        if keys[0] in self.hidden:
            self.case.focus["secure_prompt"] = True
            return notice(self, "secure", "Для следующего шага нужна защищённая форма. Не отправляйте эти данные в чат.")
        if keys[0] in self.set_aside:
            # The customer abandoned the old clarification. Acknowledging it
            # must not re-arm the old prompt or bind the next bare number.
            self.case.focus.pop("question", None)
            self.trace.pop("asked", None)
            self.trace.pop("collection_stage", None)
            return notice(self, "deferred", "Спасибо, учту. К остальным деталям можно вернуться позже.")
        if keys[0] in self.numeric_hint:
            self.trace["range_feedback"] = keys[0]
            return self.numeric_hint[keys[0]]
        if self.acknowledge_progress(keys[0]):
            return notice(self, "progress", "Спасибо, учту. Остальные детали можно прислать, когда будет удобно.")
        return question(self, keys[0], default)

    def model_packet(self, context, text):
        prior = None
        item = self.recent("question")
        if (item and item.get("clarification") and context["asked"] == [item["key"]]
                and 0 <= int(self.now.timestamp()) - item.get("source_at", item["at"]) < 900):
            previous = Message.objects.filter(tenant=self.tenant, conversation=self.chat, author="client",
                case_number=self.case.number,
                event_id=item.get("source_event", item["event"]) + "/client").values_list("body", flat=True).first()
            if previous:
                # A quantity in a mixed message is not an eligible calendar
                # day. Keep the confirmed value in facts, never reuse its
                # digits to justify a new date in either reading.
                for left, right in item.get("exclude_digits", ()):
                    previous = previous[:left] + re.sub(r"\d", " ", previous[left:right]) + previous[right:]
                prior = {"text": previous, "asked": item["key"]}
        settings = self.chat.version.config.get("assistant", {})
        packet = reasoning.packet(text, context, settings, timezone.localdate(self.now), self.origin, prior)
        from .core.addressing import state
        packet["addressing"]=state(self.chat)
        if self.can_consult():
            topics = consultation.topics(settings, {f["id"] for f in packet["fields"]})
            if topics:
                packet["guides"] = topics
                # The guide is context, never a reply target. Do not bias a
                # bare count, a quoted reply or an ongoing clarification.
                last = self.recent("last_guide")
                if (last and not prior and not self.case.focus.get("clarified")
                        and any(c.isalpha() for c in text)
                        and last.get("version") == str(self.chat.version_id)
                        and last["key"] in topics and last["key"] in packet["missing"]
                        and last["key"] not in packet["facts"]
                        and self.question_delivered(last["event"])):
                    packet["recent_guide"] = last["key"]
        return packet

    def can_consult(self):
        return (not self.simulator and not getattr(self.state, "offer_id", None)
                and self.state.mode == "auto" and not self.reply_event
                and self.origin.get("status") not in ("unknown","expired")
                and not any(self.case.focus.get(k) for k in ("recheck","pending_rate","secure_prompt")))

    def consult(self, proposal, context):
        from . import studio
        from .knowledge import static_answer, normalize
        source = consultation.resolve(self.chat.version.config["assistant"], proposal.consult)
        if (not self.can_consult() or not source or source[0] in context["private"]
                or studio.current(self.tenant,self.chat.version).pk != self.chat.version.pk
                or not static_answer(normalize(source[2]))):
            self.handoff("guide_unavailable")
            return
        key, language, body = source
        if self.external_channel:
            from .channels.transport import fits
            if not fits(self.chat.channel_thread.channel.provider, body):
                self.handoff("guide_unavailable")
                return
        # A comparison is not a question asked by AXON. Retain the delivered
        # event, never stamp a new question or extend its time to live.
        held = {}
        if proposal.patch:
            if (not proposal.patch.keys().isdisjoint(self.facts())
                    or key in proposal.patch or self.case.focus.get("clarified")):
                self.handoff("verification_failed")
                return
            for name in ("question","open_questions"):
                if name in self.case.focus:
                    held[name] = self.case.focus[name]
        try:
            self.apply_consultation(key, proposal.patch)
        except ValueError:
            self.handoff("verification_failed")
            return
        missing = self.context()["missing"]
        if held:
            def carry(item):
                return (item["key"] in missing and item["key"] not in self.hidden
                        and item["revision"] == self.state.seq - 1
                        and item["source"] == self.source_key()
                        and 0 <= int(self.now.timestamp())-item["at"] < 900
                        and self.delivered_question(item))
            if held.get("question") and carry(held["question"]):
                self.case.focus["question"] = dict(held["question"], revision=self.state.seq)
            older = [dict(item, revision=self.state.seq) for item in held.get("open_questions", [])
                     if carry(item)]
            if older:
                self.case.focus["open_questions"] = older
        self.trace["consultation"] = dict(field=key, language=language, version=str(self.chat.version_id),
                                           profile_digest=self.chat.version.digest, body_digest=digest(body))
        self.extra.update(missing=missing, consultation=dict(field=key,language=language))
        self.case.focus["last_guide"] = dict(self.focus_item(key), version=str(self.chat.version_id))
        self.message("assistant",body)

    def can_dismiss(self, context, proposal):
        """Recheck the live question at commit, including delivery and the original TTL."""
        key = proposal.dismissed
        item = self.recent("question")
        if (not item or not item.get("clarification") or item["key"] != key
                or self.asked(context) != [key] or self.reply_question or self.mixed_answer
                or self.case.focus.get("recheck") or self.case.focus.get("required_choice")
                or self.case.focus.get("pending_rate") or getattr(self.state, "offer_id", None)
                or self.origin.get("status") in ("expired", "unknown")
                or not 0 <= int(self.now.timestamp()) - item.get("source_at", item["at"]) < 900):
            return False
        calendar = {s["id"] for s in context["fields"] if s["type"] in ("date", "datetime")}
        protected = calendar if key in calendar else {key}
        if protected.intersection(self.facts()) or proposal.patch.keys() & self.facts().keys():
            return False
        self.set_aside = protected
        return True

    def clear_clarification(self):
        self.case.focus.pop("question", None)
        self.case.focus.pop("open_questions", None)
        self.case.focus.pop("secure_prompt", None)
        self.case.focus.pop("clarified", None)

    def clarification_links(self, context, proposal, previous):
        """Prepare the same evidence for selecting and remembering a date question."""
        calendar = [f["id"] for f in context["fields"] if f["type"] in ("date", "datetime")]
        links = {}
        if proposal.ask and proposal.ask not in calendar:
            links[proposal.ask] = {"clarification": True}
        if not calendar:
            return links
        # A year must not complete a date using digits already assigned to
        # another field. Consider only the unassigned part of this turn.
        unassigned = "" if self.mixed_answer else reasoning.uncovered(self.data["text"], proposal.spans)
        mixed = bool(proposal.patch) and not set(calendar).intersection(proposal.patch)
        days, excluded_lines = calendar_fragments(unassigned, mixed)
        # An omitted second boundary must never be silently taken from an old
        # draft, even when both readers made the same omission. No new value
        # is inferred here. Ask again for the affected stored fields.
        if self.priced and proposal.patch and not self.mixed_answer:
            stored = [k for k in calendar if k in context["facts"] and k not in context["private"]
                      and k not in proposal.patch]
            if stored and reasoning.unresolved_period(self.data["text"], proposal, calendar,
                                                      has_offer=bool(self.state.offer_id)):
                self.period_rechecks = tuple(stored)
        if days:
            if proposal.ask in calendar:
                self.pending_dates = (proposal.ask,)
                self.explicit_period = True
            elif len(days) >= 2:
                self.pending_dates = [key for key in calendar if key not in context["private"]]
            excluded = [span for key, span in proposal.spans.items() if key not in calendar] + excluded_lines
            links.update({key: dict(clarification=True, exclude_digits=excluded) for key in calendar})
            if self.explicit_period:
                links[proposal.ask]["explicit_period"] = True
        elif (previous and previous.get("clarification") and previous["key"] in calendar
                and proposal.patch and not set(calendar).intersection(proposal.patch)
                and (not proposal.coverage_gap or self.mixed_answer)
                and not broad_choice(self.data["text"], context["fields"], proposal)
                and reasoning.accounted_numbers(self.data["text"], proposal)
                and (self.mixed_answer or not any(mark in self.data["text"] for mark in "?？؟"))
                and (not any(c.isalnum() for c in unassigned)
                     or (proposal.verified_supplement and previous.get("explicit_period")))):
            # Preserve the period separately from permission to answer a question.
            # An intervening fact can replace a queued prompt before it is sent.
            source_at = previous.get("source_at", previous["at"])
            if 0 <= int(self.now.timestamp()) - source_at < 900:
                self.pending_dates = (previous["key"],)
                link = dict(clarification=True, source_event=previous.get("source_event", previous["event"]),
                            exclude_digits=previous.get("exclude_digits", []), source_at=source_at)
                if previous.get("explicit_period"):
                    self.explicit_period = True
                    link["explicit_period"] = True
                if self.external_channel and (sent := self.delivered_question(previous)):
                    link["previous_question"] = sent
                links[previous["key"]] = link
        return links

    def reserve(self, text, context, *, all_public=True):
        self.chat.pending_input = UUID(self.event_id)
        self.chat.pending_since = self.now
        self.chat.save(update_fields=["pending_input", "pending_since"])
        allowed = {k.strip() for k in os.getenv("AXON_MODEL_ORGS", "").split(",")}
        elapsed = max(0, (timezone.now() - self.chat.pending_since).total_seconds())
        expires_at = deadline.monotonic() + deadline.TURN_SECONDS - elapsed
        # Never reinterpret a reply anchored to a particular event, an offer,
        # a mandatory review or a published answer as unsolicited intake.
        safe = (not self.simulator and not self.reply_event and not self.origin
                 and not getattr(self.state, "offer_id", None)
                 and not any(self.case.focus.get(k) for k in ("recheck", "required_choice", "pending_rate")))
        check = safe and bool(reasoning.omission_fields(context)) and not lookup(self.chat, text)
        topic = (safe and all_public and not self.case.focus.get("clarified") and not getattr(self.state, "misses", 0)
                 and not self.case.focus.get("dates") and not self.pending_dates
                 and (context["asked"] or context.get("recent_guide"))
                 and (check or not lookup(self.chat, text)))
        period = (not self.simulator and self.priced and context.get("draft_quote")
                  and not self.reply_event and not self.origin and not self.case.focus.get("recheck")
                  and not self.case.focus.get("required_choice") and not self.case.focus.get("pending_rate")
                  and not lookup(self.chat, text))
        pair = (safe and all_public and self.priced and self.case.stage == "intake"
                and not self.pending_dates and not self.case.focus.get("dates"))
        return Pending(self.turn_id(), text, context, str(self.tenant.pk) in allowed, self.simulator,
                       self.priced, expires_at, check, bool(topic), bool(period), pair)

    def asked(self, context):
        item = self.recent("question")
        if not item or item["key"] not in context["missing"] or item["key"] in context["private"]:
            return []
        if not self.delivered_question(item):
            return []
        return [item["key"]]

    def delivered_question(self, item):
        if self.question_delivered(item["event"]):
            return item["event"]
        # A newer unsent copy does not supersede the same delivered question.
        # Recheck its receipt against this input and the original period's age.
        previous = item.get("previous_question")
        if (previous and 0 <= int((self.reply_at or self.now).timestamp()) - item["source_at"] < 900
                and self.question_delivered(previous)):
            return previous
        return None

    def question_delivered(self, event):
        if not self.external_channel:
            return True
        return bool(self.inbound_at and ChannelDelivery.objects.filter(
            tenant=self.tenant, conversation=self.chat, message__case_number=self.case.number,
            message__event_id=event + "/assistant",
            state="sent", updated_at__lte=self.inbound_at).exists())

    def review_resets(self, candidate, private):
        """Apply the pinned policy to the effects of a model change before writing it."""
        if not self.proposed_fields:
            return False
        facts = self.facts()
        # A repeated value can be dropped during validation of a different
        # field. Only an explicit removal has already been reviewed as one.
        explicit = {k for k, v in self.proposed_fields.items() if v is None}
        lost = facts.keys() - candidate.keys() - explicit - set(private)
        if not lost:
            return False
        settings = self.chat.version.config.get("assistant", {})
        # Resetting a declared empty list removes no individual entries.
        resets = {k: None for k in lost if not (
            settings.get("review_changes", {}).get(k) == "shorter_list"
            and facts[k] in settings.get("codes", {}).get(k, ()))}
        flagged = review_fields(settings, facts, resets)
        if flagged:
            self.trace["review_fields"] = flagged
            self.handoff("profile_review")
            return True
        self.trace["invalidated_fields"] = sorted(lost)
        return False

    def event(self, kind, payload):
        self.state = self.project(kind, payload)
        if kind == "fields" and self.proposed_fields:
            facts = self.facts()
            withdrawn = [k for k, v in self.proposed_fields.items() if v is None and k not in facts]
            if withdrawn:
                self.trace["withdrawn_fields"] = sorted(withdrawn)
            self.applied_fields = all(facts.get(k) == v for k, v in self.proposed_fields.items())
        self.case.focus.pop("question", None)
        self.case.focus.pop("open_questions", None)
        self.case.focus.pop("secure_prompt", None)
        self.case.focus.pop("last_count", None)
        CaseEvent.objects.create(tenant=self.tenant, case=self.case, seq=self.state.seq,
                                 event_id=self.event_id + "/" + kind, kind=kind, payload=payload,
                                 recorded_at=self.now)

    def turn_id(self):
        return digest([str(self.tenant.pk), str(self.chat.pk), str(self.case.pk), str(self.chat.version_id),
                       self.chat.epoch, self.case.revision, self.event_id, self.data["text"], self.origin])

    def has_local_estimate(self):
        return self.case.stage == "offered"

    def answer_read_only(self, proposal):
        return False

    def defer_unsent(self, proposal, usage, context):
        # Web only. Channel delivery, submitted operations and interrupted POSTs
        # have separate recovery rules. No background replay or new authorization.
        if (self.simulator or self.external_channel or self.actor or self.origin
                or self.reply_event or not unsent_primary(proposal, usage)
                or (not self.priced and not context.get("missing"))):
            return False
        focus = self.case.focus
        now = int(self.now.timestamp())
        if "unsent_at" in focus and now - focus["unsent_at"] < 300:
            return False  # Two failures in a row: use the existing staffed queue.
        focus["unsent_at"] = now
        if offer := getattr(self.state, "offer_id", None):
            # An unread change may invalidate the old price in another tab.
            focus["unread_offer"] = str(offer)
            self.extra["review_required"] = True
        self.trace["delivery_failure"] = "before_model_send"
        self.extra["retry_message"] = self.event_id
        self.extra["available_actions"] = ["message", "handoff"]
        self.message("assistant", _NOT_SENT.get(self.reply_language, _NOT_SENT["ru"]))
        return True

    def handle_text(self, resolved):
        text = self.data["text"]
        require(type(text) is str and text.strip() and len(text) <= MESSAGE_CHARS, "text")
        existing = Message.objects.filter(tenant=self.tenant, conversation=self.chat,
                                          event_id=self.event_id + "/client").first()
        if existing:
            original = existing.command_digest
            if (existing.case_number != self.case.number or existing.body != text or
                    (original and original != self.signature) or
                    (not original and ("reply_to_seq" in self.data or "case_id" in self.data))):
                raise Conflict("event_collision")
        if "reply_to_seq" in self.data:
            self.trace["reply_to_seq"] = self.data["reply_to_seq"]
            self.reply_event = Message.objects.filter(
                tenant=self.tenant, conversation=self.chat, case_number=self.case.number,
                author="assistant", seq=self.data["reply_to_seq"]).values_list("event_id", flat=True).first()
            if not existing and (self.chat.mode != "auto" or not self.reply_event):
                raise Conflict("stale_question")
        if self.chat.mode != "auto":
            if not existing:
                self.message("client", text)
            return None
        if resolved is not None:
            if not existing or resolved[0] != self.turn_id() or str(self.chat.pending_input) != self.event_id:
                raise Conflict("stale_interpretation")
            # Evaluate a quoted answer at the time it was accepted for interpretation.
            self.reply_at = self.chat.pending_since
        elif existing and str(self.chat.pending_input) != self.event_id:
            raise Conflict("superseded")
        elif self.chat.pending_input and (
                str(self.chat.pending_input) != self.event_id
                or (self.now - self.chat.pending_since).total_seconds() < deadline.TURN_SECONDS):
            raise Conflict("interpretation_pending")
        elif self.chat.pending_input:
            self.handoff("interpretation_timeout")
            return None
        context = self.context()
        if context is not None and not self.simulator:
            self.hidden.update(context["private"])
            context["private"] = self.hidden
            self.restore_declines(context)
        if (self.reply_event or "reply_to_seq" in self.data) and not self.bind_reply(self.reply_event, context):
            if not existing and not self.external_channel:
                raise Conflict("stale_question")
            self.manual_reason = "unverified_reply"
        if not existing:
            self.message("client", text)
        if self.manual_reason:
            self.handoff(self.manual_reason)
            return None
        if resolved is None and getattr(settings, "AXON_GUEST_AVAILABILITY", False):
            from .guest_availability import process_turn
            # Reviewed knowledge lookup uses exact normalized questions only, never semantic inference.
            if (not self.actor and not self.origin and not self.reply_event
                    and self.chat.version.profile.code == "hotel" and self.case.stage in ("intake","offered")):
                answer=lookup(self.chat,text)
                if answer:
                    body,citation=answer
                    self.trace["knowledge"]=citation
                    self.extra["knowledge"]={"key":citation["key"],"number":citation["number"]}
                    self.message("assistant",body)
                    return None
            if process_turn(self, text):
                return None
        if context is not None and resolved is None:
            context["asked"] = self.asked(context)
            if not self.simulator:
                if "phrases" in self.chat.version.config:
                    self.handoff("profile_migration_required")
                    return None
                # A secure-form prompt can share a step with later public fields.
                # Never send a possible answer to that prompt to the interpreter.
                active_key = self.case.focus.get("question", {}).get("key")
                if (self.case.focus.get("secure_prompt") or active_key in self.hidden
                        or context["missing"] and context["missing"][0] in self.hidden):
                    self.handoff("needs_secure_form")
                    return None
                packet = self.model_packet(context, text)
                if packet.get("draft_quote") and not self.external_channel:
                    from .core import openai_provider
                    try:
                        openai_provider._public_text(text)
                    except openai_provider.PrivateText:
                        # This screen cannot distinguish a disclosure from a refusal.
                        # Keep the text local and explain only the current quote boundary.
                        self.trace["privacy"]="private_input"
                        self.extra["available_actions"] = ["handoff"]
                        self.message("assistant", "Для расчёта контакт не нужен. "
                                     "Заявка уйдёт в отдел продаж только после вашего подтверждения в форме. "
                                     "Сотрудника можно позвать прямо в этот чат без заявки.")
                        return None
                    except ValueError:
                        pass  # Invalid dates still use the normal validation path.
                if not packet["fields"] or (context["missing"] and not packet["missing"]):
                    self.handoff("needs_secure_form")
                    return None
                return self.reserve(text, packet, all_public=packet["missing"] == context["missing"])
            from .lab import assistant, phrases
            last = self.recent("last_count")
            if last and last["key"] in context["facts"] and last["key"] not in context["private"]:
                context["correctable"] = last["key"]
            priority = assistant.staff_reason(text) or assistant.is_thanks(text) or assistant.pause(text)
            if not priority and self.local_turn(context, text):
                return None
            local = None if priority else phrases.interpret(self.chat.version.config.get("phrases"), text)
            if local:
                self.trace["interpretation"] = {
                    "reason": local.reason, "attempts": 0, "provider": "profile",
                    "intent": local.intent, "spans": local.spans,
                    "version": str(self.chat.version_id), "digest": self.chat.version.digest}
                self.on_proposal(local)
                return None
            answer = None if priority else lookup(self.chat, text)
            if answer:
                body, citation = answer
                self.trace["knowledge"] = citation
                self.extra["knowledge"] = {"key": citation["key"], "number": citation["number"]}
                self.message("assistant", body)
                return None
            if self.origin:
                context["origin"] = self.origin
            return self.reserve(text, context)
        if resolved and (self.now - self.chat.pending_since).total_seconds() >= deadline.TURN_SECONDS:
            self.handoff("interpretation_timeout")
            return None
        proposal = resolved[1] if context is not None else None
        if proposal:
            self.next_question = proposal.ask
            self.trace["interpretation"] = {
                "reason": proposal.reason, "attempts": proposal.attempts,
                "spans": proposal.spans, "provider": resolved[2],
                "intent": proposal.intent, "usage": resolved[3] if len(resolved) > 3 else None}
            usage = self.trace["interpretation"]["usage"]
            if self.defer_unsent(proposal, usage, context):
                return None
            if usage and usage.get("calls") and proposal.intent != "handoff":
                self.case.focus.pop("unsent_at", None)
            if not self.simulator:
                if proposal.reply_language in intake_voice.LANGUAGES:
                    self.reply_language = proposal.reply_language
                    if self.chat.reply_language != self.reply_language:
                        self.chat.reply_language = self.reply_language
                        self.chat.save(update_fields=["reply_language"])
                if proposal.reply_language:
                    self.trace["reply_language"] = self.reply_language
                prior = self.recent("question") or {}
                self.price_inquiry = proposal.price_inquiry
                if (not self.price_inquiry and prior.get("price_inquiry")
                        and self.case.stage == "intake" and not proposal.dismissed
                        and ((proposal.intent == "update" and proposal.patch)
                             or (proposal.reason == "disputed_field" and proposal.ask == prior["key"]))
                        and all(k in context["missing"] and k not in context["private"] and v is not None
                                for k, v in proposal.patch.items())):
                    # A customer can supply missing details in any order. Carry only
                    # presentation intent, never consent. Do not slide its deadline.
                    since = prior.get("price_since", prior["at"])
                    if 0 <= int(self.now.timestamp()) - since < 900:
                        self.price_since = since
                        self.price_inquiry = True
                self.trace["interpretation"].update(version=str(self.chat.version_id),
                    digest=self.chat.version.digest, requested=proposal.ask)
                if proposal.privacy_language:
                    from .core.chat_privacy import REPLIES
                    if self.has_local_estimate():
                        self.case.focus["outside_chat"] = proposal.privacy_language
                    self.message("assistant", REPLIES[proposal.privacy_language])
                    return None
                if (self.case.focus.get("outside_chat")
                        and not proposal.comparison and not proposal.salutation
                        and proposal.intent != "handoff"):
                    # A fragment about an outside record cannot edit the local draft.
                    from .core.chat_privacy import REPLIES
                    self.message("assistant", REPLIES.get(self.case.focus["outside_chat"], REPLIES["ru"]))
                    return None
                if proposal.salutation:
                    from .core.addressing import respond
                    if self.external_channel and proposal.salutation[0].startswith("switch_"):
                        self.chat.preferred_name = None
                        self.chat.save(update_fields=["preferred_name"])
                        self.handoff("identity_disputed")
                        return None
                    self.message("assistant", respond(self.chat,text,*proposal.salutation,event=self.event_id))
                    return None
                if proposal.intent == "update":
                    if self.answer_read_only(proposal):
                        return None
                    self.proposed_fields = proposal.patch
                    flagged = review_fields(self.chat.version.config.get("assistant", {}),
                                            self.facts(), proposal.patch)
                    if flagged:
                        self.trace["review_fields"] = flagged
                        self.handoff("profile_review")
                        return None
                if proposal.period:
                    from .extensions import periods
                    start=self.chat.version.config["assistant"]["calendar"]["start"]
                    if start in proposal.period and start not in proposal.patch:
                        periods.respond(self,proposal)
                        return None
                    if (any(token.startswith("@P") for token in proposal.period.values())
                            and not periods.current_window(self, now=timezone.now())):
                        self.case.focus.pop("date_window", None)
                        self.message("assistant","Подскажите, пожалуйста, какие даты сейчас вам удобны?")
                        return None
                    if start in proposal.patch and start not in proposal.spans:
                        package=periods.package(self)
                        if not package or package["from"]!=proposal.patch[start]:
                            from .extensions.question_voice import notice
                            self.message("assistant", notice(self, "start", "Уточните, пожалуйста, дату начала."))
                            return None
                        self.trace["calendar_rule"]=self.case.focus["arrival_option"]["key"]
                    self.case.focus.pop("arrival_option",None)
                    self.case.focus.pop("date_window",None)
                    self.trace["calendar"]=dict(anchor=periods.day(self).isoformat(),expressions=proposal.period)
                if proposal.consult:
                    self.consult(proposal, context)
                    return None
                if proposal.intent == "clarify" and proposal.reason == "model_clarification":
                    answer = lookup(self.chat, text)
                    if answer:
                        body, citation = answer
                        self.trace["knowledge"] = citation
                        self.extra["knowledge"] = {"key": citation["key"], "number": citation["number"]}
                        self.message("assistant", body)
                        return None
                    asked = self.asked(context)
                    if (self.next_question in self.declined and set(context["missing"]) <= self.declined.keys()
                            and self.can_consult() and not self.case.focus.get("required_choice")
                            and not self.pending_dates):
                        # No question will be delivered. Do not spend the one
                        # clarification allowed by the business process.
                        self.message("assistant", "К остальным деталям можно вернуться позже.")
                        return None
                    if (len(asked) == 1 and self.next_question in ("", asked[0])
                            and not self.case.focus.get("recheck") and not self.case.focus.get("required_choice")
                            and not getattr(self.state, "offer_id", None)):
                        hint = range_feedback(context["fields"], asked[0], text)
                        if hint:
                            self.numeric_hint[asked[0]] = hint
                            self.next_question = asked[0]
                    if not self.next_question:
                        self.next_question = self.expired_number_prompt(context, text)
                    if (not self.next_question and proposal.topic and proposal.topic not in self.declined
                            and proposal.topic in context["missing"] and proposal.topic not in self.hidden
                            and proposal.topic not in self.facts() and self.can_consult()
                            and not self.case.focus.get("required_choice") and not self.pending_dates):
                        self.next_question = proposal.topic
                        self.trace["suggested_clarification"] = proposal.topic
            if proposal.reason in ("thanks", "pause"):
                if proposal.reason == "pause":
                    self.case.focus.pop("arrival_option", None)
                    self.case.focus.pop("date_window", None)
                if proposal.withheld:
                    self.retire_prompt(proposal.withheld)
                elif proposal.unbind:
                    self.unbind_prompt(proposal.unbind)
                from .extensions.question_voice import notice
                body = "Пожалуйста!" if proposal.reason == "thanks" else "Хорошо, напишите, когда будете готовы."
                self.message("assistant", notice(self, proposal.reason, body))
                return None
            if proposal.reason == "followup" and list(proposal.patch) == self.asked(context):
                self.trace["question_event"] = self.case.focus["question"]["event"]
            if proposal.reason == "count_correction":
                self.trace["corrected_event"] = self.case.focus["last_count"]["event"]
            if self.simulator and proposal.reason == "declined_handoff":
                from .lab import assistant
                if assistant.only_refusal(self.data["text"]):
                    self.message("assistant", "Хорошо, продолжим здесь.")
                    return None
        previous_seq = self.state.seq
        if not self.simulator and proposal:
            if self.proposed_fields:
                self.mixed_answer = mixed_answer(self.chat, text, proposal.spans)
            if proposal.dismissed:
                if not self.can_dismiss(context, proposal):
                    self.handoff("verification_failed")
                    return None
                if not proposal.patch:
                    self.clear_clarification()
                    self.trace["dismissed_clarification"] = proposal.dismissed
                    self.message("assistant", "Хорошо, к этому уточнению можно вернуться позже.")
                    return None
                # Do not preserve previous links, defer another prompt, or
                # re-interpret numbers in the withdrawal as calendar fragments.
                self.on_proposal(proposal)
                if self.applied_fields:
                    self.trace["dismissed_clarification"] = proposal.dismissed
                return None
            # A withdrawal is not an invitation to ask for the same value
            # immediately. Leave required choices and explicit rechecks intact.
            if (not self.case.focus.get("recheck") and not self.case.focus.get("required_choice")
                    and not getattr(self.state, "offer_id", None)):
                self.set_aside = {k for k, v in proposal.patch.items() if v is None}
            # Never turn a rejected number into an ambiguity source.
            links = {} if self.numeric_hint or proposal.topic else self.clarification_links(
                context, proposal, self.recent("question"))
            if proposal.reason == "disputed_field":
                self.dispute = proposal.ask
                links = {}
                if (self.case.focus.get("recheck") or self.case.focus.get("required_choice")
                        or self.pending_dates or getattr(self.state, "offer_id", None)):
                    self.handoff("verification_failed")
                    return None
            self.capture_questions(context, proposal)
            self.pending_progress = self.progress_target(context, proposal)
            if proposal.verified_supplement:
                self.trace["interpretation"]["verified_supplement"] = True
            earlier = self.unanswered(context, proposal)
        self.on_proposal(proposal)
        if not self.simulator:
            item = self.case.focus.get("question")
            if item and item["event"] == self.event_id and proposal:
                item.update(links.get(item["key"], {}))
                self.keep_unanswered(earlier, item, context["facts"])
            elif item and self.trace.get("kept_after_supplement"):
                # No new outgoing question, but unrelated, explicitly addressable
                # prompts still belong to this case and keep their original age.
                self.keep_unanswered(earlier, item, context["facts"])
            return None
        if (proposal and proposal.intent == "update" and len(proposal.patch) == 1
                and self.state.seq > previous_seq and self.state.mode == "auto"
                and not proposal.dates and self.origin.get("status") not in ("unknown", "expired")):
            key, value = next(iter(proposal.patch.items()))
            if type(value) is int and self.facts().get(key) == value:
                self.case.focus["last_count"] = self.focus_item(key)

    def restore_declines(self, context):
        allowed = set(context["missing"]) - self.hidden - set(context["private"]) - self.facts().keys()
        focus = self.case.focus
        for item in [*focus.get("declined", []), focus.get("withheld")]:
            if (self.current_item(item) and item["key"] in allowed
                    and item.get("version", str(self.chat.version_id)) == str(self.chat.version_id)
                    and item.get("stage", self.case.stage) == self.case.stage):
                self.declined[item["key"]] = item

    def retain_declines(self, before):
        # A field update may replace focus entirely. Carry only a suppression
        # preference, never an old reply target, a value or an extended TTL.
        focus = self.case.focus
        focus.pop("declined", None)
        fresh = self.trace.get("withheld")
        if not fresh:
            focus.pop("withheld", None)
        if (not self.declined or self.state.mode != "auto" or before != self.case.stage
                or getattr(self.state, "offer_id", None)):
            return
        context = self.context()
        if context is None:
            return
        missing = set(context["missing"]) - self.facts().keys() - self.hidden
        kept = [dict(key=k, source=v["source"], at=v["at"], revision=self.state.seq,
                     version=str(self.chat.version_id), stage=before)
                for k, v in self.declined.items() if k != fresh and k in missing
                and 0 <= int(self.now.timestamp()) - v["at"] < 900]
        if kept:
            focus["declined"] = kept

    def unbind_prompt(self, key):
        """Uncertainty about consent is enough to stop interpreting bare replies."""
        focus = self.case.focus
        if focus.get("question", {}).get("key") == key:
            focus.pop("question")
        if "open_questions" in focus:
            focus["open_questions"] = [q for q in focus["open_questions"] if q["key"] != key]

    def retire_prompt(self, key):
        """Only agreement can suppress a future question. The field stays required."""
        self.unbind_prompt(key)
        focus = self.case.focus
        focus["withheld"] = dict(self.focus_item(key), version=str(self.chat.version_id), stage=self.case.stage)
        self.trace["withheld"] = key

    def local_turn(self, context, text):
        return False

    def expired_number_prompt(self, context, text):
        """Re-ask once on explicit uncertainty, without treating the number as an answer."""
        item = self.case.focus.get("question")
        if (not item or item["revision"] != self.state.seq or item["source"] != self.source_key()
                or int((self.reply_at or self.now).timestamp()) - item["at"] < 900
                or not re.fullmatch(r"\s*[0-9]{1,10}\s*", text) or not self.question_delivered(item["event"])):
            return ""
        candidates = [f["id"] for f in context["fields"] if f["type"] == "number"
                      and f["id"] in context["missing"] and f["id"] not in context["private"]
                      and f["min"] <= int(text) <= f["max"]]
        return item["key"] if candidates == [item["key"]] else ""

    def with_knowledge(self, body):
        if (not self.applied_fields or self.state.mode != "auto" or not self.extra.get("missing")
                or getattr(self.state, "offer_id", None) or "offer" in self.extra or "reason" in self.extra):
            return body
        answer = self.mixed_answer
        if not answer:
            return body
        prefix, citation = answer
        combined = prefix + "\n" + body
        if len(combined) > MESSAGE_CHARS:
            return body
        if self.external_channel:
            from .channels.transport import fits
            if not fits(self.chat.channel_thread.channel.provider, combined):
                return body
        self.trace.update(knowledge=citation, mixed_knowledge=True, mixed_body_digest=digest(body))
        self.extra["knowledge"] = {"key": citation["key"], "number": citation["number"]}
        return combined

    def message(self, author, body):
        if author == "assistant":
            body = self.with_knowledge(body)
        require(type(body) is str and body.strip() and len(body) <= MESSAGE_CHARS, "text")
        history = Message.objects.filter(tenant=self.tenant, conversation=self.chat)
        seq = (history.aggregate(last=Max("seq"))["last"] or 0) + 1
        Message.objects.create(tenant=self.tenant, conversation=self.chat, case_number=self.case.number,
                               command_digest=self.signature if author == "client" and self.action == "message" else "",
                               event_id=self.event_id + "/" + author, seq=seq, author=author,
                               employee=self.actor if author == "employee" else None, body=body)
        if author == "assistant":
            self.extra["reply"] = body

    def run(self, resolved=None):
        self.event_id = canonical_id(self.data.get("event_id"))
        if self.actor:
            guard_input_event(self.chat, self.event_id)
        self.key = f"{self.chat.pk}/{self.event_id}"
        self.action = self.data.get("action")
        scope = (STAFF | self.staff) if self.actor else (GUEST | self.guest)
        if type(self.action) is not str or self.action not in scope:
            raise PermissionDenied
        optional, required = scope[self.action]
        require(required <= self.data.keys() <= optional | required | {"event_id", "action", "case_id"}, "keys")
        if "case_id" in self.data:
            require(canonical_id(self.data["case_id"]) == str(self.case.pk), "case_scope")
        signature = digest([str(self.actor.pk) if self.actor else None, self.data])
        self.signature = signature
        previous = Outbox.objects.filter(tenant=self.tenant, event_key=self.key).first()
        if previous:
            if previous.payload["digest"] != signature:
                raise Conflict("event_collision")
            return {**status(self.chat, self.case), "duplicate": True}
        if closed_at(self.chat):
            raise Conflict("thread_closed")
        if self.priced and self.case.number > 1 and self.action in ("quote", "accept", "message"):
            from .aftercare_state import frozen_draft
            if frozen_draft(self.case) and (self.action != "message" or self.chat.mode == "auto"):
                raise Conflict("request_retired")
        # A two-phase read persists the client message before its command receipt.
        # An interruption can leave the message as the sole owner of the event ID.
        if self.action != "message" and Message.objects.filter(
                tenant=self.tenant, conversation=self.chat, event_id=self.event_id + "/client").exists():
            raise Conflict("event_collision")

        self.customer = Customer.objects.select_for_update().get(tenant=self.tenant,
                                                                pk=self.chat.customer_id)
        self.state = self.restore()
        before = self.case.stage
        self.now = timezone.now()
        if (self.action != "message" and not self.simulator and self.state.mode == "auto"
                and (self.case.focus.get("withheld") or self.case.focus.get("declined"))):
            context = self.context()
            if context is not None:
                self.hidden.update(context["private"])
                self.restore_declines(context)
        if (self.chat.pending_input and self.action in self.superseding and
                not Message.objects.filter(tenant=self.tenant, conversation=self.chat,
                    event_id=f"{self.chat.pending_input}/client", case_number=self.case.number).exists()):
            raise Conflict("interpretation_pending")
        if (self.chat.pending_input and self.action not in ("message", "handoff")
                and self.action not in self.superseding):
            raise Conflict("interpretation_pending")
        if self.action == "message":
            pending = self.handle_text(resolved)
            if pending:
                return pending
        elif self.action == "handoff":
            self.handoff(self.manual_reason or "guest")
        elif self.action in ("take", "take_request"):
            if self.action == "take_request":
                from .deals import locked_submission
                from .views import open_sales
                if not open_sales(self.tenant).filter(pk=self.case.pk, conversation=self.chat).exists():
                    raise Conflict("request_not_available")
                _, evidence = locked_submission(self.chat, self.case, self.actor)
                if not evidence:
                    raise Conflict("submission_unverified")
                self.trace["handoff_reason"] = "sales_request"
                self.event("handoff", {"reason": "sales_request"})
            elif self.chat.mode != "waiting":
                raise Conflict("not_waiting")
            self.event("take", {})
            self.chat.owner = self.case.assignee = self.actor
            self.message("system", "Сотрудник принял диалог.")
        elif self.action == "reply":
            if self.chat.mode != "human" or self.chat.owner_id != self.actor.pk:
                raise PermissionDenied
            self.message("employee", self.data["text"])
        else:
            self.execute()

        if self.chat.pending_input:
            self.chat.pending_input = self.chat.pending_since = None
            self.chat.save(update_fields=["pending_input", "pending_since"])
        if self.chat.mode != self.state.mode:
            self.sync_ownership()
            self.chat.epoch += 1
            self.chat.mode = self.state.mode
            self.chat.save(update_fields=["mode", "owner", "epoch"])
            Outbox.objects.filter(tenant=self.tenant, conversation=self.chat, state="queued",
                                  topic="assistant.send").update(state="cancelled")
        # Some actions (including pause) never advance the field revision.
        if "delivery_failure" not in self.trace:
            if "consultation" not in self.trace:
                self.case.focus.pop("last_guide", None)
            self.retain_declines(before)
        self.case.fields, self.case.revision = self.facts(), self.state.seq
        self.case.save()
        payload = {"case": str(self.case.pk), "case_number": self.case.number,
                   "event": self.event_id, "action": self.action,
                   "from": before, "to": self.case.stage, "mode": self.chat.mode,
                   "revision": self.state.seq, "digest": signature}
        Audit.objects.create(tenant=self.tenant, actor=self.actor, topic="case.command",
                             payload={**payload, **self.trace})
        Outbox.objects.create(tenant=self.tenant, conversation=self.chat, epoch=self.chat.epoch,
                              topic="case.changed", event_key=self.key, payload=payload)
        return {**status(self.chat, self.case), **self.extra}

    def sync_ownership(self):
        """One conversation has one responder. Replay the transition in each case."""
        cases = Case.objects.filter(tenant=self.tenant, conversation=self.chat)
        # Both allowed transitions originate without an owner (auto or waiting).
        if cases.filter(assignee__isnull=False).exists():
            raise Conflict("projection_mismatch")
        siblings = cases.exclude(pk=self.case.pk)
        kind = "take" if self.state.mode == "human" else "handoff"
        payload = {} if kind == "take" else {"reason": "conversation_handoff"}
        for other in siblings.order_by("number"):
            peer = type(self)(self.chat, self.actor, case=other)
            peer.state = peer.restore()
            peer.event_id, peer.now = self.event_id, self.now
            if self.action == "take_request":
                peer.event("handoff", {"reason": "conversation_handoff"})
            peer.event(kind, payload)
            if peer.state.mode != self.state.mode:
                raise Conflict("projection_mismatch")
            other.assignee = self.case.assignee
            other.revision = peer.state.seq
            other.save(update_fields=["assignee", "revision", "focus", "updated_at"])
            self.trace.setdefault("related_cases", []).append(str(other.pk))

    def handoff(self, reason):
        if self.chat.mode != "auto":
            raise Conflict("already_transferred")
        self.trace["handoff_reason"] = reason
        self.event("handoff", {"reason": reason})
        notice = "Запрос в очереди. Ожидаем сотрудника."
        usage = self.trace.get("interpretation", {}).get("usage") or {}
        if any(check.get("code") == "output_limit" for check in usage.get("checks", [])):
            notice = "Не удалось проверить все детали. Сообщение в очереди. Ответ сотрудника появится в этом чате."
        if (os.getenv("LAB_WEB_ONLY")=="1" and not self.external_channel and not self.actor
                and reason in ("provider_error","verification_failed","invalid_response","model_disabled",
                               "interpretation_timeout","model_handoff","inventory_delivery_stale")):
            from .guest_availability import _language
            locale=_language((self.data or {}).get("text",""),{"_locale":self.reply_language})
            notice={
                "ru":"Не удалось надёжно проверить ответ ассистента. Запрос в очереди. Сотрудник сможет проверить детали в этом чате.",
                "en":"The assistant could not reliably verify an answer. Your request is in the queue for staff review in this chat.",
                "ky":"Жардамчы жоопту ишенимдүү текшере алган жок. Өтүнүч кезекке өткөрүлдү. Кызматкер маалыматты ушул чатта тактай алат."
            }[locale]
        self.extra["queue_notice"] = notice
        self.message("system", notice)

    def clarify_origin(self, question):
        status = self.origin.get("status")
        if status in ("unknown", "expired"):
            return "Мне не видно содержание публикации. Уточните, пожалуйста, о чём она?"
        topic = self.origin.get("summary", "")
        # Quote only short approved topic names, never arbitrary captions, URLs or amounts.
        if status == "approved" and re.fullmatch(r"[A-Za-zА-Яа-яЁёӨөҮүҢң -]{2,64}", topic):
            return f"Вы спрашиваете о публикации «{topic}»? " + question
        return question

