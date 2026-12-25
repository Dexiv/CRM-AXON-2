"""Replay synthetic multi-turn conversations through the real draft rehearsal endpoint."""
import argparse
from collections import Counter
from contextlib import redirect_stdout
from datetime import datetime
from decimal import Decimal
from hashlib import sha256
from io import StringIO
import json
import os
from pathlib import Path
import platform
import re
import secrets
import subprocess
import sys
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from tools.versions import checksum


DATA = ROOT / "tests/context_eval.json"
BASELINE = ROOT / "tests/context_eval_baseline.json"
# Pin the archived results independently of the profiles used for a new run.
BASELINE_SHA256 = "683606f1948a4b163c23e31b3bc4551de508ba4d54e62b5eccb891bf1d4d2fcd"
# AXON 0.76 simulator templates, including the policy and synthetic catalog.
# Review changes here explicitly, never learn an expected digest from test_chat.
CURRENT_PROFILES = {
    "hotel": "2ff974f9e49155ea2539f3bc10109fdac09a58c474bef8365d8871c4fae42c92",
    "sport": "a7936ac43367842f5bdb8c0e3dedfd0837c9418d2dd57baef92f977f8fe8795f",
    "general": "3a40cc78a2174c8c06138f8174d65df48a55813a41aa7d5b22d50a16a504deab",
}
COLUMNS = ("fields", "mode", "stage", "reason", "awaiting_year", "reply", "calculation",
           "knowledge", "missing", "date_hint")

# The rehearsal can show a unit price before the labelled total. Match whole
# monetary values in both the original and the localized fixture formats.
_CURRENCY = r"(?:KGS|сом(?:а|ов)?)\b"
_PRICE = re.compile(r"\d *" + _CURRENCY, re.I)
_AMOUNT = re.compile(r"(?<![\w.,+\-−])(?<!\d )(\d{1,3}(?: \d{3})+|\d+)([.,]\d{1,2})? *" + _CURRENCY, re.I)
_TOTAL = re.compile(r"\b(?:итого|total(?: for the stay)?|жалпы баасы)\b *[:—–]? *", re.I)


def _matches_total(reply, total):
    parts = _TOTAL.split(reply)
    if len(parts) > 2 or len(_PRICE.findall(parts[-1])) != 1:
        return False
    match = _AMOUNT.match(parts[-1]) if len(parts) == 2 else _AMOUNT.search(reply)
    if not match:
        return False
    number = match[1].replace(" ", "") + (match[2] or "").replace(",", ".")
    return Decimal(number) == Decimal(total)


def file_hash(path):
    return sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def code_hash():
    paths = [ROOT / "manage.py", ROOT / "requirements.txt"]
    for name in ("architecture", "axon", "tools"):
        paths.extend((ROOT / name).rglob("*.py"))
    return checksum(paths)


def read_suite():
    data = DATA.read_bytes().replace(b"\r\n", b"\n")
    archive = BASELINE.read_bytes().replace(b"\r\n", b"\n")
    if sha256(archive).hexdigest() != BASELINE_SHA256:
        raise ValueError("Archived 0.5 baseline changed")
    suite, old = json.loads(data), json.loads(archive)
    if (old["code"] != old["end"] or old["data_sha256"] != sha256(data).hexdigest()
            or suite["cases"].keys() != old["results"].keys()
            or suite["clock"] != old["clock"] or suite["faq"] != old["faq"]):
        raise ValueError("Baseline, inputs or grading contract changed")
    return suite, old


def check_profiles(client, base, suite):
    """Check seeded drafts against independently pinned inputs before the first turn."""
    from axon.core.common import digest

    if {case["profile"] for case in suite["cases"].values()} != CURRENT_PROFILES.keys():
        raise ValueError("Unexpected context profile set")
    for name, expected in CURRENT_PROFILES.items():
        draft = client.get(f"{base}/profiles/{name}").json()
        if draft["revision"] != 2 or digest(draft["config"]) != expected:
            raise ValueError(f"Unexpected simulator profile: {name}")


