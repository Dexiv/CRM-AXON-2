"""§§3.2.1, 3.2.3–6. Resume the same case after weeks with no live quote."""
from datetime import timedelta
import json
from pathlib import Path
from unittest.mock import patch

from django.test import TestCase, override_settings

from . import test_alternatives53 as comparisons
from .core import openai_provider
from .models import Offer, Operation
from .test_alternatives53 import option
from .test_api import Lab, RETREAT, accept, command
from .test_changes34 import LESSON, STAY
from .test_guard35 import read


@override_settings(AXON_FIXTURES=True, AXON_SIMULATOR=False)
class LongPause(Lab, TestCase):
    before = comparisons.Comparisons.before
    ask = comparisons.Comparisons.ask
    republish = comparisons.Comparisons.republish
    prepare_action = comparisons.Comparisons.prepare_action

    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict("os.environ", AXON_MODEL_ORGS=str(self.org.pk),
                                     AXON_OPENAI_API_KEY="fake", AXON_OPENAI_MODEL="offline"))
        self.api = self.enterContext(patch.object(openai_provider, "_post"))
        fixture = Path(__file__).resolve().parents[1] / "outputs/pilot/profile51-family.json"
        self.configure(json.loads(fixture.read_bytes()))
        self.open()

    def pause(self):
        self.now.return_value += timedelta(weeks=4)
        self.admin.force_login(self.actor.user)
        self.assertIsNone(self.guest.get(self.path).json()["offer"])

    def test_changed_rate_needs_new_review_and_separate_acceptance(self):
        old = self.issue(STAY)
        self.pause()
        self.republish("hotel", "rate-a", nightly="5600.00")
        reply = self.ask("Я вернулся. Сколько сейчас?", option())
        self.assertIn("11 200 KGS", reply)
        self.assertNotIn("10 000", reply)
        self.assertNotIn("?", reply)
        self.send(accept(old), 409)
        stale = self.prepare_action()
        self.republish("hotel", "rate-a", nightly="5800.00")
        self.send(stale, 409)
        self.assertIn("11 600 KGS", self.ask("Проверьте ещё раз", option()))
        fresh = self.send(self.prepare_action())["offer"]
        self.assertEqual(fresh["total"], "11600.00")
        self.assertNotEqual(fresh["id"], old["id"])
        self.assertFalse(Operation.objects.exists())
        self.assertEqual(self.send(accept(fresh))["stage"], "requested")

    def test_explicit_rate_can_be_checked_but_not_renewed(self):
        old = self.send(command("quote", fields=STAY, rate_id="rate-a"))["offer"]
        self.pause()
        self.republish("hotel", "rate-a", nightly="5500.00")
        reply = self.ask("Проверьте ещё раз наш вариант", option())
        self.assertIn("11 000 KGS", reply)
        self.assertNotIn("?", reply)
        self.assertNotIn("choice_id", self.last_result)
        for call in self.api.call_args_list:
            packet = json.loads(json.loads(call.args[0])["input"])
            self.assertTrue(packet["comparison"]["recheck"])
            for value in (old["id"], old["total"], "rate-a", "5500.00", "5000.00"):
                self.assertNotIn(value, str(packet))
        self.ask("Мне нравится этот вариант", read("prefer_ru", "original"))
        self.assertNotIn("choice_id", self.last_result)
        self.send(accept(old), 409)
        self.assertEqual(self.send(command("quote"))["reason"], "no_match")
        self.assertFalse(Operation.objects.exists())

    def test_explicit_sport_option_stays_bound_to_capacity_and_current_price(self):
        self.open("sport")
        self.send(command("quote", fields=LESSON, rate_id="yoga-class"))
        self.pause()
        self.republish("sport", "yoga-class", stock=1, unit="625.00")

        def recall():
            return self.ask("Сейчас всё ещё есть места?", option(), position=read("unchanged"))

        self.assertNotIn("KGS", recall())
        self.assertNotIn("choice_id", self.last_result)
        self.republish("sport", "yoga-class", stock=2, unit="625.00")
        self.assertIn("1 250 KGS", recall())
        self.assertNotIn("choice_id", self.last_result)

    def test_pointer_issued_before_expiry_cannot_renew_explicit_quote(self):
        self.send(command("quote", fields=STAY, rate_id="rate-a"))
        self.now.return_value += timedelta(minutes=4)
        self.ask("Сколько за этот вариант?", option())
        old = self.prepare_action()
        self.assertEqual(self.guest.get(self.path).json()["choice_id"], old["choice_id"])
        self.now.return_value += timedelta(minutes=1)
        self.assertNotIn("choice_id", self.guest.get(self.path).json())
        self.send(old, 409)
        self.assertEqual(Offer.objects.count(), 1)

    def test_revoked_grant_never_falls_back_to_public_rate(self):
        grant = dict(entitlement="retreat-2027", reason="Список")
        self.send(command("grant", enabled=True, **grant), client=self.admin)
        self.send(command("quote", fields=RETREAT, rate_id="retreat-pass"))
        self.pause()
        self.send(command("grant", enabled=False, **grant), client=self.admin)
        reply = self.ask("А этот вариант доступен сейчас?", option())
        self.assertNotIn("KGS", reply)
        self.assertNotIn("choice_id", self.last_result)

    def test_past_arrival_asks_only_for_dates(self):
        self.issue(STAY)
        self.now.return_value += timedelta(days=84)
        reply = self.ask("Что сейчас по нашему варианту?", option())
        self.assertIn("дата заезда", reply)
        self.assertNotIn("KGS", reply)
        self.assertNotIn("choice_id", self.last_result)

    def test_source_outage_does_not_ask_to_repeat_the_known_option(self):
        self.issue(STAY)
        self.pause()
        with override_settings(AXON_FIXTURES=False):
            reply = self.ask("Проверите стоимость сейчас?", option())
        self.assertNotIn("?", reply)
        self.assertNotIn("KGS", reply)
        self.assertNotIn("choice_id", self.last_result)
        self.assertEqual(Offer.objects.count(), 1)
