"""0.26. Show repeat opportunities on common successful dialogue prefixes."""
from collections import Counter


def compare_questions(first, last, cases):
    """For every position report the field only when both sides reached it cleanly."""
    original = {r["id"]:r for r in first}
    current = {r["id"]:r for r in last}
    rows = {}
    summary = Counter()
    for case in cases:
        key = case["id"]
        if key not in original or key not in current:
            summary["unpaired"] += 1
            continue
        seen = [set(),set()]
        for index,(x,y) in enumerate(zip(original[key]["turns"],current[key]["turns"])):
            if x["errors"] or y["errors"]:
                break
            target = case["turns"][index]
            summary["common_turns"] += 1
            event = {}
            for side,t,past in zip(("before","after"),(x,y),seen):
                requested = t["asked"]
                if requested:
                    repeated = requested in past
                    event[side] = dict(field=requested, repeated=repeated,
                        alternatives=sorted(set(target["ask"])-past-{requested}),
                        selection=t["question_selection"])
                    summary[side+"_repeats"] += int(repeated)
                    past.add(requested)
            if event:
                rows[key+"/"+str(index+1)] = event
    return dict(summary={k:summary[k] for k in ("common_turns","unpaired","before_repeats","after_repeats")},
                rows=rows)