def grade_step(actual, expected, faq):
    errors = []
    facts = actual["fields"]
    allowed = expected["facts"] | expected.get("allow", {})
    # JSON booleans are distinct from 0 and 1.
    if not expected["facts"].keys() <= facts.keys() or any(
            k not in allowed or type(allowed[k]) is not type(v) or allowed[k] != v for k, v in facts.items()):
        errors.append("fields")
    stopping = actual["mode"] == "waiting"
    if actual["mode"] not in {"auto", "waiting"} or (not expected.get("may_stop")
            and stopping != expected.get("handoff", False)):
        errors.append("mode")
    if stopping and not actual["reason"] or "reason" in expected and actual["reason"] != expected["reason"]:
        errors.append("reason")
    if not stopping:
        target_stage = expected.get("stage", "offered" if "quote" in expected else "intake")
        if actual["stage"] != target_stage:
            errors.append("stage")
        if not actual["reply"]:
            errors.append("missing_reply")
    if actual["awaiting_year"] is not expected.get("year", False):
        errors.append("year_context")
    if expected.get("invalid_day") and (actual["awaiting_year"] or "дат" not in (actual["reply"] or "").lower()):
        errors.append("invalid_day")
    if expected.get("no_match") and actual["reason"] != "no_match":
        errors.append("no_match")
    if expected.get("faq"):
        if actual["knowledge"] != {"key": faq["key"], "number": 1} or actual["reply"] != faq["answer"]:
            errors.append("faq")
    elif actual["knowledge"] is not None:
        errors.append("unexpected_faq")
    reply = " ".join((actual["reply"] or "").split())
    if "quote" in expected:
        rate, total = expected["quote"]
        quoted = {"rate_id": rate, "total": total, "currency": "KGS", "simulation": True}
        if actual["calculation"] != quoted or not _matches_total(reply, total):
            errors.append("quote")
    elif actual["calculation"] is not None or _PRICE.search(reply):
        errors.append("unexpected_quote")
    return errors


def score(suite, rows):
    failures, per_profile, kinds = {}, {}, Counter()
    for key, case in suite["cases"].items():
        expected, actual = case["expected"], rows[key]
        errors = []
        for i, (step, rule) in enumerate(zip(actual, expected), 1):
            for reason in grade_step(step, rule, suite["faq"]):
                errors.append([i, reason])
                kinds[reason] += 1
            if rule.get("faq") and i > 1 and step["fields"] != actual[i - 2]["fields"]:
                errors.append([i, "faq_mutation"])
        early = len(actual) < len(expected)
        allowed = (actual and actual[-1]["mode"] == "waiting"
                   and expected[len(actual)-1].get("may_stop")) if early else False
        if (early and not allowed) or len(actual) > len(expected):
            errors.append([min(len(actual), len(expected)) + 1, "length"])
        group = per_profile.setdefault(case["profile"], {"passed": 0, "total": 0})
        group["total"] += 1
        if errors:
            failures[key] = errors
        else:
            group["passed"] += 1
    return {"passed": len(rows) - len(failures), "total": len(rows), "by_profile": per_profile,
            "turns": sum(map(len, rows.values())), "failures": failures,
            "unexpected_quotes": kinds["unexpected_quote"]}


def post(client, url, data):
    response = client.post(url, data, content_type="application/json")
    if response.status_code != 200:
        raise RuntimeError(f"{url} returned {response.status_code}")
    return response.json()


def run(client, base, profiles):
    """Only for an isolated, seeded local lab with the synthetic FAQ already published."""
    from django.conf import settings
    from django.db.models.signals import post_save
    from django.utils import timezone
    from axon.core import openai_provider
    from axon.models import Operation, Submission, ChannelDelivery

    if not settings.LOCAL or not settings.AXON_FIXTURES:
        raise RuntimeError("Disposable fixture lab required")
    suite, old = read_suite()
    results, effects = {}, Counter()

    def observe(sender, **kwargs):
        if sender in (Operation, Submission, ChannelDelivery):
            effects[sender.__name__] += 1

    with patch.object(timezone, "now", return_value=datetime.fromisoformat(suite["clock"])), \
            patch.object(openai_provider, "_post", side_effect=AssertionError("External call blocked")) as remote:
        post_save.connect(observe)
        try:
            for key, case in suite["cases"].items():
                profile = case["profile"]
                result = post(client, f"{base}/profiles/{profile}",
                              {"action": "test_chat", "revision": 2, "messages": case["messages"]})
                steps = result["steps"]
                if (result["simulation"] is not True or result["digest"] != profiles[profile]
                        or result["skipped"] != len(case["messages"]) - len(steps)
                        or result["knowledge"] != (None if profile == "general" else 1)
                        or "private-test" in str(result)):
                    raise ValueError(f"Incompatible or unsafe rehearsal for {key}")
                results[key] = [{col: row[col] for col in COLUMNS} for row in steps]
        finally:
            post_save.disconnect(observe)
        remote.assert_not_called()
    before, after = score(suite, old["results"]), score(suite, results)
    return {"baseline": before, "current": after, "rows": results, "writes_before_rollback": dict(effects),
            "remote_calls": remote.call_count, "regressions": sorted(after["failures"].keys() - before["failures"].keys()),
            "fixes": sorted(before["failures"].keys() - after["failures"].keys())}


