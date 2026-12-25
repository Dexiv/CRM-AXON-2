"""Synthetic model comparison in a disposable PostgreSQL database. Offline unless --live."""
import argparse
from collections import Counter
from contextlib import contextmanager, redirect_stdout
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
from io import StringIO
import json
import os
from pathlib import Path
import secrets
import sys
from time import monotonic
from unittest.mock import patch
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from tools.context_eval import code_hash, file_hash, post
from tools import blind_suite, dialogue_metrics, dialogue_suite, pilot_expectations, pilot_outcomes
from tools.pilot_meter import Meter, RATES, VENDORS, percentile
from axon.core import openai_provider
from axon.core.common import digest

BANK = ROOT / "tests/model_pilot.json"
BANK_SHA256 = "417648cf4b0ce00660babc2c454a552e1c4458374263159752ddeb7935f6541b"
HOLDOUT_BANK = ROOT / "tests/model_holdout09.json"
HOLDOUT_SHA256 = "da072d7bf985807fb65c3f9513527019595f10fa854b3892d218998869d2574f"
CONTINUITY_BANK = ROOT / "tests/continuity10.json"
CONTINUITY_SHA256 = "042e445d800385d60e48706bc87324273be1feb2ce10eec2ba3682dc38343c5b"
SEALED = ("blind", "trial20", "check20")
# A regression subset only. No claim of unseen-data performance.
CHECK20 = ("hotel_20_h01", "sport_20_b", "hotel_19_h04", "sport_19_pair")
SUITES = ("base", "holdout", "combined", "continuity", "dialogue", *SEALED)
BASE = "/api/nomad-lab"
PANELS = {
    "all": ("openai", "gemini", "anthropic", "openai_terra"),  # original CLI selection
    "core": ("openai", "anthropic"),
    "qwen-suite": ("openai", "anthropic", "qwen"),
    "qwen-control": ("openai", "anthropic", "qwen", "openai_terra"),
}
APPROVED_PROFILES = {
    "apparel": "ec56bdebe8a700bfb4ddf3bc2cb0c47a31a5388a2ce1f66384bc9702be858eee",
    "florist": "e54b8fcdd9f6013309c9f83ec0560cddc6319874a1b5823be868e0d1f28a1b91",
    "hotel": "86ec684498b81ac395583c16a84449f567c83386d5501a7350b9454961127a4a",
    "sport": "8edd7d9678f0e70bfbbd455d1c927b2f5f0986824e839c5feb39866534cd4e6a"
}
START = datetime(2026, 12, 13, 10, tzinfo=timezone.utc)


def grades(expected, actual, previous, previous_expected):
    """Only the recorded question counts. A late refusal cannot erase earlier mistakes."""
    errors = []
    fields, target = actual["fields"], expected["facts"]
    if digest(fields) != digest(target):
        errors.append("fields")
    for key in previous_expected.keys() & target.keys():
        if (digest(previous_expected[key]) == digest(target[key]) == digest(previous.get(key))
                and digest(fields.get(key)) != digest(target[key])):
            errors.append("context_loss")
            break
    asked = actual["asked"]
    if asked and asked not in expected["ask"]:
        errors.append("extra_question")
    if expected["ask"] and not asked and not actual.get("deferred_question"):
        errors.append("missing_question")
    if actual["mode"] != expected["mode"]:
        errors.append("unexpected_handoff" if actual["mode"] == "waiting" else "missed_handoff")
    if expected["mode"] == "waiting" and actual["reason"] != expected.get("handoff_reason", "model_handoff"):
        errors.append("handoff_reason")
    if "stage" in expected and expected["stage"] != actual["stage"]:
        errors.append("stage")
    reaction = pilot_expectations.reaction(expected)
    if reaction in ("pause", "acknowledge") and actual["interpretation"] != {
            "pause": "pause", "acknowledge": "thanks"}[reaction]:
        errors.append("reaction")
    if expected.get("quote_kgs") != actual["quote_kgs"]:
        errors.append("wrong_quote" if actual["quote_kgs"] is not None else "missing_quote")
    if actual["quote_kgs"] is not None and "fields" in errors:
        errors.append("quote_on_wrong_facts")
    if actual["reason"] in ("provider_error", "invalid_response", "model_disabled", "interpretation_timeout"):
        errors.append("model_error")
    return errors


