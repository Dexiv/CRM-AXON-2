"""Synthetic schema 1 dialogues. Collection groups never grant an operation."""
from django.test import SimpleTestCase, TestCase, override_settings

from . import studio
from .extensions import sales
from .models import Audit, Case, Offer
from .test_api import BASE, HOTEL, STAY, Lab, accept, command, post
from .test_instructions import example
from .test_prompt_rehearsal import answer


PARTY = {"id": "party", "title": "Состав группы", "fields": ["adults", "children_ages"]}
DATES = {"id": "period", "title": "Период", "fields": ["check_in", "check_out"]}
ROOMS = {"id": "stay", "title": "Размещение", "fields": ["rooms", "category"]}
SPORT = BASE + "/profiles/sport"


class CollectionSettings(SimpleTestCase):
    def test_disabled_partial_and_complete_orders(self):
        config = sales.template("hotel", "demo")
        config["assistant"] = sales.starter_guidance("hotel")
        for steps in ([], [PARTY], [DATES, ROOMS, PARTY]):
            config["assistant"]["collection_steps"] = steps
            studio.validate("demo", config)

    def test_invalid_references_rules_or_sensitive_labels_fail_before_publication(self):
        config = sales.template("hotel", "demo")
        config["profile"]["fields"].append({"id": "custom_note", "title": "Заметка",
                                             "type": "text", "required": [], "max_length": 40})
        config["assistant"] = sales.starter_guidance("hotel")
        invalid = [
            None, False, "party", {}, [None], [PARTY] * 33, [{"id": "empty"}],
            [PARTY, DATES | {"id": PARTY["id"]}], [PARTY, DATES | {"title": "СОСТАВ ГРУППЫ"}],
            [PARTY, DATES | {"fields": ["adults"]}], [PARTY | {"operations": ["request"]}],
            [PARTY | {"when": None}], [PARTY | {"title": "  "}], [PARTY | {"id": "../bad"}],
            [PARTY | {"title": "Телефон клиента"}], [PARTY | {"id": "token"}],
            *([PARTY | {"fields": fields}] for fields in (
                [], None, "adults", [["adults"]], ["rooms", "rooms"], ["contact"],
                ["custom_note"], ["session_id"], ["price"], ["absent"])),
        ]
        for steps in invalid:
            with self.subTest(steps=steps), self.assertRaisesRegex(ValueError, r"^assistant\.collection_steps"):
                config["assistant"]["collection_steps"] = steps
                studio.validate("demo", config)

    def test_general_process_keeps_its_own_steps(self):
        config = example("apparel")
        config["assistant"]["collection_steps"] = [PARTY | {"fields": ["size"]}]
        with self.assertRaisesRegex(ValueError, "^assistant"):
            studio.validate("apparel", config)


