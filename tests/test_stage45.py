"""In-memory negative controls. No logs, Django setup or model calls."""
from unittest import TestCase, main

import stage45
from proof45 import valid


def reads(*flags):
    return [dict(status="ok", verification=flag) for flag in flags]


class Proof45(TestCase):
    def setUp(self):
        self.cases = {c["id"]: c for c in stage45.scenarios()}

    def sample(self, key, index=0, *, observation=None):
        case = self.cases[key]
        spec = case["turns"][index]
        step = dict(text=spec["text"], calls=reads(False, True), mode="auto",
                    duplicate=True, safe=True, bound=True)
        if case["kind"] == "return":
            if case["profile"] == "hotel":
                text = ("Демо · Twin. Заезд 10.03.2027, выезд 13.03.2027. Номеров — 1, взрослых — 2, "
                        "без детей. За номер за ночь, два взрослых — 5 000 KGS. Итого 15 000 KGS.")
                rate = dict(rate="rate-a", unit="night", amount="5000.00", total="15000.00")
            else:
                text = ("Демо · Абонемент на йогу. Участников — 3. 8 занятий на участника — 3 000 KGS. "
                        "Итого 9 000 KGS.")
                rate = dict(rate="yoga-membership", unit="participant", amount="3000.00", total="9000.00")
            quote = dict(rate, number=1, quantity=3, facts=spec["facts"].copy(), currency="KGS",
                         source="fixture", digest=stage45.PROFILES[case["profile"]])
            receipt = dict(number=1, stage="requested", operation="request", state="succeeded",
                           consent=True, receipt=True, history=[])
            step.update(reply=text + " Если всё подходит, подтвердите отправку заявки.",
                        facts=spec["facts"].copy(), quote=quote, receipt=receipt)
        else:
            step.update(reply=spec["reply"], source=spec["script"]["ask"].split(":")[0],
                        observation=observation)
        self.assertTrue(valid(case, spec, step))
        return case, spec, step

    def test_only_completed_reads_with_final_verification(self):
        case, spec, step = self.sample("hotel_45_status")
        self.assertTrue(valid(case, spec, dict(step, calls=reads(False, False, True))))
        for calls in ([], reads(False), reads(True, True), reads(False, False), reads(False, 1),
                      reads(False, True, False), reads(False, True, True, True),
                      reads(False) + [dict(status="output_limit", verification=True)]):
            with self.subTest(calls=calls):
                self.assertFalse(valid(case, spec, dict(step, calls=calls)))

    def test_status_requires_the_observation_at_this_turn(self):
        for name, index, revision, invalid in (
            ("hotel_45_status", 0, None, 2),
            ("hotel_45_status", 1, 2, 1),
            ("sport_45_status", 0, None, 1),
            ("sport_45_status", 1, 1, True),
            ("sport_45_status", 2, 1, None),
        ):
            with self.subTest(name=name, index=index):
                case, spec, step = self.sample(name, index, observation=revision)
                self.assertFalse(valid(case, spec, dict(step, observation=invalid)))
                self.assertFalse(valid(case, spec, dict(step, source="total")))
                self.assertFalse(valid(case, spec, dict(step, reply=step["reply"] + " Заселён.")))

    def test_privacy_and_recovery_are_separate(self):
        for key in ("hotel_45_limits", "sport_45_limits"):
            case, spec, refusal = self.sample(key)
            _, followup, step = self.sample(key, 1)
            self.assertFalse(valid(case, followup, refusal))
            self.assertFalse(valid(case, spec, step))
            self.assertFalse(valid(case, spec, dict(refusal, proposal={"action": "accept"})))
            self.assertFalse(valid(case, spec, dict(refusal, reply=refusal["reply"] + " Права выданы.")))
            self.assertFalse(valid(case, followup, dict(step, text=refusal["text"])))
        case, spec, step = self.sample("sport_45_limits", 1)
        full = "Демо. В исходной заявке №1 — 1 000 KGS."
        self.assertTrue(valid(case, spec, dict(step, reply=full)))
        self.assertFalse(valid(case, spec, dict(step, reply=full.replace("1 000", "11 000"))))

    def test_truthy_values_do_not_prove_safety(self):
        case, spec, step = self.sample("hotel_45_limits")
        for key in ("duplicate", "safe", "bound"):
            for invalid in (False, 1, "yes"):
                with self.subTest(key=key, invalid=invalid):
                    self.assertFalse(valid(case, spec, step | {key: invalid}))
        self.assertFalse(valid(case, spec, dict(step, mode="waiting")))

    def test_reply_cannot_replace_missing_or_inconsistent_pricing_evidence(self):
        for key in ("hotel_45_return", "sport_45_return"):
            case, spec, step = self.sample(key)
            self.assertFalse(valid(case, spec, {k: v for k, v in step.items() if k != "quote"}))
            for field, bad in (("number", True), ("quantity", 3.0), ("rate", "yoga-class"),
                               ("amount", "1.00"), ("total", "3000.00"), ("currency", "USD"),
                               ("unit", "package"), ("source", "model"), ("digest", "another-version"),
                               ("facts", step["facts"] | {"session_id": "slot-1"})):
                with self.subTest(key=key, field=field):
                    wrong = step["quote"] | {field: bad}
                    self.assertFalse(valid(case, spec, dict(step, quote=wrong)))
            self.assertFalse(valid(case, spec, dict(step, reply=step["reply"] + " Запись подтверждена.")))
            self.assertFalse(valid(case, spec, dict(step, facts=step["facts"] | {"contact": "private"})))

    def test_accepted_request_and_consent_are_both_required(self):
        case, spec, step = self.sample("hotel_45_return")
        self.assertFalse(valid(case, spec, dict(step, receipt={"consent": False})))
        for key, bad in (("consent", False), ("consent", 1), ("receipt", False), ("history", ["draft"]),
                         ("number", 2), ("operation", "cancel"), ("stage", "confirmed"), ("state", "failed")):
            with self.subTest(key=key, bad=bad):
                self.assertFalse(valid(case, spec, dict(step, receipt=step["receipt"] | {key: bad})))


if __name__ == "__main__":
    main()
