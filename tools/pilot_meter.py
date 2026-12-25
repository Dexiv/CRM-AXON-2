"""Fixed catalogue for the synthetic pilot. No discovery or automatic provider fallback."""
from datetime import datetime, timezone
from decimal import Decimal
import json
from math import ceil
from time import monotonic
from threading import Lock

from axon.core import deadline, openai_provider as api
from tools.other_models import ProviderError, _count, call, wire_body

# Standard USD per million text tokens: uncached input, output, cached read, default write.
# Model aliases are independent from credential slots. OpenAI has two candidates.
VENDORS = {"openai": "openai", "gemini": "gemini", "anthropic": "anthropic",
           "openai_terra": "openai", "qwen": "qwen"}


def gemini_rate(year):
    if year >= 2027:
        return ("gemini-3.8-flash", "1.50", "7.50", "0.15", None)
    return ("gemini-3.8-flash", "0.75", "3.75", "0.075", None)


RATES = {
    "openai": ("gpt-6-luna", "0.10", "0.50", "0.01", "0.125"),
    "gemini": gemini_rate(datetime.now(timezone.utc).year),
    "qwen": ("qwen3.8-flash", "0.15", "0.47", "0.016", None),  # Singapore / International
    "anthropic": ("claude-haiku-5-5", "0.10", "0.50", "0.01", "0.125"),
    "openai_terra": ("gpt-6.1-terra", "1.00", "5.00", "0.05", "1.25"),
}
COUNTS = ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens")


def price(provider, counts):
    """Return None if a paid call cannot be accounted for."""
    incoming, outgoing, read, write = (counts.get(k) for k in COUNTS)
    if not all(type(n) is int and 0 <= n < 2**31 for n in (incoming, outgoing, read, write)):
        return None
    if incoming == 0 or incoming > 100_000 or read + write > incoming:
        return None
    _, inp, out, cached, creation = RATES[provider]
    if write and not creation:
        return None
    return (Decimal(inp) * (incoming - read - write) + Decimal(out) * outgoing
            + Decimal(cached) * read + Decimal(creation or 0) * write) / 1_000_000


def percentile(values, p):
    return sorted(values)[ceil(len(values) * p) - 1] if values else None


def envelope(answer, usage):
    return {"status": "completed", "usage": usage, "output": [
        {"type": "message", "role": "assistant", "status": "completed",
         "content": [{"type": "output_text", "text": json.dumps(answer)}]}]}


def remote(provider, model, key, payload):
    if VENDORS[provider] != "openai":
        answer, usage = call(provider, model, key, payload)
        return envelope(answer, usage), usage
    result = api._post_http(api._json(payload).encode("utf-8"), key)
    data = result.get("usage")
    data = data if type(data) is dict else {}
    details = data.get("input_tokens_details")
    details = details if type(details) is dict else {}
    resolved = result.get("model")
    if resolved != model or key in resolved:
        resolved = "unmatched" if resolved else None
    usage = {"input_tokens": _count(data, "input_tokens"), "output_tokens": _count(data, "output_tokens"),
             "cache_read_tokens": _count(details, "cached_tokens"),
             "cache_write_tokens": _count(details, "cache_write_tokens", 0),
             "resolved_model": resolved}
    # Reject partial output here, before the CRM attempts to read it. Otherwise
    # the paid call would appear successful in the pilot even on a refusal.
    if result.get("status") == "incomplete" and result.get("error") is None:
        info = result.get("incomplete_details")
        reason = info.get("reason") if type(info) is dict else None
        raise ProviderError(usage, reason, incomplete=True)
    try:
        fields = ("intent", "changes", "ask")
        if "voice" in payload.get("text", {}).get("format", {}).get("schema", {}).get("required", ()):
            fields += ("voice",)
        api._answer(result, fields)
        return result, usage
    except Exception:
        pass
    output = result.get("output")
    if result.get("status") == "completed" and type(output) is list and any(
            type(item) is dict and item.get("type") == "message"
            and item.get("role") == "assistant" and type(item.get("content")) is list
            and any(type(part) is dict and part.get("type") == "refusal" for part in item["content"])
            for item in output):
        raise ProviderError(usage, "refusal")
    raise ProviderError(usage)


