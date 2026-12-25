"""Standalone integration regression: python -B -m tools.pilot_wire_test.

Run in a fresh process. The pilot initializes Django with a disposable PostgreSQL
cluster. Only the HTTPS boundary is replaced and all credentials are synthetic.
"""
from contextlib import nullcontext
from decimal import Decimal
import json
import os
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase, main
from unittest.mock import patch

from tools import model_pilot as pilot


class PilotSuiteTest(TestCase):
    """Suite selection, grading and report metadata without a database or network."""
    def test_suite_order_and_report(self):
        def stub(case, admin, meter, repeat, *, clock):
            self.assertIsInstance(clock, pilot.DialogueClock)
            return dict(id=case["id"], profile=case["profile"], turns=[], repeat=repeat,
                        passed=True, finished=True)

        def report(**options):
            args = SimpleNamespace(live=False, smoke=False, repeat=1, budget=Decimal("0.25"),
                                   max_calls=126, **options)
            with patch.object(pilot, "database", return_value=nullcontext((None, {}, "stub"))), \
                    patch.object(pilot, "dialogue", new=stub), patch.object(pilot, "code_hash", return_value="stub"):
                return pilot.run(args, {"openai": None})

        base = report()
        self.assertEqual((base["suite"], base["bank"]), ("base", pilot.BANK_SHA256))
        self.assertIsNone(base["holdout_bank"])
        self.assertEqual(base["holdout_ids"], [])
        holdout = report(suite="holdout")
        self.assertIsNone(holdout["bank"])
        self.assertEqual(holdout["holdout_bank"], pilot.HOLDOUT_SHA256)
        self.assertEqual(len(holdout["holdout_ids"]), 10)
        self.assertEqual(holdout["holdout_ids"], [r["id"] for r in holdout["rows"]["openai"]])
        combined = report(suite="combined")
        self.assertEqual(combined["suite"], "combined")
        self.assertEqual(combined["bank"], base["bank"])
        self.assertEqual(combined["holdout_bank"], holdout["holdout_bank"])
        self.assertEqual(combined["holdout_ids"], holdout["holdout_ids"])
        self.assertEqual(combined["rows"]["openai"], holdout["rows"]["openai"] + base["rows"]["openai"])
        self.assertEqual(combined["summary"][0]["planned"], 26)
        self.assertEqual(combined["summary"][0]["skipped_turns"], 63)
        cases, metadata = pilot.read_suite("combined", smoke=True)
        self.assertEqual([case["id"] for case in cases], holdout["holdout_ids"][:1])
        self.assertEqual(metadata["holdout_ids"], holdout["holdout_ids"][:1])
        continuity = report(suite="continuity")
        self.assertEqual(continuity["continuity_bank"], pilot.CONTINUITY_SHA256)
        self.assertIsNone(continuity["bank"])
        self.assertIsNone(continuity["holdout_bank"])
        self.assertEqual(continuity["holdout_ids"], [])
        self.assertEqual(continuity["summary"][0]["planned"], 6)
        self.assertEqual(continuity["summary"][0]["skipped_turns"], 33)
        self.assertNotIn("continuity_bank", combined)
        with patch.object(pilot, "file_hash", return_value="changed") as read, \
                self.assertRaisesRegex(RuntimeError, "inputs changed"):
            report(suite="continuity")
        read.assert_called_once_with(pilot.CONTINUITY_BANK)

    def test_hash_checked_before_parsing_and_even_for_smoke(self):
        original = Path.read_bytes
        for bank, suite in ((pilot.BANK, "combined"), (pilot.HOLDOUT_BANK, "combined"),
                            (pilot.CONTINUITY_BANK, "continuity")):
            def changed(path):
                return b"not json" if path == bank else original(path)

            with patch.object(Path, "read_bytes", new=changed), self.assertRaisesRegex(ValueError, "inputs"):
                pilot.read_suite(suite, smoke=True)
        for bank, suite, count in ((pilot.BANK, "base", 16), (pilot.CONTINUITY_BANK, "continuity", 6)):
            crlf = original(bank).replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
            with patch.object(Path, "read_bytes", return_value=crlf) as read:
                self.assertEqual(len(pilot.read_suite(suite)[0]), count)
                read.assert_called_once()

    def test_continuity_translations_share_states_and_offer_terms(self):
        def states(case):
            return [{k: v for k, v in t.items() if k not in ("text", "script")} for t in case["turns"]]

        cases, _ = pilot.read_suite("continuity")
        smoke, meta = pilot.read_suite("continuity", smoke=True)
        self.assertEqual(smoke, cases[:1])
        self.assertEqual(meta["continuity_bank"], pilot.CONTINUITY_SHA256)
        for profile, steps, rate, prices in (("hotel", 6, "rate-a", ["15000.00", "10000.00"]),
                                             ("sport", 5, "yoga-membership", ["6000.00"])):
            group = [case for case in cases if case["profile"] == profile]
            self.assertEqual([c["id"] for c in group], [f"{profile}_10_{lang}" for lang in ("ru", "en", "ky")])
            for case in group:
                turns = case["turns"]
                self.assertEqual(len(turns), steps)
                self.assertEqual(states(case), states(group[0]))
                for turn in turns:
                    for change in turn["script"]["changes"]:
                        self.assertEqual(turn["text"].count(change["evidence"]), 1)
                offers = [t for t in turns if t["stage"] == "offered"]
                self.assertEqual([t["quote_kgs"] for t in offers], prices)
                for offer in offers:
                    self.assertEqual(offer["offer_check"][0], rate)
                    reply = pilot.pilot_expectations.expected_reply(offer, None)
                    value = format(Decimal(offer["quote_kgs"]), ",.2f").removesuffix(".00")
                    self.assertIn("Итого " + value.replace(",", " ").replace(".", ",") + " KGS.", reply)
                    self.assertNotIn("slot-1", reply)
                if profile == "hotel":
                    self.assertEqual(turns[2]["ask"], ["adults"])
                    self.assertEqual(turns[3]["script"]["intent"], "pause")
                    self.assertEqual(turns[3]["facts"], turns[2]["facts"])
                    self.assertEqual(turns[4]["facts"], dict(turns[2]["facts"], adults=2))
                else:
                    self.assertEqual(turns[2]["facts"]["session_id"], "slot-1")
                    self.assertEqual(turns[3]["facts"], {"service": "yoga", "kind": "membership"})

    def test_continuity_requires_explicit_stages_and_price_only_for_offers(self):
        for step in ({"ask": ["adults"]}, {"ask": [], "stage": "offered"},
                     {"ask": ["adults"], "stage": "offered", "quote_kgs": "5000.00"},
                     {"ask": [], "stage": "intake", "quote_kgs": "5000.00"}):
            with self.assertRaises(ValueError):
                pilot.pilot_expectations.bind([{"profile": "hotel", "turns": [step]}], continuity=True)

    def test_holdout_needs_explicit_stages_and_known_questions_without_quotes(self):
        for step in ({"ask": ["adults"]}, {"ask": ["unknown"], "stage": "intake"},
                     {"ask": ["adults"], "stage": "intake", "quote_kgs": "1.00"}):
            with self.assertRaises(ValueError):
                pilot.pilot_expectations.bind([{"turns": [step]}], holdout=True)

    def test_independent_bank_retains_only_explicit_total(self):
        cases, _ = pilot.read_suite("holdout")
        totals = [(c["id"], step["facts"]["guest_count"]) for c in cases for step in c["turns"]
                  if "guest_count" in step["facts"]]
        self.assertEqual(totals, [("hotel_09_d", 5)] * 2)

    def test_group_total_required_through_handoff(self):
        cases, _ = pilot.read_suite("base")
        case = next(c for c in cases if c["id"] == "hotel_group_total")
        pilot.pilot_expectations.bind([case])
        turns = case["turns"]
        change = {"field": "guest_count", "value": "3", "evidence": "трое"}
        self.assertEqual(turns[0]["script"]["changes"].count(change), 1)
        for step in turns:
            self.assertEqual(step["facts"]["guest_count"], 3)
            actual = dict(fields=step["facts"].copy(), asked=next(iter(step["ask"]), None),
                          mode=step["mode"], reason="model_handoff", stage=step["stage"], quote_kgs=None)
            self.assertEqual(pilot.grades(step, actual, {}, {}), [])
            del actual["fields"]["guest_count"]
            self.assertIn("fields", pilot.grades(step, actual, {}, {}))


