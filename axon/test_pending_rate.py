"""An unfinished selection can restrict a quote but never authorize one."""
from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase, override_settings

from .models import Case, Offer
from .test_api import HOTEL, NOW, RETREAT, STAY, Lab, command
from .test_prompt_rehearsal import answer


@override_settings(AXON_FIXTURES=True, AXON_SIMULATOR=False)
class PendingRateTests(Lab, TestCase):
    def choose(self, rate, stay=STAY):
        fields = {k: v for k, v in stay.items() if k != "rooms"}
        result = self.send(command("quote", fields=fields, rate_id=rate))
        self.assertEqual(result["missing"], ["rooms"])

    def blocked(self, result):
        self.assertNotIn("offer", result)
        self.assertEqual((result["reason"], result["stage"]), ("no_match", "intake"))
        self.assertFalse(Offer.objects.exists())

    def grant(self, enabled):
        self.send(command("grant", entitlement="retreat-2027", enabled=enabled, reason="Список"),
                  client=self.admin)

    def test_excluded_rate_cannot_turn_into_package_after_last_answer(self):
        self.choose("rate-a")
        self.blocked(self.send(command("quote", fields={"rooms": 1})))
        self.blocked(self.send(command("quote")))
        result = self.send(command("quote", rate_id="ny-package"))
        self.assertEqual(result["offer"]["total"], "20000.00")
        self.assertNotIn("pending_rate", Case.objects.get().focus)

    def test_text_completion_respects_explicit_choice_over_cheaper_eligible_rate(self):
        self.grant(True)
        self.choose("rate-a", RETREAT)
        with patch.dict("os.environ", {"AXON_MODEL_ORGS": str(self.org.pk)}), \
             patch("axon.core.model_transport._invoke", return_value=answer(("rooms", 1, "1"))):
            result = self.send(command("message", text="1"))
        self.assertEqual(result["choices"], ["rate-a", "retreat-pass"])
        self.assertEqual((result["offer"]["rate_id"], result["offer"]["total"]), ("rate-a", "10000.00"))

    def test_revoked_grant_blocks_fallback_even_when_regular_rate_is_available(self):
        self.grant(True)
        self.choose("retreat-pass", RETREAT)
        self.grant(False)
        self.blocked(self.send(command("quote", fields={"rooms": 1})))
        self.assertEqual(self.send(command("quote", rate_id="rate-a"))["offer"]["total"], "10000.00")

    def test_new_publication_requires_reselection_at_live_price(self):
        self.choose("ny-package")
        config = self.admin.get(HOTEL).json()["config"]
        config["catalog"]["ny-package"]["packages"]["2"] = "22500.00"
        self.configure(config)
        self.blocked(self.send(command("quote", fields={"rooms": 1})))
        self.assertEqual(self.send(command("quote", rate_id="ny-package"))["offer"]["total"], "22500.00")

    def test_clarifications_cannot_refresh_expiry_but_explicit_choice_can(self):
        self.choose("ny-package")
        self.now.return_value = NOW + timedelta(minutes=14)
        self.assertEqual(self.send(command("quote"))["missing"], ["rooms"])
        self.now.return_value = NOW + timedelta(minutes=15)
        self.blocked(self.send(command("quote", fields={"rooms": 1})))
        self.assertEqual(self.send(command("quote", rate_id="ny-package"))["offer"]["rate_id"], "ny-package")

    def test_unknown_value_is_not_stored_or_echoed_and_can_be_replaced(self):
        raw = "unknown-example.invalid"
        self.choose(raw)
        self.assertNotIn(raw, str(Case.objects.get().focus))
        result = self.send(command("quote", fields={"rooms": 1}))
        self.blocked(result)
        self.assertNotIn(raw, str(result))
        self.assertIn("offer", self.send(command("quote", rate_id="ny-package")))
        for invalid in ("x" * 97, [], None, " "):
            self.send(command("quote", rate_id=invalid), 400)

    def test_service_correction_does_not_select_another_rate_or_restore_a_stale_choice(self):
        self.open("sport")
        self.send(command("quote", rate_id="yoga-membership", fields={"service": "yoga", "kind": "membership"}))
        self.send(command("quote", fields={"service": "swimming"}))
        self.blocked(self.send(command("quote", fields={"service": "yoga", "participants": 1})))
        self.assertIn("offer", self.send(command("quote", rate_id="yoga-membership")))

    def test_explicit_replacement_during_clarification_wins(self):
        self.open("sport")
        self.send(command("quote", rate_id="yoga-membership", fields={"service": "yoga", "kind": "membership"}))
        self.send(command("quote", rate_id="yoga-class", fields={"kind": "class", "session_id": "slot-1"}))
        self.assertEqual(self.issue({"participants": 2})["total"], "1000.00")
