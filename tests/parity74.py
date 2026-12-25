r"""0.74 offline parity. Only the pinned 0.73 reasoning.py is loaded from the local archive.
Both runs use current imports and identical synthetic observations. No network, records, keys or ORM.
Run: .\.venv\Scripts\python.exe -B tests/parity74.py
"""
from collections import Counter
from copy import deepcopy
from dataclasses import asdict
from hashlib import sha256
from inspect import signature
import json
from pathlib import Path
import sys
from types import ModuleType
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT))


def offline(event, args):
    if event in ("socket.connect", "socket.getaddrinfo", "socket.sendto"):
        raise RuntimeError("Network disabled")


sys.addaudithook(offline)
from axon.core import reasoning, validation_trace
from axon.core.proposal import (CoverageGap, DisputedField, IncompleteRead, MisplacedGuide, Proposal,
                                UnquotedEvidence, VerifiedAdditions, VerifiedSupplement)
from axon.test_reasoning import change, request, update

ZIP = ROOT / "outputs/AXON-0.73-baa7a133c7f0.zip"
PIN = "23d1a8ba137a6d174ad5771e3dcad22f2f3245b62c39b4036e62858807682e51"
MODULE = "axon/core/reasoning.py"


def reference():
    import io
    raw = ZIP.read_bytes()
    if sha256(raw).hexdigest() != PIN:
        raise RuntimeError("Unrecognized baseline")
    with ZipFile(io.BytesIO(raw)) as z:
        src = z.read(MODULE)
        if sha256(src).hexdigest() != json.loads(z.read("manifest.json"))["files"][MODULE]:
            raise RuntimeError("Baseline module mismatch")
    m = ModuleType("axon.core._pinned073")
    m.__package__ = "axon.core"
    m.__file__ = "pinned073/" + MODULE
    exec(compile(src, m.__file__, "exec"), m.__dict__)
    return m, sha256(src).hexdigest()


def answer(intent, ask="", *items):
    return dict(intent=intent, ask=ask, changes=list(items))


def scenarios():
    # Structured model readings, never natural-language scoring.
    votes = [True, False, TimeoutError(), DisputedField("count"), CoverageGap(),
             VerifiedAdditions(frozenset({"count"})), Proposal("clarify", {}, "chat_privacy", 2, privacy_language="ru")]
    for text, value in (("2", "2"), ("Нас трое", "3"), ("Эки киши", "2"), ("Four", "4"),
                        ("Трое", "2"), ("8%", "8"), ("900", "900")):
        for state, facts, asked in (("new", {}, []), ("asked", {}, ["count"]), ("edit", {"count": 1}, [])):
            p = request(text, facts=facts, asked=asked)
            a = update(change("count", value, text))
            for priced in (True, False):
                for index, vote in enumerate(votes):
                    yield f"field/{text}/{state}/{priced}/{index}", p, dict(propose=[a], verify=[vote]), priced

    c = change("count","3","трое")
    good = update(c)
    q = request("Нас трое", asked=["count"])
    for name, primary in (("timeout", [TimeoutError()]), ("malformed", [None]), ("guide", [MisplacedGuide(), good]),
                          ("citation", [UnquotedEvidence([c]), good]),
                          ("conflicting", [UnquotedEvidence([c]), update(change("count","2","трое"))]),
                          ("retry", [answer("unknown"), good]), ("third", [None,None,good])):
        yield "retry/"+name, q, dict(propose=primary, verify=[True]), True
    for index, vote in enumerate([True, DisputedField("count"), False, TimeoutError()]):
        yield f"repair/{index}", q, dict(propose=[good], verify=[UnquotedEvidence([c]), vote]), True
        yield f"incomplete/{index}", q, dict(propose=[good], verify=[IncompleteRead([c]), vote]), True
    blue = change("color","Синий","Синий")
    yield "repair/empty", request("Синий"), dict(propose=[update(blue,change("note","test","")),update(blue)],verify=[True]), True
    yield "repair/withdrawal", request("Удалите цвет",facts={"color":"Синий"}), dict(
        propose=[update(change("color",None,"цвет")),update(change("color",None,"Удалите цвет"))],verify=[True]), True
    for vote in (True,False,TimeoutError()):
        yield "dismiss/"+repr(vote), request("Позже",asked=["count"],prior=dict(text="Сколько?",asked="count")), dict(
            propose=[answer("dismiss")], verify_dismissal=[vote]), True
    yield "supplement/color", request("Кстати, Синий",asked=["count"]), dict(
        propose=[answer("supplement","",blue)],verify_supplement=[VerifiedSupplement()]), True
    yield "withhold/topic", request("Я не хочу говорить",asked=["count"]), dict(
        propose=[answer("withhold","count")],topic_reader=[answer("withheld","count")]), True
    yield "omission/color", request("Синий"), dict(propose=[answer("clarify")],inspect=[update(blue)],confirm=[update(blue)]), True
    for intent in ("choose_displayed","greet_en","privacy_ru","price_discount_ru","price_submit_ru",
                   "consult","handoff","acknowledge","pause","scope_review","clarify"):
        for second in (intent,"handoff","privacy_en","clarify"):
            p = request("Выбираю этот") | dict(draft_quote=True,addressing="normal")
            if intent=="choose_displayed":
                p["single_option"]="color"
            yield f"route/{intent}/{second}", p, dict(propose=[answer(intent)],verify_consult=[answer(second)]), True

    base = request("А для четверых?") | dict(quote_intake=True,comparison=dict(fields=["count"],
        options={"original":{"count":3}},recent="original",order=["original"],price_preview=True))
    a = answer("compare_ru","original",change("count","4","четверых"))
    for index, other in enumerate((a,answer("handoff"),answer("privacy_en"),answer("other"),TimeoutError())):
        yield f"comparison/{index}",base,dict(propose=[a],verify_comparison=[other]),True
    for n in range(1, 9):
        excerpt=f"{n} people"
        message=f"And for {excerpt}?"
        a=answer("compare_en","original",change("count",str(n),excerpt))
        yield f"comparison/digit/{n}", dict(base,text=message), dict(propose=[a],verify_comparison=[a]),True
    yield "field/correction", request("Нас трое", asked=["color"],facts={"count":2}), dict(
        propose=[good],verify=[True]), True
    yield "input/readers", request("Нас трое",asked=["count"]),dict(
        propose=[good], pair_reader=[answer("uncertain")], attribute_reader=[answer("uncertain")],
        quantity_reader=[answer("uncertain")],verify=[True]),True
    p = request("Завтра на две ночи")
    p["fields"] = [dict(id=k, title=k, type="date") for k in ("check_in","check_out")]
    p["missing"] = ["check_in","check_out"]
    p["calendar"] = json.loads((ROOT/"axon/examples/calendar46.json").read_bytes())
    a = update(change("check_in","@D1","Завтра"),change("check_out","@N2","две ночи"))
    for index, v in enumerate(votes):
        yield f"calendar/{index}", p, dict(propose=[a],verify=[v]), True
    p = dict(p, text="Лучше с 10.03 по 13.03", draft_quote=True, missing=[],
             facts={"check_in":"2027-02-01","check_out":"2027-02-03"})
    yield "calendar/review",p,dict(propose=[answer("clarify")],period_reader=[answer("range")]),True