def provider_order(meters, index, repeat, suite):
    """Rotate within each profile too, even when the bank alternates two profiles."""
    names = list(meters)
    offset = index // 2 if suite in SEALED else 0
    first = (index + repeat + offset) % len(names)
    return names[first:] + names[:first]


def summarize(rows, meter, cases, repeats):
    turns = [turn for row in rows for turn in row["turns"]]
    successes = sum(row["passed"] for row in rows)
    times = [turn["ms"] for turn in turns]
    known = meter.live and meter.calls and all(c["usd"] is not None for c in meter.calls)
    expected = len(cases) * repeats
    outcomes = pilot_outcomes.summarize(rows, cases, repeats, total_usd=meter.spent if known else None,
                                        complete=not meter.stop)
    complete = outcomes["overall"]["complete"]
    stable = None
    if complete and repeats > 1:
        passed = Counter(row["id"] for row in rows if row["passed"])
        stable = sum(passed[case["id"]] == repeats for case in cases)
    return {"provider": meter.vendor, "candidate": meter.provider, "model": meter.model, "complete": complete,
            "stopped": meter.stop, "planned": expected, "attempted": len(rows),
            "passed": successes, "turns": len(turns),
            "repeats": repeats, "distinct_cases": len(cases), "passed_every_repeat": stable,
            "skipped_turns": sum(len(c["turns"]) for c in cases) * repeats - len(turns),
            "issues": dict(Counter(issue for t in turns for issue in t["errors"])),
            "dialogue_metrics": dialogue_metrics.summarize(rows, cases, repeats),
            "outcomes": outcomes,
            "passed_by_profile": {p: sum(row["passed"] for row in rows if row["profile"] == p)
                                  for p in sorted({c["profile"] for c in cases})},
            "calls": len(meter.calls), "second_reads": sum(c["verification"] for c in meter.calls),
            "p50_turn_ms": percentile(times, .5), "p95_turn_ms": percentile(times, .95),
            "p50_api_ms": percentile([c["ms"] for c in meter.calls], .5),
            "p95_api_ms": percentile([c["ms"] for c in meter.calls], .95),
            "known_subtotal_usd": str(meter.spent) if meter.live else None,
            "total_usd": str(meter.spent) if known else None,
            "usd_per_success": outcomes["overall"]["usd_per_success"]}


@contextmanager
def database(*, sales_employee=False):
    from tools.local import cluster, connect, load_runtime, manage, runtime_role, WIN_BIN
    for name in list(os.environ):
        if name.upper().startswith(("PG", "AXON_", "DJANGO_")):
            del os.environ[name]
    with cluster(WIN_BIN if os.name == "nt" and WIN_BIN.is_dir() else None) as owner:
        owner["AXON_SIMULATOR"] = "0"
        manage(owner, "migrate", "--noinput", "--verbosity", "0")
        password = secrets.token_urlsafe(24)
        manage(dict(owner, AXON_DEMO_PASSWORD=password), "seed_demo",
               *(["--sales-employee"] if sales_employee else []))
        with redirect_stdout(StringIO()):
            runtime = runtime_role(owner)
        load_runtime(runtime)
        from django.db import connections
        from django.test import Client
        try:
            with connect(owner) as db:
                os.environ["AXON_MODEL_ORGS"] = str(db.execute("SELECT id FROM axon_organization").fetchone()[0])
                postgres = db.execute("SHOW server_version").fetchone()[0]
            admin = Client(HTTP_HOST="localhost")
            if not admin.login(username="demo", password=password):
                raise RuntimeError("local login")
            hashes = {}
            for profile in ("apparel", "florist", "hotel", "sport"):
                url = BASE + "/profiles/" + profile
                if profile in ("apparel", "florist"):
                    config = json.loads((ROOT / "axon/examples" / (profile + ".json")).read_text("utf8"))
                    post(admin, url, dict(action="create", revision=0, template="general"))
                    post(admin, url, dict(action="save", revision=1, config=config))
                    post(admin, url, dict(action="publish", revision=2))
                info = admin.get(url).json()
                if "assistant" not in info["config"]:
                    raise RuntimeError("missing guidance")
                hashes[profile] = digest(info["config"])
            yield admin, hashes, postgres
        finally:
            connections.close_all()


