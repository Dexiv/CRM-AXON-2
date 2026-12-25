"""AXON 0.28. Read-only micro-counts for one ordered, single-pass panel.

Visible reply checks are performed by model_pilot.dialogue against HTTP and CRM
while both are available. Only the guide body hash and verdicts survive export.
"""
from collections import Counter
from decimal import Decimal
import json
from pathlib import Path
import sys

if __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from pilot26 import PROFILES, GUIDES, GUIDE_HASH, pilot, require
from tools.pilot_meter import price, percentile, RATES


def billing(name, calls, complete, successes):
    known = held = Decimal(0)
    unknown = 0
    for c in calls:
        cost = price(name, c) if c.get("resolved_model") == RATES[name][0] else None
        if c.get("usd") is None:
            unknown += 1
        else:
            require(cost is not None and cost == Decimal(c["usd"]), "unverified charge")
            known += cost
        if "timeout_reserve_usd" in c:
            ceiling = max(c["bytes"], c["wire_bytes"]) + 8192
            reserve = price(name, dict(input_tokens=ceiling, output_tokens=1024,
                                       cache_read_tokens=0, cache_write_tokens=ceiling))
            require(c.get("usd") is None and c.get("failure_code") == "timeout"
                    and reserve is not None and Decimal(c["timeout_reserve_usd"]) == reserve,
                    "invalid timeout reserve")
            held += reserve
    metered = bool(calls) and not unknown
    return dict(calls=len(calls), unknown=unknown, known_usd=str(known), reserve_usd=str(held),
                total_usd=str(known) if metered else None,
                usd_per_success=str(round(known / successes, 8))
                if metered and complete and successes else None)


def verified_guide(case, target, turn, catalog):
    key, language = target["consult"], target["locale"]
    body = catalog[case["profile"]][key]["answers"][language]
    guide = turn.get("guide") or {}
    checks = [x for x in turn["checks"] if x["code"] == "guide_verified"]
    return bool(guide.get("field") == key and guide.get("language") == language
                and guide.get("body_digest") == pilot.digest(body)
                and guide.get("profile_digest") == PROFILES[case["profile"]] and guide.get("version")
                and turn.get("interpretation") == "consultation"
                and checks == [dict(phase="verification", code="guide_verified", fields=[key])]
                and [c["verification"] for c in turn["calls"]] == [False, True]
                and not turn["asked"] and not turn.get("deferred_question")
                and turn["quote_kgs"] is None)


def transitions(stats, prior, wrong, facts, mismatch):
    common = prior.keys() & facts.keys()
    changed = {key for key in common if pilot.digest(prior[key]) != pilot.digest(facts[key])}
    retained = common - changed - wrong
    for opportunities, failures, fields in (
        ("required_additions", "new_field_error", facts.keys() - prior.keys()),
        ("retainable_fields", "context_loss", retained),
        ("corrections", "correction_errors", changed),
        ("required_removals", "uncleared", prior.keys() - facts.keys()),
    ):
        stats[opportunities] += len(fields)
        stats[failures] += len(fields & mismatch)


