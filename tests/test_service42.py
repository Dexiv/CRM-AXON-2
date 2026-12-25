"""3.2.2–5. A service offer supplies no permission or transaction authority."""
from unittest import TestCase
from unittest.mock import patch

from axon.core import post_intent, reply_style


class Service42(TestCase):
    def test_offer_matches_full_reference_and_customer_language(self):
        for lang, offer, brief in (
            ("ru", "Если хотите, могу подключить коллегу в этом чате.", "Точно не знаю."),
            ("en", "I can bring a colleague into this chat if you’d like.", "I’m not sure."),
            ("ky", "Кааласаңыз, бул чатка кесиптешимди кошо алам.", "Так билбейм."),
        ):
            self.assertEqual(reply_style.unknown(lang + ":brief"), brief)
            self.assertFalse(reply_style.offers_help("missing:" + lang + ":brief"))
            answers = {"cancel_terms:" + lang: reply_style.cancellation(lang)}
            for suffix in ("", ":own", ":permission", ":concern"):
                answers["missing:" + lang + suffix] = reply_style.unknown(lang + suffix)
            for ref, answer in answers.items():
                with self.subTest(ref=ref):
                    self.assertTrue(reply_style.offers_help(ref))
                    self.assertTrue(answer.endswith(offer))
                    self.assertNotIn("?", answer)
                    self.assertLessEqual(len(answer), 155)

    def test_no_permission_fee_or_deadline_inferred(self):
        for lang, permission, cancellation in (
            ("ru", "Не могу подтвердить, разрешено ли это.",
             "У меня нет данных о сроке бесплатной отмены и возможном штрафе."),
            ("en", "I can’t confirm whether that’s allowed.",
             "I can't verify the cancellation deadline or whether a fee applies."),
            ("ky", "Буга уруксат бар-жогун так айта албайм.",
             "Акысыз жокко чыгаруу мөөнөтү жана мүмкүн болгон төлөм тууралуу так маалыматым жок."),
        ):
            self.assertTrue(reply_style.unknown(lang + ":permission").startswith(permission))
            self.assertTrue(reply_style.cancellation(lang).startswith(cancellation))

    def test_malformed_or_unrelated_references_never_offer_help(self):
        for ref in (None, "", "ru", "terms:1", "guide:staff:ru", "missing:xx", "missing:ky:",
                    "missing:ru:plain", "cancel_terms:en:brief", "missing:ru:permission:yes"):
            self.assertFalse(reply_style.offers_help(ref), ref)
        self.assertEqual(reply_style.unknown("ru:всё разрешено"), "Точно не подскажу.")

    def test_two_reads_can_only_select_a_consultation(self):
        packet = dict(text="May I bring a hair dryer?", previous=None, selected=None,
                      fields=[], cases=[dict(number=1, facts={})])
        first = dict(voice="en", intent="consult", ask="missing:en:permission", changes=[])
        for second, expected in ((first, first["ask"]), (dict(first, ask="missing:en:own"), "missing:en")):
            with patch.object(post_intent.model_transport, "_invoke", side_effect=[first, second]):
                decision = post_intent.interpret(packet)
            self.assertEqual((decision.intent, decision.reference), ("consult", expected))
            self.assertIsNone(decision.target)
            self.assertEqual(decision.patch, {})