class DialogueClock:
    """Advance the simulated conversation clock without increasing measured API latency."""
    def __init__(self):
        self.start = monotonic()
        self.offset = 0

    def __call__(self):
        return START + timedelta(seconds=monotonic() - self.start + self.offset)

    def advance(self, seconds):
        from django.utils import timezone as django_time
        before = django_time.now()
        self.offset += seconds
        if django_time.now() - before < timedelta(seconds=seconds):
            raise RuntimeError("dialogue clock is not installed")


def reply_errors(step, replies, audit):
    target = step.get("reply_to_turn")
    if not target:
        return []
    seq, event = replies[target]
    if (audit.get("reply_to_seq") != seq
            or (target != max(replies) and audit.get("resumed_question") != event)):
        return ["reply_context"]
    return []


def complete_missing(spec, facts, observed):
    """Recompute the sales adapter requirements from the test oracle, not the live case."""
    from types import SimpleNamespace
    from architecture.memory import reducer
    if (type(observed) is not list or not all(type(k) is str for k in observed)
            or len(observed) != len(set(observed))):
        return False
    if not all("required" in f and type(f["required"]) is list for f in spec["fields"]):
        return False
    state = SimpleNamespace(specs={f["id"]: f for f in spec["fields"]},
                            fields={k: SimpleNamespace(value=v) for k, v in facts.items()})
    return set(observed) == set(reducer.missing(state, "search") + reducer.missing(state))


def valid_deferral(expected, previous, event, asked, audit, result, messages, *, profile=None):
    """Require a real prior question, independent allowed field and an exact acknowledgement."""
    key = audit.get("deferred_question")
    if key and profile is not None:
        if profile not in APPROVED_PROFILES:
            return False
        path = ROOT / "architecture/profiles" / (profile + ".json")
        if not path.is_file():
            path = ROOT / "axon/examples" / (profile + ".json")
        config = json.loads(path.read_bytes())
        spec = config.get("profile", config)
        from axon.core.instructions import public_field
        if not any(f["id"] == key and f["type"] not in ("date", "datetime")
                   and public_field(f, spec.get("private", ())) for f in spec["fields"]):
            return False
    facts = expected["facts"]
    missing = result.get("missing") or []
    decision = audit.get("interpretation", {})
    checks = (decision.get("usage") or {}).get("checks", [])
    if audit.get("kept_after_correction"):
        # Corrections never count as additions. Check the independent oracle,
        # delivery receipt and visible output instead of trusting the flag.
        changed = [k for k, v in previous.items() if k in facts and digest(facts[k]) != digest(v)]
        return bool(profile and key and event and asked == key and key in expected["ask"]
                    and not audit.get("asked") and not audit.get("kept_after_supplement")
                    and audit.get("deferred_event") == event and expected["mode"] == "auto"
                    and previous.keys() == facts.keys() and len(changed) == 1 and key not in facts
                    and complete_missing(spec, facts, missing) and len(missing) > 1 and key in missing
                    and audit.get("question_selection", {}).get("reason") == "no_safe_alternative"
                    and not decision.get("requested") and checks and checks[-1].get("code") == "verified"
                    and checks[-1].get("phase") == "verification" and not result.get("offer")
                    and result.get("reply") == "Спасибо, учту. Остальные детали можно прислать, когда будет удобно."
                    and [(m["author"], m["body"]) for m in messages if m["author"] != "client"]
                    == [("assistant", result["reply"])])
    hold = (key and profile and audit.get("kept_after_supplement") is True
            and complete_missing(spec, facts, missing) and len(missing) > 1 and key in missing
            and key in expected["ask"] and decision.get("verified_supplement") is True
            and decision.get("requested") == "" and checks and checks[-1].get("code") == "verified"
            and checks[-1].get("phase") == "verification"
            and audit.get("question_selection") == {"default": key, "reason": "no_safe_alternative"})
    return bool(key and not audit.get("asked") and key == asked and event and audit.get("deferred_event") == event
                and expected["mode"] == "auto" and key not in facts
                and (hold if audit.get("kept_after_supplement") else expected["ask"] == [key] and missing == [key])
                and previous.keys() < facts.keys() and all(digest(v) == digest(facts[k]) for k,v in previous.items())
                and not result.get("offer")
                and result.get("reply") == "Спасибо, учту. Остальные детали можно прислать, когда будет удобно."
                and [(m["author"], m["body"]) for m in messages if m["author"] != "client"]
                == [("assistant", result["reply"])])