class PilotWireTest(TestCase):
    def test_qwen_wire_after_database_environment_reset(self):
        first = json.loads(pilot.BANK.read_text("utf-8"))["cases"][0]
        answers = {turn["text"]: turn["script"] for turn in first["turns"]}
        workspace = "ws-fake-123"
        key = "fake-qwen-token"
        args = SimpleNamespace(live=True, smoke=True, repeat=1, budget=Decimal("0.05"), max_calls=9)
        with patch.dict(os.environ, AXON_PILOT_QWEN=key, AXON_PILOT_QWEN_WORKSPACE=workspace), \
                patch("tools.other_models.HTTPSConnection") as connect, \
                patch("axon.core.openai_provider.HTTPSConnection") as native, \
                patch("socket.create_connection", side_effect=AssertionError("unexpected network")):
            http = connect.return_value
            response = http.getresponse.return_value
            response.status = 200

            def reply(_size):
                self.assertNotIn("AXON_PILOT_QWEN", os.environ)
                request = http.request.call_args
                self.assertEqual(request.args, ("POST", "/compatible-mode/v1/chat/completions"))
                self.assertEqual(request.kwargs["headers"]["Authorization"], "Bearer " + key)
                body = json.loads(request.kwargs["body"])
                packet = json.loads(body["messages"][1]["content"])
                answer = answers[packet["text"]]
                if "missing" not in packet:
                    answer = {**answer, "ask": ""}
                if "voice" in body["response_format"]["json_schema"]["schema"]["required"]:
                    answer = {**answer, "voice": "ru"}
                return json.dumps({"model": "qwen3.8-flash",
                                   "usage": {"prompt_tokens": 100, "completion_tokens": 20},
                                   "choices": [{"finish_reason": "stop", "message": {
                                       "role": "assistant", "content": json.dumps(answer)}}]}).encode()

            response.read.side_effect = reply
            keys = pilot.credentials(["qwen"], True)
            result = pilot.run(args, keys)
            native.assert_not_called()
            self.assertNotIn("AXON_PILOT_QWEN_WORKSPACE", os.environ)
            self.assertEqual(connect.call_count, 5)
            for call in connect.call_args_list:
                self.assertEqual(call.args, (workspace + ".ap-southeast-1.maas.aliyuncs.com",))
        report, = result["summary"]
        self.assertTrue(report["complete"])
        self.assertEqual((report["passed"], report["second_reads"]), (1, 2))
        self.assertEqual(Decimal(report["total_usd"]), Decimal("0.000122"))
        for value in (key, workspace):
            self.assertNotIn(value, json.dumps(result))


if __name__ == "__main__":
    main()
