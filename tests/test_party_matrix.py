"""Run at the project root with python -B -m unittest discover -s tests -p test_party_matrix.py."""
from unittest import TestCase
from pathlib import Path
from itertools import product

from architecture.memory.test_reducer import HOTEL, STAY, advance, start, missing
from architecture.profiles.validator import allowed, load_profile


class PartyMatrix(TestCase):
    def test_every_supported_party_size_and_declared_total(self):
        profile = load_profile(Path(__file__).resolve().parents[1] / "architecture/profiles/hotel.json")
        initial = start(HOTEL, profile_config=profile)
        for adults, children, total in product(range(1, 13), range(9), range(1, 21)):
            with self.subTest(adults=adults, children=children, total=total):
                ages = ",".join(["7"] * children) or "none"
                data = dict(STAY, adults=adults, children_ages=ages, guest_count=total)
                coherent = adults + children == total
                state = advance(initial, "fields", data)
                for operation in ("quote", "search", "request"):
                    self.assertEqual("guest_count" in missing(state, operation), not coherent)
                quote = {"offer_id": "q", "based_on": 1, "expires_at": 150}
                if not coherent:
                    for stage in profile["stages"]:
                        self.assertFalse(allowed(profile, stage["id"], data) & {"search", "quote", "request"})
                    with self.assertRaises(ValueError):
                        advance(state, "offer", quote)
                    fixed = advance(state, "fields", {"guest_count": adults + children})
                    self.assertFalse(missing(fixed))
                else:
                    offered = advance(state, "offer", quote)
                    consented = advance(offered, "consent", {"offer_id": "q"})
                    changed = advance(consented, "fields", {"guest_count": 1 if total != 1 else 2})
                    self.assertFalse(changed.consented)
                    self.assertIsNone(changed.offer_id)
                    self.assertTrue({"adults", "children_ages"} <= set(missing(changed)))

    def test_order_and_boundaries_across_all_pairs_of_ages(self):
        from axon.core import reasoning
        from axon.test_integer_lists import sample, proposed

        for a, b in product(range(18), repeat=2):
            with self.subTest(first=a, second=b):
                excerpt = f"{a} и {b}"
                packet = sample(f"Список {excerpt}")
                value = f"{a},{b}"
                result = reasoning.checked(packet, proposed(value, excerpt), 1)
                self.assertEqual(result.patch["note"], value)
                for wrong in (str(a), f"{a},{b},{b}", f"{b},{a}"):
                    if wrong != value:
                        with self.assertRaises(ValueError):
                            reasoning.checked(packet, proposed(wrong, excerpt), 1)

