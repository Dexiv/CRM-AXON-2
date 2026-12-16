"""Run from repository root: python -m unittest architecture.memory.test_reducer -v"""
import json
import unittest
from dataclasses import replace
from pathlib import Path

from architecture.memory.reducer import Event, Gap, Scope, Stale, apply, context, live_offer, missing, replay, start
from architecture.profiles.validator import load_profile


HOTEL = Scope("lab-a", "chat-1", "case-1", "hotel", 1)
SPORT = replace(HOTEL, profile="sport")
STAY = dict(check_in="2027-01-10", check_out="2027-01-12", adults=2,
            children_ages="none", rooms=1, category="Twin")
CLASS = dict(service="yoga", kind="class", participants=1, session_id="yoga-10-17")


def history(scope=HOTEL):
    return [
        (Event(scope, "m1", 1, "fields", STAY if scope.profile == "hotel" else CLASS), None),
        (Event(scope, "lookup-1", 2, "offer",
               {"offer_id": "Q1", "based_on": 1, "expires_at": 200}), 100),
        (Event(scope, "m2", 3, "consent", {"offer_id": "Q1"}), 101),
    ]


def advance(state, kind, data, now=110):
    return apply(state, Event(state.scope, "e" + str(state.seq + 1), state.seq + 1,
                              kind, data), now=now)


def sequential(scope, events):
    state = start(scope)
    for event, at in events:
        state = apply(state, event, now=at)
    return state