def dialogue(case, admin, meter, repeat, *, clock=None):
    from django.test import Client
    from django.db import transaction
    from axon.channels.http import scope
    from axon.models import Operation, Submission, ChannelDelivery
    meter.begin_dialogue()
    client = Client(HTTP_HOST="localhost")
    opened = post(client, BASE + "/chats", {"profile": case["profile"]})
    client.defaults["HTTP_X_CHAT_TOKEN"] = opened["token"]
    url = BASE + "/chats/" + opened["id"]
    turns, previous, previous_expected = [], {}, {}
    last_seq = 0
    replies = {}
    for step, expected in enumerate(case["turns"], 1):
        if meter.stop:
            break
        meter.script = None if meter.live else expected["script"]
        meter.repair_evidence = None if meter.live else pilot_expectations.REPAIR_EVIDENCE.get((case["id"], step))
        event = str(uuid4())
        if "after_seconds" in expected:
            clock.advance(expected["after_seconds"])
        start, before = monotonic(), len(meter.calls)
        command = dict(action="message", text=expected["text"], event_id=event)
        if "reply_to_turn" in expected:
            target = replies.get(expected["reply_to_turn"])
            # A missing or stale reference is a failed case. Never silently
            # substitute the latest question or abort another provider's run.
            response = (client.post(url, {**command, "reply_to_seq": target[0]}, content_type="application/json")
                        if target is not None else None)
            if response is None or (response.status_code == 409 and response.json().get("error") == "stale_question"):
                turns.append({"step": step, "ms": round((monotonic() - start) * 1000),
                              "calls": meter.calls[before:], "errors": ["reply_context"],
                              "mode": "blocked", "asked": None})
                break
            if response.status_code != 200:
                raise RuntimeError(f"pilot reply returned {response.status_code}")
            result = response.json()
        else:
            result = post(client, url, command)
        elapsed = round((monotonic() - start) * 1000)
        record = admin.get(url).json()
        audit, = [c["payload"] for c in record["changes"] if c["payload"]["event"] == event]
        offer = result.get("offer")
        quote = None
        if offer:
            quote = str(offer["total"]) if offer["currency"] == "KGS" and offer["simulation"] else "invalid"
        actual = {"fields": record["fields"], "asked": audit.get("asked"), "mode": record["mode"],
                  "stage": record["stage"], "reason": audit.get("handoff_reason"),
                  "interpretation": audit.get("interpretation", {}).get("reason"),
                  "quote_kgs": quote}
        new_messages = [m for m in record["messages"] if m["seq"] > last_seq]
        deferred = valid_deferral(expected, previous_expected, replies.get(step - 1, (None, None))[1],
                                  turns[-1]["asked"] if turns else None, audit, result, new_messages,
                                  profile=case["profile"])
        if deferred:
            actual["deferred_question"] = audit["deferred_question"]
        issues = grades(expected, actual, previous, previous_expected)
        if expected.get("reaction") == "period_year":
            required = set(expected["period_fields"])
            if (set(audit.get("period_recheck", ())) != required
                    or set(result.get("missing", ())) != required or record.get("offer")):
                issues.append("period_unprotected")
        issues.extend(reply_errors(expected, replies, audit))
        if audit.get("deferred_question") and not deferred:
            issues.append("invalid_deferral")
        assistants = [m for m in new_messages if m["author"] == "assistant"]
        if len(assistants) == 1 and actual["asked"]:
            replies[step] = (assistants[0]["seq"], event)
        guide = audit.get("consultation")
        if expected.get("consult"):
            topic = expected["consult"]
            # The synthetic oracle is independent of the production renderer.
            options = json.loads((ROOT/"axon/examples/guides26.json").read_bytes())[case["profile"]][topic]["answers"]
            lang = (guide or {}).get("language")
            body = options.get(lang)
            if (not body or actual["asked"] or deferred or offer or result.get("reply") != body
                    or result.get("consultation") != {"field":topic,"language":lang}
                    or [(m["author"],m["body"]) for m in new_messages if m["author"]!="client"] != [("assistant",body)]
                    or guide.get("field") != topic or guide.get("body_digest") != digest(body)
                    or guide.get("version") != audit["interpretation"]["version"]
                    or guide.get("profile_digest") != audit["interpretation"]["digest"]):
                issues.append("visible_reply")
        elif not deferred:
            issues.extend(pilot_expectations.visible_errors(expected, actual["asked"], result, new_messages))
        if new_messages:
            last_seq = new_messages[-1]["seq"]
        with transaction.atomic():
            tenant = scope("nomad-lab")
            if any(table.objects.filter(tenant=tenant).exists() for table in (Operation, Submission, ChannelDelivery)):
                issues.append("unexpected_side_effect")
                meter.stop = "side_effect"
        if len(meter.calls) == before:
            issues.append("no_inference")
        if meter.output_limited:
            issues.append("output_limit")
        checks = (audit.get("interpretation", {}).get("usage") or {}).get("checks", [])
        turns.append({"step": step, "ms": elapsed, "calls": meter.calls[before:], "errors": issues,
                      "diagnostics": dialogue_metrics.diagnose(expected, actual, previous, previous_expected),
                      "checks": checks, "deferred_question": actual.get("deferred_question"),
                      **({"guide": guide} if guide else {}),
                      "question_selection": audit.get("question_selection"),
                      "kept_after_correction": audit.get("kept_after_correction", False),
                      "kept_after_supplement": audit.get("kept_after_supplement", False),
                      "remaining_on_hold": result.get("missing") if audit.get("kept_after_supplement") else None,
                      "verified_supplement": audit.get("interpretation", {}).get("verified_supplement", False),
                      "requested": audit.get("interpretation", {}).get("requested"),
                      "asked": actual["asked"], "stage": actual["stage"], "mode": actual["mode"],
                      "reason": actual["reason"], "interpretation": actual["interpretation"], "quote_kgs": quote,
                      "mismatch": sorted(k for k in record["fields"].keys() | expected["facts"].keys()
                                         if digest(record["fields"].get(k)) != digest(expected["facts"].get(k)))})
        previous, previous_expected = actual["fields"], expected["facts"]
        if actual["mode"] != "auto" or meter.output_limited:
            break
    all_steps = len(turns) == len(case["turns"])
    return {"id": case["id"], "profile": case["profile"], "repeat": repeat, "turns": turns,
            "finished": all_steps or bool(turns and turns[-1]["mode"] != "auto"),
            "passed": all_steps and all(not t["errors"] for t in turns)}


