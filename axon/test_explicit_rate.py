"""3.2.1, 3.2.3–6. Recalculate terms without silently changing a customer's explicit choice."""
from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase, override_settings

from .models import Case, Offer, Operation
from .test_api import Lab, NOW, RETREAT, HOTEL, command, accept
from .test_prompt_rehearsal import answer


@override_settings(AXON_FIXTURES=True, AXON_SIMULATOR=False)
class ExplicitRate(Lab, TestCase):
    def grant(self, enabled):
        self.send(command("grant", entitlement="retreat-2027", enabled=enabled, reason="Список"),
                  client=self.admin)

    def start(self, rate="rate-a"):
        self.grant(True)
        return self.send(command("quote", fields=RETREAT, rate_id=rate))["offer"]

    def test_explicit_rate_survives_date_correction_via_model_and_recalculation(self):
        old = self.start()
        with patch.dict("os.environ", {"AXON_MODEL_ORGS": str(self.org.pk)}), patch(
                "axon.core.model_transport._invoke",
                return_value=answer(("check_out", "2027-02-02", "2027-02-02"))) as model:
            result = self.send(command("message", text="Лучше выеду 2027-02-02"))
        self.assertEqual(model.call_count, 2)
        self.assertEqual(result["choices"], ["rate-a", "retreat-pass"])
        self.assertEqual((result["offer"]["rate_id"], result["offer"]["total"]), ("rate-a", "15000.00"))
        self.send(accept(old), 409)
        self.assertEqual(self.send(command("quote"))["offer"]["rate_id"], "rate-a")
        self.assertFalse(Operation.objects.exists())

    def test_ineligible_explicit_choice_blocks_fallback_until_reselected(self):
        old = self.start("retreat-pass")
        self.grant(False)
        self.assertEqual(self.send(command("quote", fields={"guest_count": 2}))["reason"], "no_match")
        self.assertEqual(self.send(command("quote"))["reason"], "no_match")
        self.send(accept(old), 409)
        fresh = self.send(command("quote", rate_id="rate-a"))["offer"]
        self.send(accept(fresh))
        self.assertNotIn("pending_rate", Case.objects.get().focus)

    def test_pending_selection_from_previous_version_keeps_its_deadline(self):
        self.grant(True)
        self.send(command("quote", fields={k: v for k, v in RETREAT.items() if k != "rooms"},
                          rate_id="rate-a"))
        case = Case.objects.get()
        case.focus["pending_rate"].pop("explicit")
        case.save(update_fields=["focus"])
        self.now.return_value += timedelta(minutes=10)
        self.assertEqual(self.issue({"rooms": 1})["rate_id"], "rate-a")
        self.assertEqual(self.issue({"guest_count": 2})["rate_id"], "rate-a")
        self.now.return_value += timedelta(minutes=5)
        self.assertEqual(self.send(command("quote"))["reason"], "no_match")

    def test_older_offer_with_unrecorded_origin_requires_reselection(self):
        create = Offer.objects.create

        def legacy(**kwargs):
            kwargs["evidence"].pop("selection")
            return create(**kwargs)

        with patch.object(Offer.objects, "create", side_effect=legacy):
            self.start()
        self.assertEqual(self.send(command("quote", fields={"guest_count": 2}))["reason"], "no_match")
        self.assertEqual(self.send(command("quote", rate_id="rate-a"))["offer"]["rate_id"], "rate-a")

    def test_repricing_does_not_extend_original_selection(self):
        self.start()
        self.now.return_value = NOW + timedelta(minutes=14)
        self.assertEqual(self.send(command("quote"))["offer"]["rate_id"], "rate-a")
        self.now.return_value += timedelta(minutes=1)
        self.assertEqual(self.send(command("quote"))["reason"], "no_match")
        self.assertIn("offer", self.send(command("quote", rate_id="rate-a")))

    def test_republication_requires_explicit_reselection_after_issue(self):
        old = self.start()
        config = self.admin.get(HOTEL).json()["config"]
        config["catalog"]["ny-package"]["packages"]["2"] = "22500.00"
        self.configure(config)
        self.assertEqual(self.send(command("quote"))["reason"], "no_match")
        self.send(accept(old), 409)

    def test_switching_product_after_explicit_sport_offer_needs_a_new_choice(self):
        self.open("sport")
        old = self.send(command("quote", fields={"service": "yoga", "kind": "membership",
                                                 "participants": 2}, rate_id="yoga-membership"))["offer"]
        changed = self.send(command("quote", fields={"kind": "class", "session_id": "slot-1"}))
        self.assertEqual(changed["reason"], "no_match")
        self.send(accept(old), 409)
        self.assertEqual(self.send(command("quote", rate_id="yoga-class"))["offer"]["total"], "1000.00")

