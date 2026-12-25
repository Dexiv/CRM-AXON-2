"""§3.2.1, §3.2.3 — a bounded weekday plus an explicit day and month."""
from functools import partial
from unittest import TestCase
from unittest.mock import patch

from .core import model_transport, reasoning
from .core.relative import parse
from .test_reasoning import change, request, update


class Upcoming(TestCase):
    def read(self, evidence, token, *, today="2026-12-20", facts=None, calendar=None):
        config = {"start": "begin", "end": "finish", **(calendar or {})}
        packet = dict(today=today, facts=facts or {}, calendar=config, text=evidence + " two nights")
        return parse(packet, {"begin": token, "finish": "@N2"},
                     {"begin": (0, len(evidence)), "finish": (len(evidence)+1, len(packet["text"]))})

    def test_cross_year_and_separate_duration(self):
        _, values = self.read("Friday, January 1st", "@M01.01.5", today="2026-12-30")
        self.assertEqual(values, {"begin": "2027-01-01", "finish": "2027-01-03"})

    def test_day_and_weekday_must_match_the_coming_week(self):
        fragment = "в субботу, 26-го декабря"
        self.assertEqual(self.read(fragment, "@M12.26.6")[1]["begin"], "2026-12-26")
        for token in ("@M12.25.5", "@M12.26.5", "@M11.26.6", "@M12.26.0"):
            with self.subTest(token=token), self.assertRaises(ValueError):
                self.read(fragment, token)
        for kwargs in ({"today": "2026-12-19"}, {"today": "2026-12-27"},
                       {"facts": {"begin": "2026-12-24"}}, {"calendar": {"window": []}}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                self.read(fragment, "@M12.26.6", **kwargs)

    def test_single_omitted_duration_requires_independent_confirmation(self):
        packet = dict(request("Tomorrow for a couple of nights, two people."), quote_intake=True,
                      calendar={"start": "first", "end": "last", "events": {}})
        shared = [change("first", "@D1", "Tomorrow"), change("count", "2", "two people")]
        full = update(*shared, change("last", "@N2", "a couple of nights"))
        conflict = update(*shared, change("last", "@N3", "a couple of nights"))
        shorter = update(*shared)
        for first, second, last, calls, ok in (
            (full, shorter, full, 2, True), (shorter, full, full, 2, True),
            (full, shorter, shorter, 2, False), (full, shorter, conflict, 2, False),
            (full, conflict, full, 1, False),
        ):
            with self.subTest(first=first, second=second, last=last):
                with patch.object(model_transport, "_invoke", side_effect=[second, last]) as invoke:
                    result = reasoning.interpret(packet, lambda _: first, priced=True, verify=partial(
                        model_transport.review, complete=True, check_coverage=True))
                self.assertEqual(invoke.call_count, calls)
                if calls == 2:
                    self.assertNotIn("@N", str(invoke.call_args.args[0]))
                self.assertEqual(result.patch, dict(first="2027-01-03", last="2027-01-05", count=2) if ok else {})

    def test_only_one_numeric_anchor_no_embedded_command(self):
        for evidence in ("26", "26-го декабря", "26 декабря 2026", "субботу 25 или 26 декабря",
                         "@M12.26.6", "Saturday, December #26"):
            with self.subTest(evidence=evidence), self.assertRaises(ValueError):
                self.read(evidence, "@M12.26.6")
