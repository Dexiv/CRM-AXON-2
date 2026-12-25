"""Priorities are part of the pinned script. They never create requirements."""
from django.test import SimpleTestCase, TestCase, override_settings

from . import studio
from .core.questions import choose
from .models import Case
from .test_api import BASE, HOTEL, Lab, command, post
from .test_instructions import example
from .test_prompt_rehearsal import answer


class QuestionOrderSettings(SimpleTestCase):
    def test_partial_public_list_and_empty_default(self):
        config = example("apparel")
        for order in ([], ["quantity"], ["color", "size", "fulfillment"]):
            config["assistant"]["question_order"] = order
            studio.validate("apparel", config)
        for invalid in (None, True, {}, "size", [["size"]], [3], ["size", "size"],
                        ["unknown"], ["shipping_address"], ["size", ""]):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, r"^assistant\.question_order$"):
                config["assistant"]["question_order"] = invalid
                studio.validate("apparel", config)

    def test_priority_is_restricted_to_current_needs(self):
        needs = ["a", "b", "c"]
        self.assertEqual(choose([], ["a"], "b", required=["c"]), "")
        self.assertEqual(choose(needs, ["d"], "d"), "a")
        self.assertEqual(choose(needs, [], "b"), "b")
        self.assertEqual(choose(needs, ["d", "c", "a"], "b"), "c")
        self.assertEqual(choose(needs, ["a"], "b", required=["d", "c"]), "c")
        self.assertEqual(needs, ["a", "b", "c"])


@override_settings(AXON_SIMULATOR=False, AXON_FIXTURES=True)
class QuestionOrderFlow(Lab, TestCase):
    def edit(self, url=HOTEL, **data):
        response = post(self.admin, url, data)
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()

    def draft(self, order, url=HOTEL):
        config = self.admin.get(url).json()["config"]
        config["assistant"]["question_order"] = order
        self.edit(url, action="save", revision=2, config=config)

    def trial(self, messages, proposals, url=HOTEL, revision=3):
        return self.edit(url, action="test_chat", revision=revision, messages=messages, proposals=proposals)["steps"]

    def test_the_question_actually_asked_binds_a_short_reply(self):
        self.draft(["adults", "rooms"])
        first, second = self.trial(["Один номер", "2"], [
            answer(("rooms", 1, "Один номер"), ask="check_in"), answer(("adults", 2, "2"))])
        self.assertEqual(first["interpretation"]["requested"], "check_in")
        self.assertEqual(first["asked"], "adults")
        self.assertIn("взрослых", first["reply"])
        self.assertEqual(second["fields"], {"adults": 2, "rooms": 1})
        self.assertEqual(second["asked"], "check_in")

    def test_period_survives_an_interleaved_fact_before_the_year(self):
        self.draft(["rooms"])
        for ask in ("check_in", ""):
            first, second, last = self.trial(["С 10 по 12 февраля, 2 взрослых", "без детей", "2027"], [
                answer(("adults", 2, "2 взрослых"), ask=ask),
                answer(("children_ages", "none", "без детей"), ask="rooms"),
                answer(("check_in", "2027-02-10", "2027"), ("check_out", "2027-02-12", "2027"))])
            self.assertEqual([first["asked"], second["asked"], last["asked"]], ["check_in", "check_in", "rooms"])
            self.assertEqual(last["fields"]["check_out"], "2027-02-12")

    def test_sport_optional_session_only_becomes_eligible_for_a_class(self):
        url = BASE + "/profiles/sport"
        self.draft(["session_id", "participants"], url)
        first, second = self.trial(["yoga", "class"], [
            answer(("service", "yoga", "yoga"), ask="kind"), answer(("kind", "class", "class"))], url)
        self.assertNotIn("session_id", first["missing"])
        self.assertEqual((first["asked"], second["asked"]), ("participants", "session_id"))

    def test_private_form_and_current_step_take_precedence(self):
        url = BASE + "/profiles/apparel"
        config = example("apparel")
        config["assistant"]["question_order"] = ["fulfillment", "color"]
        # The first field of the current step can only be supplied on a secure form.
        config["profile"]["private"].append("size")
        for block in ("questions", "field_guidance"):
            config["assistant"][block].pop("size")
        self.edit(url, action="create", revision=0, template="general")
        self.edit(url, action="save", revision=1, config=config)
        step, = self.trial(["Худи"], [answer(("item", "Худи", "Худи"), ask="color")], url, revision=2)
        self.assertIsNone(step["asked"])
        self.assertIn("форме", step["reply"])
        self.assertNotIn("fulfillment", step["missing"])

    def test_conflict_and_recheck_precede_ordinary_questions(self):
        self.draft(["adults"])
        self.edit(action="publish", revision=3)
        self.open()
        conflict = self.send(command("quote", fields={"guest_count": 4, "adults": 2, "children_ages": "none"}))
        self.assertIn("не совпадает", conflict["reply"])
        self.open()
        self.send(command("quote", fields={"rooms": 2}))
        case = Case.objects.get(conversation_id=self.path.rsplit("/", 1)[-1])
        case.focus["recheck"] = ["rooms"]
        case.save(update_fields=["focus"])
        self.send(command("quote"))
        case.refresh_from_db()
        self.assertEqual(case.focus["question"]["key"], "rooms")

    def test_publish_and_rollback_do_not_reorder_existing_chats(self):
        self.draft(["adults"])
        self.edit(action="publish", revision=3)
        self.assertEqual(self.send(command("quote"))["reply"], "Когда планируете заехать?")
        self.open()
        self.edit(action="rollback", revision=4, number=1)
        self.assertIn("взрослых", self.send(command("quote"))["reply"])
        self.open()
        self.assertEqual(self.send(command("quote"))["reply"], "Когда планируете заехать?")