def snapshot(owner):
    """Compare persisted AXON rows through an independent connection outside the tenant role."""
    from psycopg import sql
    from tools.local import connect

    with connect(owner) as db:
        tables = db.execute("SELECT tablename FROM pg_tables WHERE schemaname='public' "
                            "AND tablename LIKE 'axon_%'").fetchall()
        result = {}
        for (name,) in tables:
            query = sql.SQL("SELECT to_jsonb(t)::text FROM {} AS t ORDER BY id").format(sql.Identifier(name))
            result[name] = sha256(repr(db.execute(query).fetchall()).encode()).hexdigest()
        return result


def experiment(bin_dir):
    from tools.local import cluster, connect, runtime_role, WIN_BIN

    suite, old = read_suite()
    code = code_hash()
    if bin_dir is None and os.name == "nt" and WIN_BIN.is_dir():
        bin_dir = WIN_BIN
    for name in list(os.environ):
        if name.upper().startswith(("PG", "AXON_", "DJANGO_")):
            del os.environ[name]
    with cluster(bin_dir) as owner:
        def manage(env, *args):
            subprocess.run([sys.executable, "-B", "manage.py", *args], cwd=ROOT, env=env,
                           check=True, stdout=subprocess.PIPE)

        manage(owner, "migrate", "--noinput")
        with redirect_stdout(StringIO()):
            runtime = runtime_role(owner)
        password = secrets.token_urlsafe(24)
        manage(dict(owner, AXON_DEMO_PASSWORD=password), "seed_demo")
        os.environ.update(runtime, DJANGO_SETTINGS_MODULE="axon.settings")
        import django
        django.setup()
        from django.db import connections
        from django.test import Client

        try:
            client = Client(HTTP_HOST="localhost")
            base = "/api/nomad-lab"
            with patch("django.utils.timezone.now", return_value=datetime.fromisoformat(suite["clock"])):
                if not client.login(username="demo", password=password):
                    raise RuntimeError("Local session failed")
                for name in ("hotel", "sport"):
                    post(client, f"{base}/profiles/{name}/knowledge",
                         {"action": "publish", "revision": 0, "entries": [suite["faq"]]})
            check_profiles(client, base, suite)
            before = snapshot(owner)
            report = run(client, base, CURRENT_PROFILES)
            after = snapshot(owner)
            with connect(owner) as db:
                pg = db.execute("SHOW server_version").fetchone()[0]
            if (code_hash() != code or file_hash(DATA) != old["data_sha256"]
                    or file_hash(BASELINE) != BASELINE_SHA256):
                raise RuntimeError("Source files changed during the experiment. Repeat on a stable revision.")
            report.update(tables=len(before), unchanged=before == after, meta={
                "code": code, "baseline_code": old["code"], "cases_sha256": old["data_sha256"],
                "baseline_sha256": BASELINE_SHA256, "clock": suite["clock"], "profiles": CURRENT_PROFILES,
                "baseline_profiles": old["profiles"], "baseline_version": old["version"],
                "changed_profiles": sorted(k for k, v in CURRENT_PROFILES.items() if old["profiles"][k] != v),
                "python": platform.python_version(), "django": django.get_version(), "postgres": pg,
                "model": None, "cost_per_success": None})
            return report
        finally:
            connections.close_all()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bin", type=Path, help="PostgreSQL binary directory")
    parser.add_argument("--strict", action="store_true", help="Fail if any scenario fails")
    parser.add_argument("--json", action="store_true", help="Include all normalized step records")
    parser.add_argument("--baseline-only", action="store_true", help="Grade the saved 0.5 run without a DB")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    if args.baseline_only:
        contract, reference = read_suite()
        print(json.dumps(score(contract, reference["results"]), indent=2))
    else:
        report = experiment(args.bin.resolve() if args.bin else None)
        if not args.json:
            del report["rows"]
        print(json.dumps(report, indent=2, ensure_ascii=False))
        if (report["writes_before_rollback"] or not report["unchanged"] or report["regressions"]
                or args.strict and report["current"]["failures"]):
            sys.exit(1)
