"""3.2.1, 3.2.3. Check selection without using business vocabulary or an API."""
from itertools import permutations, product
from unittest import TestCase

from axon.core.questions import after_progress


class FieldIndependence(TestCase):
    def test_renaming_fields_and_reordering_schema_preserves_choice(self):
        # Three public fields compete. A fourth is private. Two are out of scope.
        kinds = ("number", "text", "date", "datetime", "choice", "boolean")
        families = ({0, 1}, {2, 3})  # single number/list, date/time
        variants = (("units", "members", "start", "end", "option", "enabled"),
                    ("z9", "x8", "p1", "t4", "n7", "c3"))

        def run(keys, active, hidden, earlier, reverse):
            fields = [dict(id=k, type=t) for k, t in zip(keys, kinds)]
            needs = [keys[i] for i in active]
            needs.insert(1, keys[hidden])
            key, reason = after_progress(
                needs[0], needs, [keys[i] for i in earlier],
                fields[::-1] if reverse else fields,
                {keys[hidden]}, {keys[1]: {}},
            )
            return keys.index(key), reason

        checked = 0
        for a, b, c, hidden in permutations(range(len(kinds)), 4):
            active = (a, b, c)
            for mask in product((False, True), repeat=3):
                earlier = [i for i, included in zip(active, mask) if included]
                blocked = set(earlier)
                for family in families:
                    if family.intersection(earlier):
                        blocked.update(family)
                safe = [i for i in active if i not in blocked]
                result = run(variants[0], active, hidden, earlier, False)
                self.assertEqual(result, run(variants[1], active, hidden, earlier, True))
                if safe:
                    self.assertEqual(result[0], safe[0])
                else:
                    self.assertIn(result[0], earlier)
                checked += 1
        self.assertEqual(checked, 2880)