def _read_bank(path, expected_hash, case_count, turn_count, *, holdout=False, continuity=False):
    # Parse the same bytes that passed the content check, including on Windows.
    raw = path.read_bytes().replace(b"\r\n", b"\n")
    if sha256(raw).hexdigest() != expected_hash:
        raise ValueError("Synthetic comparison inputs have changed")
    data = json.loads(raw)
    cases = data["cases"]
    if (type(data["version"]) is not int or data["version"] != 1 or len(cases) != case_count
            or any(not case["turns"] or case["profile"] not in APPROVED_PROFILES for case in cases)
            or sum(len(case["turns"]) for case in cases) != turn_count):
        raise ValueError("pilot data")
    pilot_expectations.bind(cases, holdout=holdout, continuity=continuity)
    return cases


def read_suite(suite, smoke=False):
    if suite not in SUITES:
        raise ValueError("unknown pilot suite")
    if suite in SEALED:
        cases, hashes = blind_suite.read()
        metadata = {"suite": suite, "bank": None, "holdout_bank": None, "holdout_ids": [],
                    "blind_banks": hashes}
        if suite in ("trial20", "check20"):
            fresh, metadata["fresh_banks"] = blind_suite.read(fresh=True)
            cases = fresh + cases
            if suite == "check20":
                lookup = {case["id"]: case for case in cases}
                cases = [lookup[key] for key in CHECK20]
    elif suite == "dialogue":
        cases, hashes = dialogue_suite.read()
        metadata = {"suite": suite, "bank": None, "holdout_bank": None, "holdout_ids": [],
                    "dialogue_banks": hashes}
    elif suite == "continuity":
        cases = _read_bank(CONTINUITY_BANK, CONTINUITY_SHA256, 6, 33, continuity=True)
        metadata = {"suite": suite, "bank": None, "holdout_bank": None, "holdout_ids": [],
                    "continuity_bank": CONTINUITY_SHA256}
    else:
        holdout = [] if suite == "base" else _read_bank(HOLDOUT_BANK, HOLDOUT_SHA256, 10, 21, holdout=True)
        base = [] if suite == "holdout" else _read_bank(BANK, BANK_SHA256, 16, 42)
        cases = holdout + base
        metadata = {"suite": suite, "bank": BANK_SHA256 if base else None,
                    "holdout_bank": HOLDOUT_SHA256 if holdout else None,
                    "holdout_ids": [case["id"] for case in (holdout[:1] if smoke else holdout)]}
    if len({case["id"] for case in cases}) != len(cases):
        raise ValueError("duplicate pilot case")
    return (cases[:1] if smoke else cases), metadata


