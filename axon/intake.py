"""Binding of the pure data-driven process to the shared transactional writer."""
from .core import process
from .core.common import Conflict, digest
from .models import CaseEvent, Submission
from .workflow import Turn


class IntakeTurn(Turn):
    guest = {"update": (set(), {"fields", "revision"}), "submit": (set(), {"revision"})}
    superseding = frozenset({"update"})

    @staticmethod
    def initial(config):
        return process.start(config["profile"]).stage

    def restore(self):
        state = process.start(self.profile)
        rows = CaseEvent.objects.filter(tenant=self.tenant, case=self.case).order_by("seq")
        for row in rows:
            if row.seq != state.seq + 1:
                raise Conflict("event_gap")
            state = process.advance(self.profile, state, row.kind, row.payload)
        if (state.seq, state.mode, state.stage, state.facts) != (
                self.case.revision, self.chat.mode, self.case.stage, self.case.fields):
            raise Conflict("projection_mismatch")
        return state

    def project(self, kind, payload):
        updated = process.advance(self.profile, self.state, kind, payload)
        if kind == "fields":
            # Retain the reason to ask again, never a copy of the discarded value.
            invalidated = self.state.facts.keys() - updated.facts.keys() - payload.keys()
            visible = invalidated.difference(self.profile["private"])
            if visible:
                self.trace["invalidated_fields"] = sorted(visible)
        self.case.stage = updated.stage
        return updated

    def facts(self):
        return self.state.facts

    def submission_record(self, operations):
        record = Submission.objects.filter(tenant=self.tenant, case=self.case).first()
        if record and digest(record.snapshot) == digest(self.facts()):
            return record, "submit", "submit", {}

    def detail(self):
        result = process.next_step(self.profile, self.state)
        if self.chat.pending_input and not self.data:
            result["allowed"] = [k for k in result["allowed"] if k != "submit"]
        if self.state.stage == "submitted":
            result["submission"] = Submission.objects.get(tenant=self.tenant, case=self.case).id
        return result

    def context(self):
        if self.state.stage == "submitted":
            return None
        lexicon = None
        if self.simulator:
            from .lab import phrases
            lexicon = phrases.vocabulary(self.chat.version.config.get("phrases"))
        return {"fields": self.profile["fields"], "facts": self.facts(), "lexicon": lexicon,
                "missing": self.detail()["missing"], "private": set(self.profile["private"])}

    def clear_clarification(self):
        if self.state.misses:
            self.event("dismiss", {})
        super().clear_clarification()

    def apply_consultation(self, key, patch):
        if key not in self.detail()["missing"]:
            raise ValueError("inactive_topic")
        if patch:
            candidate = process.correct(self.profile,self.state,patch)
            if (candidate.facts != self.facts() | patch or candidate.stage != self.state.stage
                    or key not in process.next_step(self.profile,candidate)["missing"]
                    or process.requires_handoff(self.profile,candidate)):
                raise ValueError("not_independent")
            self.event("fields",patch)

    def on_proposal(self, proposal):
        if self.state.stage == "submitted":
            self.handoff("after_submission")
            return
        if proposal.intent == "handoff":
            self.handoff(proposal.reason)
            return
        if proposal.intent == "update":
            try:
                candidate = process.correct(self.profile, self.state, proposal.patch)
            except ValueError:
                # A valid literal may belong to an inactive branch.
                pass
            else:
                if proposal.dismissed and (candidate.facts != self.facts() | proposal.patch
                        or proposal.dismissed not in process.next_step(self.profile, candidate)["missing"]):
                    self.handoff("verification_failed")
                    return
                # Repeating an old fact cannot reset the clarification limit.
                if self.simulator or candidate.facts != self.state.facts:
                    if self.review_resets(candidate.facts, self.profile["private"]):
                        return
                    self.event("fields", proposal.patch)
                    self.prompt()
                    return
        if self.state.misses or (not self.simulator and not self.next_question):
            self.handoff("repeated_ambiguity")
        else:
            self.event("clarify", {})
            self.prompt()

    def prompt(self):
        if process.requires_handoff(self.profile, self.state):
            self.handoff(process.HANDOFF_REASON)
            self.extra.update(self.detail(), fields=self.facts())
            return
        self.extra.update(self.detail(), fields=self.facts())
        if self.external_channel and (not self.extra["missing"] or
                                      self.extra["missing"][0] in self.profile["private"]):
            # Messenger clients have no AXON review form or authenticated submit button.
            self.handoff("needs_secure_form")
            return
        if self.state.misses and self.simulator:
            if self.external_channel:
                body = self.clarify_origin("Что именно вы хотели бы узнать?")
            else:
                body = "Не удалось однозначно понять ответ. Уточните значение или исправьте поле в форме."
        elif self.extra["missing"]:
            titles = {f["id"]: f["title"] for f in self.profile["fields"]}
            pending = self.select_questions(self.extra["missing"], 3)
            if pending[0] in self.profile["private"]:
                body = f"Заполните поле «{titles[pending[0]]}» в форме."
            else:
                self.remember_question(pending[:3])
                if self.simulator:
                    body = "Уточните, пожалуйста, " + ", ".join(titles[k] for k in pending[:3]) + "."
                else:
                    body = f"Что указать в поле «{titles[pending[0]]}»?"
                body = self.question_text(pending, body)
        else:
            body = "Проверьте заполненные данные. После вашего подтверждения отправлю заявку."
        self.message("assistant", body)

    def execute(self):
        revision = self.data["revision"]
        if type(revision) is not int or revision != self.state.seq:
            raise Conflict("stale_revision")
        if self.action == "update":
            self.event("fields", self.data["fields"])
            self.message("client", "Данные уточнены в форме")
            self.prompt()
            return
        self.event("submit", {})
        receipt = Submission.objects.create(tenant=self.tenant, case=self.case, action_key=self.key,
                                            snapshot=self.facts())
        self.extra["submission"] = receipt.id
        self.message("client", "Подтверждаю отправку заявки")
        self.message("assistant", "Заявка зарегистрирована.")

