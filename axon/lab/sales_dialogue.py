"""Historical, synthetic comparison only. Never invoked on the model route."""
import re

from ..core.proposal import Proposal
from ..extensions import sales
from ..extensions.sales_flow import current_offer, quote_text
from ..models import Offer
from . import clarification, date_hints, revisions, stay_context


_REPEAT_AMOUNT = re.compile(
    r"(?:(?:а|и|напомните|повторите|подскажите)[ ,]+)?(?:сколько(?: стоит| всего| итого| выходит|"
    r" получится| в итоге)?|какая (?:стоимость|цена|сумма)|итого|цена|стоимость|сумма)"
    r"(?:,?\s+пожалуйста)?[?!. ]*", re.I)


def legacy_values(patch):
    if patch.get("children_ages", "").strip().casefold() in ("нет", "без детей", "no children", "жок"):
        return {**patch, "children_ages": "none"}
    return patch


def clarify(self, proposal):
    vocab = self.context()["lexicon"]
    pair = vocab.get("range", ())
    text = self.data["text"]
    suggestion = date_hints.suggest(text, self.context())
    if suggestion:
        self.trace["date_hint"] = suggestion["kind"]
    if self.case.focus.get("clarified"):
        self.handoff("repeated_ambiguity")
        return
    with_date = clarification.mentions_date(text)
    if (self.state.fields and not (pair and with_date)
            and revisions.change_hint(text, vocab, self.state.fields)):
        self.handoff("unresolved_change")
        return
    # A mixed request may have an unrecognised product or condition.
    # Require a choice before any quote, including a later form command.
    unresolved = (suggestion or with_date
                  or revisions.possible_replacement(text, vocab))
    if unresolved and (selection := vocab.get("selection")):
        self.case.focus["required_choice"] = selection
        self.trace["required_choice"] = selection
    reset = set()
    # Once interpretation failed, wording alone cannot prove the prior
    # party is still valid. Keep a record but require explicit evidence.
    quantities = [k for k in vocab.get("quantity_group", ()) if k in self.state.fields]
    if with_date:
        reset.update(pair)
        reset.update(quantities)
        if not pair and self.state.fields:
            self.handoff("unresolved_change")
            return
    elif quantities:
        self.case.focus["recheck"] = quantities
        self.trace["recheck"] = quantities
    if unresolved:
        reset.add(self.case.focus.get("required_choice"))
    reset.intersection_update(self.state.fields)
    if reset:
        self.record_fields(dict.fromkeys(reset))
        self.case.focus["clarified"] = True
        self.extra["missing"] = self.needed()
        question = (suggestion["prompt"] if suggestion else
                    "Укажите обе даты с годом, пожалуйста." if reset.intersection(pair)
                    else self.question(self.needed()))
        self.message("assistant", "Прежние параметры сняты. " + question)
        return
    needs = self.needed()
    self.case.focus["clarified"] = True
    self.extra["missing"] = needs
    self.trace["clarification"] = {"missing": needs}
    if proposal.reason == "private_field":
        question = "Контактные данные укажите в защищённой форме."
        if self.external_channel:
            self.handoff("needs_secure_form")
            return
    elif proposal.reason == "relative_quantity":
        question = "Укажите общее количество по каждому параметру для всей заявки, пожалуйста."
    elif suggestion:
        question = suggestion["prompt"]
    else:
        question = self.question(needs) if needs else "Что именно вы хотели бы уточнить?"
    self.message("assistant", self.clarify_origin(question))
    return