# One live request per shared, process-local pilot ledger. Never wait behind
# another paid request or spend the same unreserved balance twice.
_guard = Lock()
_in_flight = set()


class Meter:
    """One provider, one run. No keys, prompt content or responses in records."""
    def __init__(self, provider, key, *, live, max_calls, budget, ledger=None, output_cap=1024,
                 paired_limits=False):
        if type(paired_limits) is not bool or (paired_limits and
                (provider not in ("openai", "anthropic") or output_cap != 2048)):
            raise ValueError("invalid paired experiment")
        if type(output_cap) is not int or not (output_cap == 1024 or
                                               (provider == "anthropic" and output_cap == 2048) or paired_limits):
            raise ValueError("invalid pilot output cap")
        self.output_cap = output_cap
        self.provider = provider
        self.model = RATES[provider][0]
        self.key = key
        self.live = live
        self.max_calls = max_calls
        self.budget = budget
        self.calls = []
        self.stop = None
        self.rejected_bytes = None
        self.rejected_wire_bytes = None
        self.spent = Decimal(0)
        self.ledger = {} if ledger is None else ledger
        self.vendor = VENDORS[provider]
        self.script = None
        self.repair_evidence = None
        self.timeout_allowance = 0
        self.output_limited = False
        self.timed_out = False

    def begin_dialogue(self):
        """Only a new scenario can clear a timeout or truncation. Keep all run-wide limits."""
        self.output_limited = False
        self.timed_out = False

    def request(self, body, _placeholder):
        if not self.live:
            return self._request(body)
        ledger_id = id(self.ledger)
        with _guard:
            if ledger_id in _in_flight:
                raise deadline.CapacityError("pilot_ledger_busy")
            _in_flight.add(ledger_id)
        try:
            return self._request(body)
        finally:
            with _guard:
                _in_flight.remove(ledger_id)

    def _request(self, body):
        try:
            deadline.remaining()
        except deadline.TurnExpired:
            raise deadline.ExpiredBeforeSend("turn_expired") from None
        if self.output_limited or self.timed_out:
            raise deadline.NotSent("pilot_dialogue_stopped")
        if self.stop or len(self.calls) >= self.max_calls:
            self.stop = self.stop or "call_limit"
            raise deadline.NotSent("pilot_stopped")
        payload = json.loads(body)
        if payload["model"] != self.model or payload["max_output_tokens"] != 1024:
            self.stop = "configuration_changed"
            raise deadline.NotSent("pilot_stopped")
        # Only a pre-registered experiment can raise the vendor ceiling. Never
        # change it in response to a truncation, or accept a prompt override.
        if self.output_cap != 1024:
            payload["max_output_tokens"] = self.output_cap
        # Conservative reservation. Only the provider can guarantee an account spending cap.
        try:
            wire_bytes = len(api._json(payload).encode("utf-8") if self.vendor == "openai"
                             else wire_body(self.provider, self.model, payload))
        except (KeyError, ValueError, TypeError):
            self.stop = "request_rejected"
            self.rejected_bytes = len(body)
            raise deadline.NotSent("pilot_stopped") from None
        reserved_input = max(len(body), wire_bytes) + 8192
        reserve = price(self.provider, dict(input_tokens=reserved_input, output_tokens=self.output_cap,
                                             cache_read_tokens=0,
                                             cache_write_tokens=reserved_input if RATES[self.provider][4] else 0))
        balance = self.ledger.get(self.vendor, Decimal(0))
        if self.live and (balance is None or reserve is None or balance + reserve > self.budget):
            self.stop = "unpriced_request" if reserve is None else "budget_reserve"
            self.rejected_bytes = len(body)
            self.rejected_wire_bytes = wire_bytes
            raise deadline.NotSent("pilot_stopped")
        data = json.loads(payload["input"])
        verification = "missing" not in data
        row = {"verification": verification, "bytes": len(body), "wire_bytes": wire_bytes, "status": "ok"}
        if self.output_cap != 1024:
            row["output_cap"] = self.output_cap
        self.calls.append(row)
        started = monotonic()
        usage = {}
        try:
            if self.live:
                result, usage = remote(self.provider, self.model, self.key, payload)
            else:
                answer = self.script
                if (self.repair_evidence and (verification or data.get("error") == "incomplete_quantity_clause")
                        and len(answer["changes"]) == 1):
                    original = answer["changes"][0]
                    if original["evidence"] in self.repair_evidence and self.repair_evidence in data["text"]:
                        answer = {**answer, "changes": [{**original, "evidence": self.repair_evidence}]}
                        row["scripted_evidence_repair"] = True
                if verification:
                    ids = {field["id"] for field in data["fields"]}
                    topic = answer["ask"] if answer["intent"] == "consult" else ""
                    answer = {**answer, "ask": topic, "changes": [
                        c for c in answer["changes"] if c["field"] in ids]}
                result = envelope(answer, {})
        except (deadline.CapacityError, deadline.ConnectFailed) as exc:
            self.calls.pop()
            self.stop = "connect_failed" if isinstance(exc, deadline.ConnectFailed) else "local_capacity"
            raise
        except Exception as exc:
            if isinstance(exc, ProviderError):
                usage = exc.usage
                if exc.incomplete:
                    row["provider_status"] = "incomplete"
                if exc.stop_reason:
                    row["stop_reason"] = exc.stop_reason
                # A token count by itself does not prove truncation.
                self.output_limited = ((self.vendor == "anthropic" and exc.stop_reason == "max_tokens")
                                       or (self.vendor == "openai" and exc.incomplete
                                           and exc.stop_reason == "max_output_tokens"))
            self.timed_out = isinstance(exc, TimeoutError) or (isinstance(exc, ProviderError)
                                                               and getattr(exc, "timed_out", False))
            if self.timed_out and self.live and self.timeout_allowance > 0:
                # A failed turn stays failed. Charge its entire reservation against
                # this run's cap before starting the next independent dialogue.
                self.timeout_allowance -= 1
                row.update(status="transport_or_format_error", timeout_reserve_usd=str(reserve))
            elif self.output_limited:
                row["status"] = "output_limit"
            else:
                row["status"] = "transport_or_format_error"
                self.stop = "provider_error"
            if self.timed_out:
                row["timeout_scope"] = ("turn" if isinstance(exc, deadline.TurnExpired)
                                        or getattr(exc, "turn_expired", False) else "socket")
                row["failure_code"] = "timeout"
                raise api.TransportTimeout("pilot_provider_error") from None
            if self.output_limited:
                row["failure_code"] = "output_limit"
                raise api.OutputLimit("pilot_provider_error") from None
            raise ValueError("pilot_provider_error") from None
        finally:
            row["ms"] = round(1000 * (monotonic() - started))
            if self.live and self.stop not in ("local_capacity", "connect_failed"):
                counts = {name: usage.get(name) if type(usage.get(name)) is int else None for name in COUNTS}
                resolved = usage.get("resolved_model")
                # The catalogue pins exact model IDs. A new snapshot or alias
                # needs independent verification of its version and tariff.
                matched = type(resolved) is str and resolved == self.model and self.key not in resolved
                if not matched and not self.stop and "timeout_reserve_usd" not in row:
                    self.stop = "model_unknown" if not resolved else "model_mismatch"
                    row["status"] = self.stop
                cost = price(self.provider, counts) if matched else None
                row.update(counts, usd=str(cost) if cost is not None else None,
                           resolved_model=resolved if matched else None)
                if "timeout_reserve_usd" in row:
                    self.ledger[self.vendor] = balance + reserve
                elif cost is None:
                    self.ledger[self.vendor] = None
                    self.stop = self.stop or "usage_unknown"
                else:
                    self.spent += cost
                    self.ledger[self.vendor] = balance + cost
                    if self.ledger[self.vendor] >= self.budget:
                        self.stop = self.stop or "budget"
        if self.stop in ("model_unknown", "model_mismatch"):
            raise ValueError("pilot_model_identity")
        return result