def run(module, packet, stream, priced):
    calls = []
    p = deepcopy(packet)
    def reader(role):
        values = iter(stream[role])
        last = stream[role][-1]
        def play(*args):
            value = next(values, last)
            calls.append((role,deepcopy(args)))
            if isinstance(value, UnquotedEvidence):
                raise UnquotedEvidence([change("count","3","трое")])
            if isinstance(value, Exception):
                raise type(value)()
            return deepcopy(value)
        return play
    opts = {k:reader(k) for k in stream if k not in ("inspect","confirm")}
    if "inspect" in stream:
        opts["omission_readers"] = (reader("inspect"), reader("confirm"))
    with validation_trace.capture(p) as events:
        result = module.interpret(p, priced=priced, **opts)
    assert isinstance(result,Proposal)
    return json.dumps([asdict(result),events,calls,p],ensure_ascii=False,sort_keys=True),result,calls


def main():
    old,old_hash=reference()
    assert signature(old.interpret)==signature(reasoning.interpret)
    differences=[]
    groups, reasons, reads, calls_by_run, flags = (Counter() for _ in range(5))
    digests = [sha256(),sha256()]
    for label,p,stream,priced in scenarios():
        left,proposal,calls=run(old,p,stream,priced)
        right,_,_=run(reasoning,p,stream,priced)
        if left!=right:
            differences.append(label)
        for d,row in zip(digests,(left,right)):
            d.update((label+"\t"+row+"\n").encode())
        groups[label.split("/")[0]]+=1
        reasons[proposal.reason]+=1
        reads.update(role for role,_ in calls)
        calls_by_run[len(calls)]+=1
        for name in ("verified_correction","verified_supplement","period","dismissed","comparison","review_period"):
            if getattr(proposal,name):
                flags[name]+=1
    core = sha256()
    for f in sorted((ROOT/"axon/core").rglob("*.py"),key=lambda p:p.as_posix()):
        core.update(f.relative_to(ROOT).as_posix().encode()+b"\0"+sha256(f.read_bytes()).digest())
    out=dict(scope="Only reasoning.py compared. Shared current dependencies. Synthetic reader outputs only. No network, DB, user conversations or LLM quality scoring.",
             current_core_files_sha256=core.hexdigest(),check_sha256=sha256(Path(__file__).read_bytes()).hexdigest(),
             archive_sha256=PIN,reference_sha256=old_hash,candidate_sha256=sha256((ROOT/MODULE).read_bytes()).hexdigest(),
             dimensions=["full proposal","validation trace","reader call order and arguments","packet after execution"],
             cases=groups.total(),different=differences,groups=groups,reasons=reasons,readers=reads,
             calls_per_case=calls_by_run,flags=flags,transcript_sha256=[d.hexdigest() for d in digests])
    (ROOT / "outputs/pilot/parity-074.json").write_text(json.dumps(out,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
    print(out)
    if differences:
        raise SystemExit(1)

if __name__=="__main__":
    main()