def local_turn(self, context, text):
    now = int(self.now.timestamp())
    source = self.source_key()
    dates = self.case.focus.get("dates")
    if len(text) <= 96 and _REPEAT_AMOUNT.fullmatch(text.strip()) and not self.external_channel:
        if self.state.offer_id:
            verified_offer = current_offer(self.chat, self.case, self.state)
            if not verified_offer:
                self.handoff("quote_recheck_failed")
            else:
                # No expiry extension, new offer or implied acceptance.
                self.trace["repeated_offer"] = str(verified_offer["id"])
                self.extra["offer"] = verified_offer
                self.message("assistant", quote_text(Offer.objects.get(
                    tenant=self.tenant, case=self.case, pk=verified_offer["id"])))
            return True
        if self.recent("dates"):
            self.message("assistant", "Для расчёта нужен год поездки.")
            return True
        if self.state.fields and self.needed():
            self.extra["missing"] = self.needed()
            self.message("assistant", self.question(self.needed()))
            return True
    if (dates and dates["source"] == source and dates["revision"] == self.case.revision
            and 0 <= now - dates["at"] < 900):
        try:
            patch, offsets = clarification.continue_range(text, dates, context)
        except ValueError:
            self.case.focus.pop("dates", None)
            self.case.focus["clarified"] = True
            self.message("assistant", "Такой даты в этом году нет. Укажите обе даты с годом.")
            return True
        if patch:
            if not self.question_delivered(dates.get("prompt", dates["event"])):
                # The next outbound message supersedes any still queued question.
                # Preserve the original expiry and evidence, never rebind the year.
                dates["prompt"] = self.event_id
                self.trace["awaiting_delivery"] = True
                self.message("assistant", "Уточните год для этих дат или напишите обе даты полностью.")
                return True
            self.trace["range_input"] = dates["event"]
            self.trace["interpretation"] = {
                "intent": "update", "provider": "local_rules_v4", "attempts": 0,
                "reason": "explicit_year", "spans": offsets}
            self.on_proposal(Proposal("update", patch, "explicit_year", 0, offsets))
            return True
    if answer_from_catalog(self, context, text):
        return True
    if self.profile["adapter"] == "exely":
        if (self.case.stage == "intake" and not self.state.offer_id and not self.case.focus
                and (party := stay_context.party_interval(text, context))):
            if party["unresolved"]:
                self.case.focus["required_choice"] = "category"
                self.trace["required_choice"] = "category"
            self.trace["party_hint"] = {"total": party["total"], "span": party["span"]}
            self.trace["interpretation"] = {"provider": "local_rules_v4", "attempts": 0,
                "intent": "clarify", "reason": "party_interval", "spans": party["spans"]}
            defer_dates(self, party["dates"], party["patch"], party["total"])
            return True
        if (self.case.stage == "intake" and self.needed()
                and stay_context.duration_matches(text, context["facts"])):
            self.extra["missing"] = self.needed()
            self.message("assistant", "Продолжительность совпадает с датами. " + self.question(self.needed()))
            return True
    candidate = clarification.candidate(text, context)
    if not candidate:
        return False
    defer_dates(self, candidate, {})
    return True

def answer_from_catalog(self, context, text):
    # A bare identifier is meaningful only for the requested public field.
    # Do not accept arbitrary free text or assume an identifier is available.
    if not context["asked"]:
        return False
    key = context["asked"][0]
    raw = text.strip()
    if not context["lexicon"]["fields"].get(key, {}).get("catalog_code"):
        return False
    if not sales.looks_like_code(raw):
        return False
    if not sales.known_code(self.chat.version.config, key, raw, context["facts"]):
        if self.case.focus.get("bad_code"):
            self.handoff("unresolved_code")
            return True
        self.case.focus["bad_code"] = True
        self.remember_question([key])
        self.extra["missing"] = self.needed()
        self.message("assistant", "Не удалось проверить код. Сверьте его с выбранной услугой и пришлите ещё раз.")
        return True
    start = text.index(raw)
    spans = {key: [start, start + len(raw)]}
    self.trace["question_event"] = self.case.focus["question"]["event"]
    self.trace["interpretation"] = {"provider": "local_rules_v4", "attempts": 0,
                                    "intent": "update", "reason": "catalog_code", "spans": spans}
    self.on_proposal(Proposal("update", {key: raw}, "catalog_code", 0, spans))
    return True

def defer_dates(self, candidate, patch, party_total=None):
    pair = candidate["keys"]
    self.case.focus.pop("question", None)
    # Exactly one fields event for both the correction and the retained facts.
    update = {**patch, **dict.fromkeys(set(pair).intersection(self.state.fields))}
    if update:
        self.record_fields(update)
    self.case.stage = "intake"
    self.case.focus.pop("clarified", None)
    source = self.source_key()
    self.case.focus["dates"] = {**candidate, "event": self.event_id, "at": int(self.now.timestamp()),
                                "revision": self.state.seq, "source": source}
    self.extra["missing"] = self.needed()
    self.trace["clarification"] = {"missing": ["year"], "retained": sorted(patch)}
    first, last = candidate["days"]
    month = candidate["month"]
    if party_total:
        self.case.focus["party_total"] = party_total
        self.message("assistant", f"На какой год проверить {first:02d}.{month:02d}–{last:02d}.{month:02d}? "
                     f"Можно ответить только годом. Вы указали гостей — {party_total}. "
                     "Если удобно, сразу укажите число взрослых, возраст детей или «без детей» и число номеров.")
        return
    self.message("assistant", f"На какой год вы планируете даты с {first:02d}.{month:02d} по {last:02d}.{month:02d}?")