class MemoryTest(unittest.TestCase):
    def setUp(self):
        self.s = replay(HOTEL, history())

    def test_published_profile_controls_extra_fields_and_limits_after_restart(self):
        config = load_profile(Path(__file__).resolve().parents[1] / "profiles" / "hotel.json")
        config["id"] = "other_hotel"
        scope = replace(HOTEL, profile=config["id"], version=7)
        config["fields"].append({"id": "custom_code", "type": "text",
                                 "title": "Код", "required": ["quote"], "max_length": 6})
        next(f for f in config["fields"] if f["id"] == "adults")["max"] = 3
        event = Event(scope, "m0", 1, "fields", STAY)
        s = apply(start(scope, profile_config=config), event)
        self.assertEqual(missing(s), ("custom_code",))
        self.assertEqual(missing(s, "request"), ("contact",))
        self.assertTrue(context(s, now=99)["needs_private_input"])
        config["fields"][-1]["max_length"] = 8
        for patch in ({"adults": 4}, {"custom_code": "1234567"}):
            with self.assertRaises(ValueError):
                advance(s, "fields", patch)
        with self.assertRaises(ValueError):
            advance(s, "offer", {"offer_id": "Q2", "based_on": 1, "expires_at": 150})
        config["fields"][-1]["max_length"] = 6
        add = Event(scope, "m1", 2, "fields", {"custom_code": "XYZ"})
        s = apply(s, add)
        self.assertEqual(s, replay(scope, [(event, None), (add, None)], profile_config=config))
        self.assertEqual(missing(s), ())
        self.assertNotIn("XYZ", json.dumps(context(s, now=110)))
        with self.assertRaises(ValueError):
            start(HOTEL, profile_config=config)

    def test_partial_correction_preserves_provenance_and_withdraws_consent(self):
        self.assertTrue(self.s.consented)
        s = advance(self.s, "fields", {"check_out": "2027-01-11"})
        self.assertIsNone(s.offer_id)
        self.assertFalse(s.consented)
        self.assertEqual(s.fields["check_out"].event_id, "e4")
        self.assertEqual(s.fields["adults"].event_id, "m1")
        self.assertEqual(self.s.fields["check_out"].value, "2027-01-12")
        with self.assertRaises(Stale):
            advance(s, "consent", {"offer_id": "Q1"})

    def test_no_silent_repair_of_invalid_interval(self):
        s = advance(self.s, "fields", {"check_in": "2027-01-13"})
        self.assertEqual(missing(s), ("check_out",))
        with self.assertRaises(ValueError):
            advance(s, "offer", {"offer_id": "Q2", "based_on": 4, "expires_at": 150})
        with self.assertRaises(ValueError):
            advance(self.s, "fields", {"check_out": "2027-01-10"})

    def test_invalid_patch_is_atomic(self):
        for patch in ({"adults": True}, {"adults": 1.0}, {"rooms": 0},
                      {"children_ages": "2,18"}, {"children_ages": ""},
                      {"check_out": "2027-02-29"}, {"adults": 3, "discount": 20},
                      {"amount": "100.00"}, {"mode": "auto"}, {"status": "confirmed"},
                      {"category": "Suite"}, {"service": "yoga"}):
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                advance(self.s, "fields", patch)
        self.assertEqual(self.s.fields["adults"].value, 2)
        self.assertEqual(self.s.seq, 3)

    def test_age_and_room_changes(self):
        for patch in ({"children_ages": "0,17"}, {"children_ages": None},
                      {"rooms": 2}, {"adults": 3}, {"category": "Family"}):
            with self.subTest(patch=patch):
                self.assertFalse(advance(self.s, "fields", patch).consented)

    def test_declared_total_blocks_offer_through_replay_until_reconciled(self):
        events = [
            (Event(HOTEL, "m1", 1, "fields", {"guest_count": 4}), None),
            (Event(HOTEL, "m2", 2, "fields", STAY), None),
        ]
        state = replay(HOTEL, events)
        self.assertEqual(state, sequential(HOTEL, events))
        self.assertEqual(missing(state), ("guest_count",))
        self.assertIn("guest_count", missing(state, "request"))
        with self.assertRaisesRegex(ValueError, "incomplete request"):
            advance(state, "offer", {"offer_id": "q", "based_on": 2, "expires_at": 300})
        self.assertFalse(missing(advance(state, "fields", {"guest_count": 2})))
        self.assertFalse(missing(advance(state, "fields", {"children_ages": "6,6"})))

    def test_partial_party_conflict_only_when_no_completion_is_possible(self):
        config = load_profile(Path(__file__).resolve().parents[1] / "profiles" / "hotel.json")
        next(f for f in config["fields"] if f["id"] == "adults").update(min=2, max=4)
        initial = start(HOTEL, config)
        for partial, low, high in (
            ({}, 2, 12), ({"adults": 3}, 3, 11),
            ({"children_ages": "none"}, 2, 4), ({"children_ages": "0,0"}, 4, 6),
        ):
            for total in range(1, 21):
                facts = dict(partial, guest_count=total)
                with self.subTest(facts=facts):
                    state = advance(initial, "fields", facts)
                    self.assertEqual(set(state.fields), set(facts))
                    for op in ("search", "quote", "request"):
                        needs = missing(state, op)
                        self.assertEqual("guest_count" in needs, not low <= total <= high)
                        self.assertTrue({"adults", "children_ages"} - partial.keys() <= set(needs))

    def test_replay_retains_old_reset_semantics_for_partial_party_changes(self):
        events = [
            (Event(HOTEL, "a", 1, "fields", {"guest_count": 2, "adults": 3}), None),
            (Event(HOTEL, "b", 2, "fields", {"guest_count": 3}), None),
        ]
        self.assertEqual(set(replay(HOTEL, events).fields), {"guest_count"})
        named = replace(events[1][0], payload={"guest_count": 3, "adults": 3})
        state = replay(HOTEL, [events[0], (named, None)])
        self.assertEqual(state.fields["adults"].event_id, "a")
        self.assertIn("children_ages", missing(state))

    def test_replacing_party_expires_consent_and_only_keeps_restated_components(self):
        events = history()
        events[0] = (replace(events[0][0], payload=STAY | {"guest_count": 2}), None)
        state = replay(HOTEL, events)
        self.assertTrue(advance(state, "fields", {"guest_count": 2}).consented)
        changed = advance(state, "fields", {"guest_count": 3, "adults": 2})
        self.assertIsNone(changed.offer_id)
        self.assertFalse(changed.consented)
        self.assertEqual(missing(changed), ("children_ages",))
        self.assertEqual(changed.fields["check_in"], state.fields["check_in"])
        for total in (None, 4):
            self.assertEqual(missing(advance(state, "fields", {"guest_count": total})),
                             ("adults", "children_ages"))

    def test_contact_redaction_and_recipient_change(self):
        contact = "tester@example.invalid"
        s = advance(self.s, "fields", {"contact": contact})
        self.assertTrue(s.consented)
        self.assertNotIn(contact, json.dumps(context(s, now=112)))
        s = advance(s, "fields", {"contact": "test2@example.invalid"})
        self.assertFalse(s.consented)
        self.assertTrue(live_offer(s, 112))

    def test_each_scope_component_is_checked_before_duplicate(self):
        first, _ = history()[0]
        for attr, value in (("tenant_id", "lab-b"), ("case_id", "other"),
                            ("conversation_id", "other"), ("version", 2), ("profile", "sport")):
            foreign = replace(HOTEL, **{attr: value})
            with self.subTest(attr=attr), self.assertRaises(ValueError):
                apply(self.s, replace(first, scope=foreign))

    def test_duplicate_and_ordering(self):
        first, _ = history()[0]
        self.assertIs(apply(self.s, first), self.s)
        with self.assertRaises(ValueError):
            apply(self.s, replace(first, payload={"adults": 3}))
        with self.assertRaises(Gap):
            apply(self.s, replace(first, event_id="new", seq=5))
        with self.assertRaises(Stale):
            apply(self.s, replace(first, event_id="new"))

    def test_late_search_rejected_after_revision(self):
        s = advance(self.s, "fields", {"rooms": 2})
        with self.assertRaises(Stale):
            advance(s, "offer", {"based_on": 3, "offer_id": "Q2", "expires_at": 200})
        s = advance(s, "offer", {"based_on": 4, "offer_id": "Q2", "expires_at": 200})
        self.assertFalse(s.consented)
        with self.assertRaises(Stale):
            advance(s, "consent", {"offer_id": "Q1"})

    def test_replay_does_not_extend_validity(self):
        history_copy = replay(HOTEL, history() + history())
        self.assertEqual(history_copy, self.s)
        self.assertTrue(live_offer(history_copy, 199))
        self.assertFalse(live_offer(history_copy, 200))
        self.assertFalse(context(history_copy, now=200)["consented"])
        with self.assertRaises(Stale):
            advance(history_copy, "consent", {"offer_id": "Q1"}, now=200)
        expired = advance(history_copy, "invalidate", {"offer_id": "Q1"})
        self.assertIsNone(expired.offer_id)

    def test_replay_matches_apply_for_each_prefix_and_late_duplicates(self):
        for scope in (HOTEL, SPORT):
            events = history(scope)
            patch = {"adults": 3} if scope == HOTEL else {"participants": 2}
            events.extend([
                (Event(scope, "fix", 4, "fields", patch), 110),
                (events[1][0], 210),  # an expired duplicate must not restore the offer
                (Event(scope, "ask", 5, "handoff", {"reason": "guest"}), 220),
                (Event(scope, "take", 6, "take", {}), 230),
                events[0], events[2],  # already processed before human takeover
            ])
            for size in range(len(events) + 1):
                with self.subTest(profile=scope.profile, size=size):
                    self.assertEqual(replay(scope, iter(events[:size])), sequential(scope, events[:size]))

    def test_replay_matches_apply_errors(self):
        first = history()[0][0]
        for event in [replace(first, scope=SPORT),
                      replace(first, payload={"adults": 3}),
                      replace(first, event_id="out-of-order", seq=5),
                      replace(first, event_id="occupied"),
                      Event(HOTEL, "invalid", 4, "fields", {"adults": 0}),
                      Event(HOTEL, "stale", 4, "consent", {"offer_id": "Q1"})]:
            rows = history() + [(event, 200)]
            with self.subTest(event=event.event_id, scope=event.scope):
                with self.assertRaises(ValueError) as direct:
                    sequential(HOTEL, rows)
                with self.assertRaises(ValueError) as restored:
                    replay(HOTEL, iter(rows))
                self.assertIs(type(restored.exception), type(direct.exception))
                self.assertEqual(restored.exception.args, direct.exception.args)

    def test_replay_index_remains_read_only_and_isolated(self):
        with self.assertRaises(TypeError):
            self.s.seen["untrusted"] = "fake"
        changed = advance(self.s, "fields", {"adults": 3})
        self.assertNotIn("e4", self.s.seen)
        self.assertIn("e4", changed.seen)
        self.assertEqual(replay(HOTEL, []), start(HOTEL))
        self.assertIs(apply(changed, history()[0][0]), changed)

    def test_handoff_closes_automation_before_employee_accepts(self):
        waiting = advance(self.s, "handoff", {"reason": "exely_timeout"})
        human = advance(waiting, "take", {})
        self.assertEqual(human.reason, "exely_timeout")
        self.assertEqual(human.fields["adults"].value, 2)
        for s in (waiting, human, advance(self.s, "take", {})):
            self.assertIsNone(context(s, now=112))
            with self.assertRaises(Stale):
                advance(s, "fields", {"adults": 1})

    def test_sport_dependencies_and_membership(self):
        s = replay(SPORT, history(SPORT))
        s = advance(s, "fields", {"service": "swimming"})
        self.assertFalse(s.consented)
        self.assertEqual(missing(s), ("session_id",))
        s = advance(s, "fields", {"kind": "membership"})
        self.assertEqual(missing(s), ())
        with self.assertRaises(ValueError):
            advance(s, "fields", {"session_id": "yoga-10-17"})

    def test_repetition_does_not_grow_model_context(self):
        s = self.s
        initial = context(s, now=120)
        for _ in range(100):
            s = advance(s, "fields", {"adults": 2})
        self.assertEqual(context(s, now=120), initial)
        self.assertEqual(s.fields["adults"].seq, 1)


if __name__ == "__main__":
    unittest.main()
