"""Offline end-to-end accounting. Never read pilot credentials or live reports."""
from copy import deepcopy
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from report21 import continuation, matched_availability, pilot, probe21, report, variant21
from test_paired21 import Artifact, transcript, summary
from test_probe21 import sample


class ReportTests(TestCase):
    def test_unknown_charge_is_never_replaced_with_zero(self):
        ref = transcript()
        candidate = dict(deepcopy(ref), code=probe21.CODE, time="2026-12-16T11:00:00+00:00")
        rows = sample()
        extra = dict(rows=rows, script=pilot.file_hash(Path(probe21.__file__)), cases=pilot.digest(probe21.probes()),
                     time=candidate["time"], code=probe21.CODE, mode="live", profiles=pilot.APPROVED_PROFILES,
                     postgres=candidate["postgres"], budget_per_provider=probe21.LIMIT,
                     results=probe21.assess(rows), stopped={n: None for n in rows})
        with patch.object(probe21, "OUT", Artifact(extra)):
            result = report(Artifact(ref), Artifact(candidate))
            self.assertIsNotNone(result["billing"]["total_usd"])
            provider = "openai"
            group = candidate["rows"][provider]
            group[0].update(passed=False, finished=False)
            group[0]["turns"] = group[0]["turns"][:1]
            first = group[0]["turns"][0]
            first.update(errors=["model_error"], calls=[dict(status="transport_or_format_error",
                         verification=False, ms=5000, usd=None, resolved_model=None)])
            del group[1:]
            candidate["summary"][0] = summary(candidate, provider, stop="provider_error")
            result = report(Artifact(ref), Artifact(candidate))
            self.assertIsNone(result["billing"]["total_usd"])
            self.assertEqual(result["billing"]["unknown_calls"], 1)
            self.assertGreater(Decimal(result["billing"]["known_subtotal_usd"]), 0)
            self.assertEqual(result["results"][provider]["candidate"]["first_failure"], {"api": 1})
            self.assertEqual(result["results"][provider]["paired"]["without_api_incidents"]["n"], 0)

    def test_account_for_all_five_runs_and_reject_changed_variant(self):
        ref = transcript()
        candidate = dict(deepcopy(ref), code=probe21.CODE, time="2026-12-16T11:00:00+00:00")
        release = dict(deepcopy(ref), code=variant21.TARGET, time="2026-12-16T12:00:00+00:00",
                       budget_per_provider="0.085")
        rows = sample()
        extra = dict(rows=rows, script=pilot.file_hash(Path(probe21.__file__)), cases=pilot.digest(probe21.probes()),
                     time=candidate["time"], code=probe21.CODE, mode="live", profiles=pilot.APPROVED_PROFILES,
                     postgres=candidate["postgres"], budget_per_provider=probe21.LIMIT,
                     results=probe21.assess(rows), stopped={n: None for n in rows})
        expected = Path(probe21.__file__).read_text("utf8").replace(variant21.BASE, variant21.TARGET)
        expected = expected.replace("probe21.json", "probe21b.json")
        alt = dict(extra, code=variant21.TARGET, script=sha256(expected.encode()).hexdigest())
        with patch.object(probe21, "OUT", Artifact(extra)):
            result = report(Artifact(ref), Artifact(candidate), Artifact(alt), Artifact(release))
            self.assertEqual(len(result["sources"]), 5)
            for row in result["results"].values():
                self.assertEqual(row["billing"]["calls"], 3 * 68 + 2 * 12)
                self.assertEqual(row["release_vs_baseline"]["outcomes"]["both"], 20)
            alt["code"] = probe21.CODE
            with self.assertRaises(ValueError):
                report(Artifact(ref), Artifact(candidate), Artifact(alt), Artifact(release))

    def test_continuation_cannot_replace_an_attempted_case(self):
        initial = transcript()
        group = initial["rows"]["openai"]
        pending = group[15:]
        del group[15:]
        source = Artifact(initial)
        meter = pilot.Meter("openai", None, live=True, max_calls=54, budget=Decimal("0.020"))
        meter.calls = [c for r in pending for t in r["turns"] for c in t["calls"]]
        meter.spent = sum(Decimal(c["usd"]) for c in meter.calls)
        data = dict(source=pilot.file_hash(source), time=initial["time"], code=initial["code"],
                    script=pilot.file_hash(Path(__file__).with_name("supplement21.py")),
                    profiles=initial["profiles"], postgres=initial["postgres"], max_calls=54,
                    budget="0.020", rows=pending,
                    summary=pilot.summarize(pending, meter, pilot.read_suite("trial20")[0][15:], 1))
        parent = {"stopped": "provider_error"}
        info, rows = continuation(Artifact(data), initial, source, parent)
        self.assertEqual((info["attempted"], len(rows)), (5, 5))
        pending[0] = group[-1]
        with self.assertRaises(ValueError):
            continuation(Artifact(data), initial, source, parent)

    def test_skip_incomplete_pair_even_if_last_available_call_succeeded(self):
        a = transcript()["rows"]["anthropic"]
        b = deepcopy(a)
        b[1].update(passed=False, finished=False)
        b[2]["turns"][0]["calls"] = []
        self.assertEqual(matched_availability(a, b)["n"], 18)
