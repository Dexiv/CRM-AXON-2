"""§§3.2.1, 3.2.3–4, 3.2.6. Published prompts and queued calendar replies."""
from datetime import timedelta

from django.test import SimpleTestCase, TestCase, override_settings

from . import studio
from .channels.worker import deliver_one
from .extensions.sales_flow import delivery_allowed
from .models import ChannelDelivery
from .test_api import HOTEL, Lab, NOW, post
from .test_channel_cases import ChannelCaseSetup
from .test_model_transport import answer, change
from .test_relative46 import POLICY


@override_settings(AXON_SIMULATOR=False)
class PublishedQuestions(SimpleTestCase):
    def test_same_publication_rule_for_initial_and_repeat_questions(self):
        cfg = studio.template("hotel", "hotel")
        studio.validate("hotel", cfg)
        cfg["assistant"]["followup_questions"] = {"children_ages": "Если едут дети, уточните их возраст?"}
        studio.validate("hotel", cfg)
        for group in ("questions", "followup_questions"):
            with self.subTest(group=group):
                original = cfg["assistant"][group]["children_ages"]
                cfg["assistant"][group]["children_ages"] = "Бронь подтверждена, скидка 20%. Дети будут?"
                with self.assertRaisesRegex(ValueError, "unsafe_question"):
                    studio.validate("hotel", cfg)
                cfg["assistant"][group]["children_ages"] = original


@override_settings(LOCAL=True, AXON_FIXTURES=True, AXON_SIMULATOR=False)
class CampaignDelivery(ChannelCaseSetup, Lab, TestCase):
    def setUp(self):
        super().setUp()
        cfg = self.admin.get(HOTEL).json()["config"]
        cfg["assistant"]["calendar"] = POLICY
        cfg["policy"]["campaigns"][0]["sales_until"] = "2026-12-14"
        self.configure(cfg)
        self.now.return_value = NOW.replace(hour=17, minute=59, second=50)

    def queue(self):
        text = "Новогодний пакет"
        self.receive("event", text, answer(changes=[change("check_in", "@event.new_year", text)]))
        row = ChannelDelivery.objects.get(state="queued")
        self.assertIn("31.12.2026", row.message.body)
        self.assertIn("1, 2 или 4", row.message.body)
        return row

    def cancelled(self, row):
        self.assertFalse(delivery_allowed(row.conversation, row.message, trace=None))
        self.assertTrue(deliver_one(self.org.slug, self.channel.pk))
        row.refresh_from_db()
        self.assertEqual(row.state, "cancelled")
        self.sender.assert_not_called()

    def test_current_campaign_is_delivered_once(self):
        row = self.queue()
        self.assertTrue(delivery_allowed(row.conversation, row.message))
        self.assertEqual(self.deliver("published").pk, row.pk)
        self.assertEqual(self.sender.call_args.kwargs["text"], row.message.body)
        self.assertFalse(deliver_one(self.org.slug, self.channel.pk))
        self.sender.assert_called_once()

    def test_sales_close_at_local_midnight_while_message_is_queued(self):
        row = self.queue()
        self.now.return_value += timedelta(seconds=7)
        self.cancelled(row)

    def test_publication_withdraws_queued_campaign(self):
        row = self.queue()
        cfg = self.admin.get(HOTEL).json()["config"]
        cfg["policy"]["campaigns"][0]["enabled"] = False
        saved = post(self.admin, HOTEL, dict(action="save", revision=4, config=cfg))
        self.assertEqual(saved.status_code, 200, saved.content)
        self.assertTrue(delivery_allowed(row.conversation, row.message))
        published = post(self.admin, HOTEL, dict(action="publish", revision=5))
        self.assertEqual(published.status_code, 200, published.content)
        self.cancelled(row)

    def test_non_campaign_window_survives_sales_closure(self):
        text = "На следующих выходных"
        self.receive("window", text, answer(changes=[change("check_in", "@weekend1", text)]))
        self.now.return_value += timedelta(seconds=7)
        self.deliver("ordinary")
