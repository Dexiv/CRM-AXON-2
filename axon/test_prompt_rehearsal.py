"""Draft trials exercise the real workflow with synthetic model outputs only."""
import os
from unittest.mock import patch

from django.test import TestCase, override_settings

from . import studio
from .core import reasoning
from .models import Profile
from .test_api import BASE, HOTEL, Lab, command, post
from .test_instructions import APPAREL, example
from .test_rehearsal import inventory


SHOP = BASE + "/profiles/apparel"


def answer(*changes, ask="", intent="update"):
    return {"intent": intent, "ask": ask, "changes": [
        {"field": key, "value": str(value), "evidence": evidence} for key, value, evidence in changes]}


@override_settings(AXON_SIMULATOR=True, AXON_FIXTURES=True)
class PromptTrials(Lab, TestCase):
    def setUp(self):
        super().setUp()
        studio.change(self.org, self.actor, "apparel", {"action": "create", "revision": 0, "template": "general"})
        studio.change(self.org, self.actor, "apparel", {"action": "save", "revision": 1, "config": example("apparel")})

    def trial(self, messages, *, url=SHOP, status=200, client=None, **extra):
        before = inventory()
        profiles = Profile.objects.order_by("id").values_list("id", "draft", "draft_revision", "active_id")
        original = list(profiles)
        data = {"action": "test_chat", "revision": 2, "messages": messages, **extra}
        with patch.dict(os.environ, {"AXON_MODEL_ORGS": str(self.org.pk)}), \
                patch("axon.core.model_transport.propose") as propose, \
                patch("axon.core.model_transport.verify") as verify, \
                patch("axon.core.openai_provider.provide") as legacy:
            response = post(client or self.admin, url, data)
            for remote in (propose, verify, legacy):
                remote.assert_not_called()
        self.assertEqual(response.status_code, status, response.content)
        self.assertEqual(inventory(), before)
        self.assertEqual(list(profiles.all()), original)
        return response.json()

    def test_no_proposals_reports_actual_engine_and_never_uses_org_opt_in(self):
        disabled = self.trial(["Нужна футболка", "Спасибо"])
        self.assertEqual(disabled["engine"], "model_disabled_in_preview")
        self.assertEqual(disabled["steps"][0]["reason"], "model_disabled")
        self.assertEqual(disabled["skipped"], 1)
        local = self.trial(["2 взрослых"], url=HOTEL)
        self.assertEqual(local["engine"], "legacy_simulator")
        self.assertEqual(local["steps"][0]["fields"], {"adults": 2})
        self.trial(["2 взрослых"], url=HOTEL, status=400, proposals=[answer(("adults", 2, "2"))])
        with self.settings(AXON_SIMULATOR=False):
            self.assertEqual(self.trial(["2 взрослых"], url=HOTEL)["engine"], "model_disabled_in_preview")

    def test_each_check_uses_current_draft_packet_and_previous_question(self):
        with patch.object(reasoning, "checked", wraps=reasoning.checked) as check:
            trial = self.trial(["Худи M, Синий", "1", "Самовывоз"], proposals=[
                answer(("item", "Худи", "Худи"), ("size", "M", "M"), ("color", "Синий", "Синий"),
                       ask="quantity"),
                answer(("quantity", 1, "1")),
                answer(("fulfillment", "Самовывоз", "Самовывоз")),
            ])
        self.assertTrue(trial["simulation"])
        self.assertEqual((trial["engine"], trial["skipped"]), ("scripted_proposals", 0))
        self.assertEqual(check.call_count, 3)
        second = check.call_args_list[1].args[0]
        self.assertEqual(second["instructions"], example("apparel")["assistant"]["instructions"])
        self.assertEqual(second["asked"], ["quantity"])
        self.assertEqual(second["facts"]["size"], "M")
        self.assertNotIn("shipping_address", str(second))
        for step in trial["steps"]:
            trace = step["interpretation"]
            self.assertEqual(trace["provider"], "scripted_proposals")
            self.assertEqual(trace["usage"]["calls"], [])
            self.assertEqual(trace["usage"]["external_cost"], 0)
            self.assertFalse(step["verification_required"])
        last = trial["steps"][-1]
        self.assertEqual((last["stage"], last["fields"]), ("review", APPAREL))

    def test_correction_is_marked_and_handoff_stops_the_script(self):
        trial = self.trial(["Размер L", "Вместо этого M", "Оператор", "Спасибо"], proposals=[
            answer(("size", "L", "L")), answer(("size", "M", "M")),
            answer(intent="handoff"), answer(intent="acknowledge")])
        self.assertEqual(trial["skipped"], 1)
        _, changed, stop = trial["steps"]
        self.assertTrue(changed["verification_required"])
        self.assertEqual(changed["fields"], {"size": "M"})
        self.assertEqual((stop["mode"], stop["reason"]), ("waiting", "model_handoff"))

    def test_florist_clarification_preserves_facts_then_opens_private_form(self):
        studio.change(self.org, self.actor, "florist", {"action": "create", "revision": 0, "template": "general"})
        studio.change(self.org, self.actor, "florist", {"action": "save", "revision": 1, "config": example("florist")})
        trial = self.trial(["Свадьба, Белая палитра, 2 букета", "Заберу 10 апреля", "2027, с открыткой"],
            url=BASE + "/profiles/florist", proposals=[
                answer(("occasion", "Свадьба", "Свадьба"), ("palette", "Белая", "Белая"), ("bouquets", 2, "2")),
                answer(intent="clarify", ask="pickup_date"),
                answer(("pickup_date", "2027-04-10", "2027"), ("add_card", "true", "с открыткой"))])
        first, clarified, last = trial["steps"]
        self.assertEqual(first["fields"], clarified["fields"])
        self.assertEqual(last["fields"]["pickup_date"], "2027-04-10")
        self.assertEqual(last["missing"], ["card_note"])
        self.assertIn("форме", last["reply"])

    @override_settings(AXON_SIMULATOR=False)
    def test_same_contract_for_sport(self):
        trial = self.trial(["yoga class slot-1, 2 участника"], url=BASE + "/profiles/sport",
            proposals=[answer(("service", "yoga", "yoga"), ("kind", "class", "class"),
                              ("session_id", "slot-1", "slot-1"), ("participants", 2, "2"))])
        step = trial["steps"][0]
        self.assertEqual(step["calculation"]["rate_id"], "yoga-class")
        self.assertTrue(step["calculation"]["simulation"])

    @override_settings(AXON_SIMULATOR=False)
    def test_price_only_from_fixture_without_redeemable_offer(self):
        trial = self.trial(["2026-12-31 — 2027-01-02, двое взрослых, 1 номер, дети none"], url=HOTEL,
            proposals=[answer(("check_in", "2026-12-31", "2026-12-31"),
                              ("check_out", "2027-01-02", "2027-01-02"),
                              ("adults", 2, "двое"), ("rooms", 1, "1 номер"),
                              ("children_ages", "none", "none"))])
        step = trial["steps"][0]
        self.assertTrue(step["verification_required"])
        self.assertEqual(step["calculation"], {"total": "20000.00", "currency": "KGS",
                                               "simulation": True, "rate_id": "ny-package"})
        self.assertNotIn("offer", step)

    def test_invalid_second_step_fails_closed_and_discards_first(self):
        first = answer(("item", "Худи", "Худи"))
        for bad in (answer(("size", "M", "missing")), answer(("shipping_address", "M", "M")),
                    answer(("price", 1, "M")), answer(intent="submit"),
                    answer(intent="clarify", ask="item"), answer(("size", "M", "M"), ask="size")):
            failure = self.trial(["Худи", "M"], proposals=[first, bad], status=400)
            self.assertEqual(failure["detail"], "proposals[1]")

    def test_rejects_malformed_or_unprivileged_scripts_and_live_injection(self):
        valid = answer(("item", "Худи", "Худи"))
        for bad in (None, [], True, [None], valid, [valid, valid], [dict(valid, context={})]):
            self.trial(["Худи"], proposals=bad, status=400)
        self.trial(["Худи"], proposals=[valid], revision=1, status=409)
        employee, _ = self.employee("designer")
        for client in (employee, self.guest):
            self.trial(["Худи"], proposals=[valid], client=client, status=403)
        self.send(command("message", text="Худи", proposals=[valid]), 400)
