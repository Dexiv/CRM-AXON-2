"""Paired 0.24 and 0.25 pilot. Synthetic only. Each arm is a separate process."""
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal
from getpass import getpass, GetPassWarning
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import warnings
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "outputs/pilot"
ARCHIVE = ROOT / "outputs/AXON-0.24-892bce4053e5.zip"
SHA = "5f8c92896a5554a6991e1bb96766bdf1a6ff93b07c34f444924a48e861e9e942"
VERSIONS = {"base":"892bce4053e59830eb34601e0ab3fa2df33c76223cac9c60df1a1d2374867b30",
            "candidate":"fb17c258bbf3735466c0a4375d102b3cabd146dc3c8a1a80a1f907e1031599db"}
BANK = "a672bab4304d89f189a9862f300a777c9fb92560dc8c7dc4d0cb8b82ad1d92d6"
PLANS = {False:"deaeb3ee7f4f6cb45bdf8410d1fe226de748b2314c27f803ea5bb77e38907f63",
         True:"a59c157fcecac0a3650da29325c8e12a97c600155a32942f2a1b63bd8a07f5da"}
BUDGET = {"openai":"0.040", "anthropic":"0.068"}
PANEL = ("openai","anthropic")


def require(ok, why):
    if not ok:
        raise ValueError(why)


@contextmanager
def sources(arm):
    if arm == "candidate":
        yield ROOT
        return
    require(arm == "base" and sha256(ARCHIVE.read_bytes()).hexdigest() == SHA, "unverified reference")
    with TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        with ZipFile(ARCHIVE) as archive:
            for name, checksum in json.loads(archive.read("manifest.json"))["files"].items():
                if name.startswith(("architecture/", "axon/", "tools/", "tests/")) or name in (
                        "manage.py", "requirements.txt"):
                    require((root/name).resolve().is_relative_to(root) and
                            sha256(archive.read(name)).hexdigest() == checksum, "reference changed")
                    archive.extract(name, root)
        yield root


def controls(offline):
    rows = []
    for suffix, profile, text in (
        ("a","hotel","Балдар болбойт десек, баа өзгөрөбү?"),
        ("b","sport","Could you compare yoga and swimming for me?"),
        ("c","hotel","Не Twin. Подскажите, какие ещё варианты есть"),
        ("d","sport","Я пока сравниваю разовый вход и абонемент, помогите выбрать"),
    ):
        ask = ["category","adults","children_ages","check_in","check_out","rooms"] if profile == "hotel" else [
            "kind","service","participants"]
        turn = dict(text=text, facts={}, ask=ask, stage="intake", mode="auto", reaction=None)
        if offline:
            turn["script"] = dict(intent="clarify", ask=dict(a="children_ages", b="service", c="check_in", d="kind")[suffix], changes=[])
        rows.append(dict(id=profile+"_25_guard_"+suffix, profile=profile, turns=[turn]))
    return rows


def plan(arm, offline=False):
    import bank25
    import pilot24
    pilot = pilot24.pilot
    cases = bank25.scripted() if offline else bank25.cases()
    require(pilot.digest(cases) == PLANS[offline] and pilot.file_hash(Path(bank25.__file__)) == BANK
            and pilot.PANELS["core"] == PANEL, "changed panel")
    known = pilot24.plan("repeat",offline)[0]
    cases = list(cases) + [c for c in known if c["id"] == "hotel_23_d"]
    if not offline:
        cases += [c for c in pilot24.plan("trial20")[0] if c["id"] in ("sport_19_pair","sport_19_revision")]
    cases += controls(offline)
    require(len(cases) == (13 if offline else 15) and len({c["id"] for c in cases}) == len(cases), "panel size")
    for c in cases:
        for t in c["turns"]:
            require(("script" in t) == offline, "mixed inputs")
            pilot.openai_provider._public_text(t["text"])
    return cases, dict(group=arm, mode="offline" if offline else "live", code=VERSIONS[arm],
        script=pilot.file_hash(Path(__file__)), runner=pilot.file_hash(Path(pilot24.__file__)),
        bank=BANK, cases=pilot.digest(cases), clock=pilot.START.isoformat(), budget=BUDGET,
        allowance=4, max_calls=3*sum(len(c["turns"]) for c in cases), models={n:pilot.RATES[n][0] for n in PANEL})


def run(root, arm, live):
    sys.path[:0] = [str(root), str(root/"tests")]
    from pilot24 import measure, pilot
    cases, meta = plan(arm, not live)
    require(pilot.ROOT == root and pilot.code_hash() == meta["code"], "wrong sources")
    target = OUT / ("trial25-" + arm + ".json")
    if live:
        require(not target.exists() and sys.stdin.isatty(), "new run and secure terminal required")
        with warnings.catch_warnings():
            warnings.simplefilter("error", GetPassWarning)
            keys = {n:getpass(n + " API key: ") for n in PANEL}
        require(all(keys.values()) and len(set(keys.values())) == 2, "bad keys")
    else:
        keys = dict.fromkeys(PANEL, "offline")
    meters = {n:pilot.Meter(n,k,live=live,max_calls=meta["max_calls"],budget=Decimal(meta["budget"][n]))
              for n,k in keys.items()}
    for m in meters.values():
        m.timeout_allowance = meta["allowance"]
    rows = {n:[] for n in PANEL}
    with pilot.database() as (admin,profiles,postgres):
        require(profiles == pilot.APPROVED_PROFILES, "changed profile")
        for i, case in enumerate(cases):
            for n in pilot.provider_order(meters,i,int(arm == "candidate"),"trial20"):
                if not meters[n].stop:
                    rows[n].append(measure(case,admin,meters[n]))
                    require(meters[n].stop != "side_effect", "unexpected side effect")
    require(pilot.code_hash() == meta["code"] and plan(arm,not live)[1] == meta, "changed run")
    if live:
        with target.open("x",encoding="utf8") as stream:
            json.dump(dict(meta, profiles=profiles, postgres=postgres, rows=rows,
                stopped={n:m.stop for n,m in meters.items()}, time=datetime.now(timezone.utc).isoformat()),
                stream,ensure_ascii=False,indent=2)
    for n,m in meters.items():
        failed = [r["id"] for r in rows[n] if not r["passed"]]
        print(n,len(rows[n]),len(m.calls),m.spent,m.stop,failed)
        if not live:
            require(len(rows[n]) == len(cases) and not failed, "rehearsal failed")


if __name__ == "__main__":
    require(len(sys.argv) in (2,3) and sys.argv[1] in VERSIONS and sys.argv[2:] in ([], ["--live"]),
            "usage: pilot25.py base|candidate [--live]")
    with sources(sys.argv[1]) as root:
        run(root,sys.argv[1],bool(sys.argv[2:]))
