"""The additional evaluation bank is sealed separately from the 0.19 regression bank."""
from hashlib import sha256
import json
from unittest import TestCase
from unittest.mock import patch

from tools import blind_suite


class FreshInputs(TestCase):
    def test_independent_coverage_and_legacy_identity(self):
        original, old_hashes = blind_suite.read()
        cases, hashes = blind_suite.read(fresh=True)
        self.assertTrue(blind_suite.unchanged(old_hashes))
        self.assertTrue(blind_suite.unchanged(hashes, fresh=True))
        self.assertFalse(blind_suite.unchanged(hashes))
        self.assertFalse(blind_suite.unchanged(old_hashes, fresh=True))
        self.assertEqual([c["profile"] for c in cases], ["hotel", "sport"] * 4)
        self.assertEqual(len({c["id"] for c in cases + original}), 20)
        for profile, turns in (("hotel", 13), ("sport", 14)):
            group = [c for c in cases if c["profile"] == profile]
            self.assertEqual({c["language"] for c in group}, {"ky", "en", "mixed", "ru"})
            self.assertEqual(sum(len(c["turns"]) for c in group), turns)
            self.assertTrue(all(c["id"].startswith(profile + "_20_") for c in group))
            self.assertTrue(all("script" not in step for c in group for step in c["turns"]))

    def test_changed_bytes_rejected_even_when_given_matching_changed_hash(self):
        _, hashes = blind_suite.read(fresh=True)
        with patch.object(blind_suite, "path") as path:
            raw = b'{}'
            path.return_value.read_bytes.return_value = raw
            with self.assertRaisesRegex(ValueError, "bank changed"):
                blind_suite.read(fresh=True)
            hashes = dict.fromkeys(hashes, sha256(raw).hexdigest())
            self.assertFalse(blind_suite.unchanged(hashes, fresh=True))

    def test_script_rejected_independently_of_checksum(self):
        for profile in ("hotel", "sport"):
            raw = blind_suite.path(profile, fresh=True).read_bytes()
            case = json.loads(raw)["cases"][0]
            case["turns"][-1]["script"] = {"intent": "update", "changes": []}
            with self.subTest(profile=profile), self.assertRaisesRegex(ValueError, "unapproved"):
                blind_suite.check_case(case, profile, fresh=True)

    def test_legacy_case_cannot_be_relabelled_as_fresh(self):
        raw = blind_suite.path("hotel").read_bytes()
        with self.assertRaisesRegex(ValueError, "dialogue id"):
            blind_suite.check_case(json.loads(raw)["cases"][0], "hotel", fresh=True)
