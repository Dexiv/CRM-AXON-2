"""Aggregate technical outcomes without serializing prompts, replies or contact details."""
from collections import Counter
from math import ceil

from django.db import transaction

from .models import Audit


def resolve(pending, tenant):
    result = pending.resolve()
    if len(result) > 3 and result[3]["calls"]:
        # Record actual network attempts before applying the proposal. A concurrent
        # edit, timeout or human takeover may legitimately discard the entire turn.
        from .channels.http import scope
        with transaction.atomic():
            scoped = scope(tenant.slug)
            if scoped.pk != tenant.pk:
                raise ValueError("scope_changed")
            Audit.objects.create(tenant=scoped, topic="model.usage", payload={
                "turn": result[0], "provider": result[2], "outcome": result[1].reason,
                "elapsed_ms": result[3]["elapsed_ms"], "calls": result[3]["calls"],
                "checks": result[3].get("checks", [])})
    return result


def report(tenant, limit):
    # A bounded sample of the same log for commands and usage. Its edges can cut
    # through a conversation, so never divide model activity by completed cases.
    rows = list(Audit.objects.filter(tenant=tenant, topic__in=["case.command", "model.usage"])
                .order_by("-created_at", "-id").values("topic", "created_at", "payload")[:limit + 1])
    handoffs, intents, outcomes = Counter(), Counter(), Counter()
    elapsed, calls = [], []
    commands = knowledge = date_hints = 0
    for row in rows[:limit]:
        payload = row["payload"]
        if row["topic"] == "model.usage":
            calls.extend(payload["calls"])
            elapsed.append(payload["elapsed_ms"])
            outcomes[payload["outcome"]] += 1
            continue
        commands += 1
        if reason := payload.get("handoff_reason"):
            handoffs[reason] += 1
        if interpretation := payload.get("interpretation"):
            intents[interpretation.get("intent", "unclassified")] += 1
        knowledge += int("knowledge" in payload)
        date_hints += int("date_hint" in payload)
    elapsed.sort()

    def percentile(p):
        return elapsed[ceil(len(elapsed) * p) - 1] if elapsed else None

    def total(key):
        values = [item.get(key) for item in calls]
        return sum(values) if values and None not in values else None

    return {"sample": {"events": min(len(rows), limit), "truncated": len(rows) > limit,
                       "newest": rows[0]["created_at"] if rows else None,
                       "oldest": rows[min(len(rows), limit) - 1]["created_at"] if rows else None},
            "commands": commands, "interpretations": dict(intents),
            "knowledge_answers": knowledge, "date_hints": date_hints, "handoffs": dict(handoffs),
            "remote": {"turns": len(elapsed), "calls": len(calls), "outcomes": dict(outcomes),
                       "models": dict(Counter(item["model"] for item in calls)),
                       "p50_turn_ms": percentile(.5), "p95_turn_ms": percentile(.95),
                       "input_tokens": total("input_tokens"), "output_tokens": total("output_tokens"),
                       "cost": None}}
