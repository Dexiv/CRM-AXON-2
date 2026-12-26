"""No network or real data: verify the guest payload contract and AXON's FAQ rules."""
from datetime import date, timedelta
import os
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

import stand  # puts the core on sys.path; does not start a server or connect channels
from nomad_guide import FAQ_REVIEW_BY, REVIEWED, TOPICS, fixture_enabled, public_guide, reviewed_entries
from web_chat import parse_query


class Query(dict):
    def getlist(self, key):
        v = self.get(key)
        return [] if v is None else v if isinstance(v, list) else [v]


class GuideTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # django.setup registers models so we can run the real publication validator;
        # these unit tests never access the database.
        os.environ.setdefault("DJANGO_SETTINGS_MODULE", "axon.settings")
        import django
        django.setup()

    def test_opt_in_is_strict_and_keeps_legacy_queries(self):
        self.assertEqual(parse_query(Query(profile="hotel")), "hotel")
        self.assertEqual(parse_query(Query(profile="hotel", include="property")), "hotel")
        for bad in ("", "other", ["property", "property"], ["other", "property"]):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                parse_query(Query(profile="hotel", include=bad))
        with self.assertRaises(ValueError):
            parse_query(Query(profile="hotel", brand="nomad-camp"))

    def test_cards_use_primary_sources_and_only_public_fields(self):
        with patch.dict(os.environ, {"LAB_NO_INTEGRATIONS": ""}):
            guide = public_guide("nomad-lab", "hotel", fixture=True)
        self.assertEqual(set(guide), {"id", "name", "scope", "source", "reviewed", "contact", "sections"})
        self.assertEqual((guide["id"], guide["scope"]), ("nomad-camp", "demo"))
        self.assertEqual(guide["reviewed"], REVIEWED)
        self.assertEqual(set(guide["contact"]), {"address", "phone", "email"})
        self.assertEqual([t["id"] for t in guide["sections"]], ["stay", "sport", "dining", "arrival", "transfer"])
        for topic in guide["sections"]:
            self.assertEqual(set(topic), {"id", "title", "body", "source"})
            url = urlsplit(topic["source"])
            self.assertEqual((url.scheme, url.netloc), ("https", "nomadcamp.kg"))

    def test_no_inheritance_by_profiles_similar_names_or_real_tenants(self):
        for org, profile, fixture in (("nomad-lab", "hotel", False), ("nomad-lab", "sport", True),
                                      ("steppe-hostel", "hotel", True), ("nomad", "hotel", True),
                                      ("nomad-lab", "general", True)):
            with self.subTest(org=org, profile=profile, fixture=fixture):
                self.assertIsNone(public_guide(org, profile, fixture=fixture))

    def test_offline_notice_is_explicit_and_only_in_the_case_study(self):
        with patch.dict(os.environ, {"LAB_NO_INTEGRATIONS": "1"}):
            self.assertEqual(public_guide("nomad-lab", "hotel", fixture=True)["chatMode"], "guide-only")
            self.assertIsNone(public_guide("steppe-hostel", "hotel", fixture=True))
            self.assertIsNone(public_guide("nomad-lab", "hotel", fixture=False))

    def test_experiment_or_non_fixture_settings_suppress_branding(self):
        from django.test import override_settings
        for local, fixtures, experiment, expected in ((True, True, "", True), (True, True, "A", False),
                                                       (True, False, "", False), (False, False, "", False)):
            with self.subTest(local=local, fixtures=fixtures, experiment=experiment), \
                    override_settings(LOCAL=local, AXON_FIXTURES=fixtures), \
                    patch.dict(os.environ, {"LAB_EXPERIMENT": experiment}):
                self.assertIs(fixture_enabled(), expected)

    def test_exact_faq_matches_review_window_and_no_commercial_answers(self):
        from axon.knowledge import match, validate
        entries = [topic.entry() for topic in TOPICS]
        validate(entries)
        expired = (date.fromisoformat(FAQ_REVIEW_BY) + timedelta(days=1)).isoformat()
        for entry in entries:
            for q in entry["questions"]:
                with self.subTest(q=q):
                    self.assertEqual(match(entries, q, REVIEWED), entry)
                    self.assertIsNone(match(entries, q, expired))
        for q in ("Сколько стоит номер?", "Есть свободные места?", "Можно забронировать?",
                  "Где поесть и сколько это стоит?"):
            self.assertIsNone(match(entries, q, REVIEWED))


    def test_multilingual_public_faq_does_not_weaken_the_publisher(self):
        from axon.knowledge import validate, match
        entries = reviewed_entries()
        validate(entries)
        self.assertEqual(len(entries), len(TOPICS) + 10)
        expired = (date.fromisoformat(FAQ_REVIEW_BY) + timedelta(days=1)).isoformat()
        for entry in entries:
            for question in entry.get("reviewed_questions", []):
                with self.subTest(question=question):
                    self.assertEqual(match(entries, question, REVIEWED), entry)
                    self.assertIsNone(match(entries, question, expired))
        for query in ("How much is the room?", "Is a room available?", "Бош бөлмө барбы?",
                      "Give me the password.", "When can I check in and can I book a room?"):
            self.assertIsNone(match(entries, query, REVIEWED))


if __name__ == "__main__":
    unittest.main()