def summarize(name, cases, rows):
    """A prefix is valid. A blocked reply is attempted but never diagnosed."""
    require(name in ("openai", "anthropic") and len(rows) <= len(cases)
            and len({c["id"] for c in cases}) == len(cases), "wrong panel")
    require(pilot.file_hash(GUIDES) == GUIDE_HASH, "changed guides")
    catalog = json.loads(GUIDES.read_bytes())
    keys = """passed strict_passed strict_auto strict_staff observed_turns diagnosed_turns blocked_turns
        retainable_fields context_loss required_additions new_field_error corrections correction_errors
        required_removals uncleared questions extra_question asked_known repeated_question
        repeat_with_unasked_alternative missing_question expected_question_turns deferred_question
        expected_auto_turns unexpected_handoff unexpected_handoff_with_api_error
        staff_planned staff_reached staff_confirmed missed_handoff wrong_handoff_reason
        guides_planned guides_reached guides_strict wrong_locale visible_reply_errors
        after_guide_planned after_guide_reached after_guide_strict""".split()
    stats = Counter(dict.fromkeys(keys, 0))
    reasons, unexpected, statuses = Counter(), Counter(), Counter()
    results, staff, guides, calls, times = {}, {}, {}, [], []
    planned = sum(len(c["turns"]) for c in cases)
    for index, case in enumerate(cases):
        key = case["id"]
        row = rows[index] if index < len(rows) else None
        turns = row["turns"] if row is not None else []
        plan = case["turns"]
        if row is not None:
            require((row["id"], row["profile"], row["repeat"]) == (key, case["profile"], 1)
                    and 0 < len(turns) <= len(plan), "invalid dialogue or order")
        stats["observed_turns"] += len(turns)
        prior, wrong, seen = {}, set(), set()
        strict = True
        for i, target in enumerate(plan):
            ref = f"{key}/{i+1}"
            consult = bool(target.get("consult"))
            request = target["mode"] == "waiting"
            resume = i > 0 and bool(plan[i-1].get("consult")) and not consult and not request
            stats["guides_planned"] += consult
            stats["staff_planned"] += request
            stats["after_guide_planned"] += resume
            if request:
                staff[ref] = "unreached"
            if consult:
                guides[ref] = "unreached"
            if i >= len(turns):
                strict = False
                continue
            t = turns[i]
            mode = t["mode"]
            require(t["step"] == i+1 and mode in ("auto", "waiting", "blocked")
                    and (mode == "auto" or i+1 == len(turns)), "invalid turn sequence")
            if mode == "blocked":
                require(not t["calls"] and t["errors"] == ["reply_context"], "bad block")
                stats["blocked_turns"] += 1
                strict = False
                continue
            stats["diagnosed_turns"] += 1
            times.append(t["ms"])
            calls.extend(t["calls"])
            statuses.update(c["status"] for c in t["calls"])
            api_error = any(c["status"] != "ok" for c in t["calls"])
            mismatch = set(t["mismatch"])
            facts = target["facts"]
            transitions(stats, prior, wrong, facts, mismatch)
            prior, wrong = facts, mismatch
            ask, deferred = t["asked"], t.get("deferred_question")
            allowed = target["ask"]
            stats["expected_question_turns"] += bool(allowed)
            stats["missing_question"] += bool(allowed and not ask and not deferred)
            stats["deferred_question"] += bool(deferred)
            if ask:
                stats["questions"] += 1
                stats["asked_known"] += ask in facts
                stats["extra_question"] += ask not in allowed
                if ask in seen:
                    stats["repeated_question"] += 1
                    stats["repeat_with_unasked_alternative"] += bool(set(allowed) - seen)
                seen.add(ask)
            stats["visible_reply_errors"] += "visible_reply" in t["errors"]
            ok = bool(not t["errors"] and not mismatch and t["calls"] and not api_error
                      and t["stage"] == target["stage"] and mode == target["mode"]
                      and t["quote_kgs"] == target.get("quote_kgs")
                      and not (ask and deferred) and (ask or deferred) in (allowed or [None])
                      and bool(t.get("guide")) == consult)
            if consult:
                stats["guides_reached"] += 1
                guide = t.get("guide")
                wrong_lang = bool(guide and guide.get("language") != target["locale"])
                stats["wrong_locale"] += wrong_lang
                ok = ok and verified_guide(case, target, t, catalog)
                guides[ref] = "passed" if ok else ("wrong_locale" if wrong_lang else "failed")
                stats["guides_strict"] += ok
            if mode == "waiting":
                reason = t.get("reason") or "unknown"
                reasons[reason] += 1
                if not request:
                    stats["unexpected_handoff"] += 1
                    stats["unexpected_handoff_with_api_error"] += api_error
                    unexpected[reason] += 1
            stats["expected_auto_turns"] += not request
            if request:
                stats["staff_reached"] += 1
                if mode != "waiting":
                    stats["missed_handoff"] += 1
                    staff[ref] = "missed"
                elif reason != target.get("handoff_reason", "model_handoff"):
                    stats["wrong_handoff_reason"] += 1
                    staff[ref] = "wrong_reason"
                    ok = False
                else:
                    stats["staff_confirmed"] += ok
                    staff[ref] = "confirmed" if ok else "failed_checks"
            strict = strict and ok
            if resume:
                stats["after_guide_reached"] += 1
                stats["after_guide_strict"] += strict
        if row is None:
            results[key] = None
            continue
        passed = len(turns) == len(plan) and all(not t["errors"] for t in turns)
        require(row["passed"] is passed, "inconsistent verdict")
        stats["passed"] += passed
        stats["strict_passed"] += strict
        stats["strict_staff" if plan[-1]["mode"] == "waiting" else "strict_auto"] += strict
        results[key] = strict
    complete = bool(planned and stats["diagnosed_turns"] == planned)
    result = dict(stats, planned=len(cases), attempted=len(rows), complete=complete,
                  planned_turns=planned, skipped_turns=planned-stats["observed_turns"],
                  strict_by_case=results, staff=staff, guides=guides,
                  handoff_reasons=dict(reasons), unexpected_reasons=dict(unexpected),
                  api_status=dict(statuses), timeouts=sum(c.get("failure_code") == "timeout" for c in calls),
                  billing=billing(name, calls, complete, stats["strict_passed"]))
    for unit, milliseconds in (("turn", times), ("api", [c["ms"] for c in calls])):
        for p in (50, 95):
            result[f"p{p}_{unit}_ms"] = percentile(milliseconds, p/100)
    return result
