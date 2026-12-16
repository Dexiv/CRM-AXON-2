"""Choose a question without changing which fields the process requires."""


def choose(needs, order, suggested="", *, required=()):
    """Only the current step may nominate candidates. Preserve its default order."""
    available = set(needs)
    for candidates in (required, order, (suggested,), needs):
        for key in candidates:
            if key in available:
                return key
    return ""


def after_progress(default, needs, history, fields, private, integer_lists):
    """Rank only the current public candidates. History grants no reply rights."""
    kinds = {f["id"]: f["type"] for f in fields if f["id"] not in private}
    if default not in kinds:
        return default, "protected"
    # A new question should not silently reinterpret a late short answer
    # (a quantity and a list of one integer can both accept a single digit).
    numeric = {key for key, kind in kinds.items() if kind == "number" or key in integer_lists}
    previous_numbers = numeric.intersection(history, needs)
    dates = {"date", "datetime"}
    previous_dates = {k for k in history if kinds.get(k) in dates and k in needs}
    for key in (default, *needs):
        if key in history or key not in kinds:
            continue
        if key in numeric and previous_numbers:
            continue
        # Do not switch endpoints of an incomplete period just to vary the wording.
        if kinds[key] in dates and previous_dates:
            continue
        return key, "fresh" if key == default else "alternative"
    if default not in history:
        # A suggestion can compete with the last numeric prompt just like
        # the default field order. Keep the earlier binding when possible.
        competing = previous_numbers if default in numeric else previous_dates
        for key in history:
            if key in competing:
                return key, "keep_binding"
    return default, "no_safe_alternative"


def review_fields(settings, facts, patch):
    """Only explicit replacements in one proposal can trigger a configured review."""
    flagged = []
    for key, rule in settings.get("review_changes", {}).items():
        if key not in facts or key not in patch or facts[key] == patch[key]:
            continue
        if rule == "shorter_list" and patch[key] is not None:
            codes = settings.get("codes", {}).get(key, ())
            before = 0 if facts[key] in codes else len(facts[key].split(","))
            after = 0 if patch[key] in codes else len(patch[key].split(","))
            if after >= before:
                continue
        flagged.append(key)
    return sorted(flagged)


def range_feedback(fields, key, text):
    """Only explain a failed bound on an already selected numeric field."""
    digits = text.strip()
    if not (1 <= len(digits) <= 10 and digits.isdecimal()):
        return ""
    for spec in fields:
        if spec["id"] == key and spec["type"] == "number":
            low, high = spec["min"], spec["max"]
            if not low <= int(digits) <= high:
                return (f'Для поля «{spec["title"]}» допустимо от {low} до {high}. '
                        'Уточните значение или напишите, к чему относится число.')
    return ""