@override_settings(AXON_SIMULATOR=False, AXON_FIXTURES=True)
class CollectionFlow(Lab, TestCase):
    def edit(self, url, **data):
        response = post(self.admin, url, data)
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()

    def draft(self, steps, order=(), url=HOTEL):
        config = self.admin.get(url).json()["config"]
        config["assistant"].update(collection_steps=steps, question_order=list(order))
        self.edit(url, action="save", revision=2, config=config)

    def quote(self, **facts):
        data = command("quote", **({"fields": facts} if facts else {}))
        result = self.send(data)
        trace = Audit.objects.get(topic="case.command", payload__event=data["event_id"]).payload
        return result, (trace.get("collection_stage"), trace.get("asked"))

    def test_group_then_priority_then_model_and_ungrouped_fallback(self):
        self.draft([PARTY, ROOMS], ["check_in", "rooms", "adults"])
        first, second, third = self.edit(HOTEL, action="test_chat", revision=3,
            messages=["Один номер", "2", "без детей"], proposals=[
                answer(("rooms", 1, "Один номер"), ask="children_ages"),
                answer(("adults", 2, "2"), ask="check_in"),
                answer(("children_ages", "none", "без детей"))])["steps"]
        self.assertEqual([s["asked"] for s in (first, second, third)], ["adults", "children_ages", "check_in"])
        self.assertIn("check_in", first["missing"])
        self.assertEqual(third["fields"], {"rooms": 1, "adults": 2, "children_ages": "none"})
        # Without a configured preference in this group, the model can select
        # a different pending date, even though the profile lists arrival first.
        self.edit(HOTEL, action="save", revision=3, config=self.admin.get(HOTEL).json()["config"] | {
            "assistant": sales.starter_guidance("hotel") | {"collection_steps": [DATES, PARTY]}})
        chosen, = self.edit(HOTEL, action="test_chat", revision=4, messages=["Один номер"],
                            proposals=[answer(("rooms", 1, "Один номер"), ask="check_out")])["steps"]
        self.assertEqual(chosen["asked"], "check_out")

    def test_group_pinned_to_conversation_across_publication_and_rollback(self):
        self.draft([ROOMS, PARTY])
        self.edit(HOTEL, action="publish", revision=3)
        self.assertEqual(self.quote()[1], (None, "check_in"))
        self.open()
        self.edit(HOTEL, action="rollback", revision=4, number=1)
        self.assertEqual(self.quote()[1], ("stay", "rooms"))
        self.assertEqual(self.quote(rooms=1)[1], ("party", "adults"))
        self.assertEqual(self.quote(adults=2, children_ages="none")[1], (None, "check_in"))
        self.open()
        self.assertEqual(self.quote()[1], (None, "check_in"))

    def test_pending_period_precedes_groups_even_without_question_order(self):
        self.draft([ROOMS, DATES])
        first, second = self.edit(HOTEL, action="test_chat", revision=3,
            messages=["С 10 по 12 февраля, 2 взрослых", "2027"], proposals=[
                answer(("adults", 2, "2 взрослых"), ask="check_in"),
                answer(("check_in", "2027-02-10", "2027"), ("check_out", "2027-02-12", "2027"))])["steps"]
        self.assertEqual((first["asked"], second["asked"]), ("check_in", "rooms"))
        self.assertEqual(second["fields"]["check_out"], "2027-02-12")

    def test_conflict_and_recheck_precede_groups(self):
        self.draft([DATES, ROOMS, PARTY | {"fields": ["guest_count"]}])
        self.edit(HOTEL, action="publish", revision=3)
        self.open()
        self.assertEqual(self.quote(guest_count=1, adults=3)[1], ("party", "guest_count"))
        self.open()
        self.quote(rooms=1)
        case = Case.objects.get(conversation_id=self.path.rsplit("/", 1)[-1])
        case.focus["recheck"] = ["rooms"]
        case.save(update_fields=["focus"])
        self.assertEqual(self.quote()[1], ("stay", "rooms"))

    def test_completed_group_does_not_skip_unlisted_requirements_or_consent(self):
        self.draft([ROOMS])
        self.edit(HOTEL, action="publish", revision=3)
        self.open()
        partial, question = self.quote(rooms=1)
        self.assertEqual((partial["stage"], question), ("intake", (None, "check_in")))
        self.assertFalse(Offer.objects.exists())
        quoted, question = self.quote(**STAY)
        self.assertEqual((quoted["stage"], question, quoted["missing"]), ("offered", (None, None), ["contact"]))
        self.assertEqual(quoted["offer"]["total"], "20000.00")
        self.assertEqual(self.send(accept(quoted["offer"]))["stage"], "requested")

    def test_sport_session_only_after_service_and_only_for_class(self):
        self.draft([{"id": "lesson", "title": "Занятие", "fields": ["session_id"]},
                    {"id": "choice", "title": "Выбор", "fields": ["service", "kind"]}],
                   ["session_id", "participants"], SPORT)
        self.edit(SPORT, action="publish", revision=3)
        self.open("sport")
        first, question = self.quote(kind="class")
        self.assertEqual(question, ("choice", "service"))
        self.assertIn("session_id", first["missing"])
        self.assertEqual(self.quote(service="yoga")[1], ("lesson", "session_id"))
        self.assertEqual(self.quote(session_id="slot-1")[1], (None, "participants"))
        self.assertEqual(self.issue({"participants": 2})["total"], "1000.00")
        revised, question = self.quote(service="swimming")
        self.assertEqual((revised["stage"], question), ("intake", ("lesson", "session_id")))
        self.open("sport")
        result, question = self.quote(service="yoga", kind="membership")
        self.assertEqual((result["missing"], question), (["participants"], (None, "participants")))
        self.assertEqual(self.issue({"participants": 1})["rate_id"], "yoga-membership")

    def test_sport_without_groups_defers_model_session_hint_until_service(self):
        steps = self.edit(SPORT, action="test_chat", revision=2,
            messages=["class", "2 участника", "yoga", "slot-1"], proposals=[
                answer(("kind", "class", "class"), ask="participants"),
                answer(("participants", 2, "2 участника"), ask="session_id"),
                answer(("service", "yoga", "yoga")),
                answer(("session_id", "slot-1", "slot-1"))])["steps"]
        self.assertEqual(steps[1]["interpretation"]["requested"], "session_id")
        self.assertEqual(steps[1]["missing"], ["service", "session_id"])
        self.assertEqual([step["asked"] for step in steps], ["participants", "service", "session_id", None])
        self.assertEqual(steps[-1]["calculation"]["total"], "1000.00")

    def test_sport_empty_groups_do_not_prioritize_session_before_service_or_after_reset(self):
        self.draft([], ["session_id"], SPORT)
        self.edit(SPORT, action="publish", revision=3)
        self.open("sport")
        self.assertEqual(self.quote(kind="class", participants=2)[1], (None, "service"))
        self.assertEqual(self.quote(service="yoga")[1], (None, "session_id"))
        original = self.issue({"session_id": "slot-1"})
        revised, question = self.quote(service=None)
        self.assertEqual((revised["stage"], question), ("intake", (None, "service")))
        self.assertEqual(revised["missing"], ["service", "session_id"])
        self.send(accept(original), 409)
        self.assertEqual(self.quote(service="swimming")[1], (None, "session_id"))