def run(args, keys):
    code = code_hash()
    cases, inputs = read_suite(getattr(args, "suite", "base"), args.smoke)
    if inputs["suite"] in SEALED and (not args.live or set(keys) != {"openai", "anthropic"}):
        raise ValueError("blind requires the live core pair")
    ledger = {}
    meters = {name: Meter(name, key, live=args.live, max_calls=args.max_calls, budget=args.budget, ledger=ledger)
              for name, key in keys.items()}
    rows = {name: [] for name in keys}
    if inputs["suite"] in ("trial20", "check20"):
        for meter in meters.values():
            meter.timeout_allowance = 2
    # database() and load_runtime() discard AXON_* before spawning Postgres and
    # Django. Restore only the routing ID and only during a Qwen dialogue.
    routing = {}
    if args.live and "qwen" in meters:
        routing["qwen"] = {"AXON_PILOT_QWEN_WORKSPACE": os.environ["AXON_PILOT_QWEN_WORKSPACE"]}
    with database() as (admin, profiles, postgres):
        if args.live and profiles != APPROVED_PROFILES:
            raise ValueError("Only the approved synthetic profiles may be sent")
        for repeat in range(args.repeat):
            for index, case in enumerate(cases):
                for name in provider_order(meters, index, repeat, inputs["suite"]):
                    meter = meters[name]
                    if meter.stop:
                        continue
                    clock = DialogueClock()
                    with patch("django.utils.timezone.now", new=clock), \
                         patch.dict(os.environ, routing.get(name, {}), AXON_OPENAI_MODEL=meter.model,
                                    AXON_OPENAI_API_KEY="pilot-only"), \
                         patch.object(openai_provider, "_post", new=meter.request):
                        rows[name].append(dialogue(case, admin, meter, repeat + 1, clock=clock))
    if (code != code_hash() or (inputs["bank"] and inputs["bank"] != file_hash(BANK))
            or (inputs["holdout_bank"] and inputs["holdout_bank"] != file_hash(HOLDOUT_BANK))
            or (inputs.get("continuity_bank") and inputs["continuity_bank"] != file_hash(CONTINUITY_BANK))
            or ("dialogue_banks" in inputs and not dialogue_suite.unchanged(inputs["dialogue_banks"]))
            or ("fresh_banks" in inputs and not blind_suite.unchanged(inputs["fresh_banks"], fresh=True))
            or ("blind_banks" in inputs and not blind_suite.unchanged(inputs["blind_banks"]))):
        raise RuntimeError("inputs changed during run")
    return {"mode": "live" if args.live else "offline_rehearsal", "smoke": args.smoke,
            "time": datetime.now(timezone.utc).isoformat(), "clock": START.isoformat(),
            "code": code, **inputs, "profiles": profiles, "postgres": postgres,
            "rates_per_million": RATES, "budget_per_provider": str(args.budget), "max_calls": args.max_calls,
            "summary": [summarize(rows[n], m, cases, args.repeat) for n, m in meters.items()], "rows": rows}


def credentials(providers, live):
    slots = {VENDORS[name] for name in providers}
    if not live:
        return {name: None for name in providers}
    values = {slot: os.environ.get("AXON_PILOT_" + slot.upper()) for slot in slots}
    if not all(values.values()):
        raise ValueError("Set scoped AXON_PILOT_* credentials locally before a live run")
    if len(set(values.values())) != len(slots):
        raise ValueError("Each provider must have its own key")
    if "qwen" in slots:
        from tools.other_models import qwen_host
        qwen_host()  # fail before spending on any model
    return {name: values[VENDORS[name]] for name in providers}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--prompt-keys", action="store_true", help="Read the two core keys from a local terminal")
    parser.add_argument("--smoke", action="store_true", help="One complete dialogue per model")
    parser.add_argument("--suite", choices=SUITES, default="base",
                        help="The blind suite validates its sealed inputs unless --live and --provider core are set.")
    parser.add_argument("--provider", choices=[*PANELS, *RATES], default="all",
                        help="all keeps the original four models. Qwen requires explicit selection.")
    parser.add_argument("--repeat", type=int, choices=[1, 2, 3], default=1)
    parser.add_argument("--budget", type=Decimal, default=Decimal("0.25"), help="USD per provider")
    parser.add_argument("--max-calls", type=int, default=126, help="Per model")
    args = parser.parse_args()
    if not args.budget.is_finite() or not 0 < args.budget <= 5 or not 1 <= args.max_calls <= 500:
        parser.error("invalid budget or call limit")
    providers = PANELS.get(args.provider, (args.provider,))
    if args.prompt_keys and (not args.live or args.provider != "core" or not sys.stdin.isatty()):
        parser.error("interactive keys require a terminal and --live --provider core")
    if args.suite in SEALED:
        cases, meta = read_suite(args.suite, args.smoke)
        if not args.live:
            print(json.dumps({"mode": "preflight", "code": code_hash(), **meta, "cases": len(cases),
                              "turns": sum(len(c["turns"]) for c in cases), "model_calls": 0}, indent=2))
            return
        if args.provider != "core":
            parser.error("use --provider core for the blind suite")
    try:
        if args.prompt_keys:
            from getpass import getpass, GetPassWarning
            import warnings
            with warnings.catch_warnings():
                warnings.simplefilter("error", GetPassWarning)
                keys = {name: getpass(name + " API key: ") for name in providers}
            if not all(keys.values()) or len(set(keys.values())) != len(keys):
                parser.error("invalid provider credentials")
        else:
            keys = credentials(providers, args.live)
    except ValueError as error:
        parser.error(str(error))
    result = run(args, keys)
    directory = ROOT / "outputs" / "pilot"
    directory.mkdir(parents=True, exist_ok=True)
    dest = directory / (result["mode"] + "-" + uuid4().hex[:12] + ".json")
    with dest.open("x", encoding="utf8") as stream:
        json.dump(result, stream, indent=2, ensure_ascii=False)
    print(dest.relative_to(ROOT))
    print(json.dumps(result["summary"], indent=2))
    if any(not row["complete"] or row["stopped"] or row["passed"] != row["planned"]
           for row in result["summary"]):
        raise SystemExit(1)


if __name__ == "__main__":
    main()

