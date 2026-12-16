"""No intent can create an operation. Only the workflow can commit a field change."""
from dataclasses import dataclass, field
from typing import Literal

from .common import digest


class UnquotedEvidence(ValueError):
    """Only a citation can change on repair. Never send the original candidates back."""

    def __init__(self, changes):
        super().__init__("provider_unavailable")
        self.signature = self._signature(changes)
        self.feedback = "evidence_not_found"

    @staticmethod
    def _signature(changes):
        return digest(sorted((item["field"], item["value"]) for item in changes))

    def matches(self, changes):
        return self.signature == self._signature(changes)


@dataclass(frozen=True)
class DisputedField:
    """Two validated readings identify just one new field but disagree on its value."""
    key: str


@dataclass(frozen=True)
class CoverageGap:
    """Facts match but the verifier left part of the utterance unaccounted for."""


@dataclass(frozen=True)
class VerifiedSupplement:
    """A complete second reading agrees the turn contains only an unrelated addition."""


@dataclass(frozen=True)
class Proposal:
    intent: Literal["update", "handoff", "clarify"]
    patch: dict
    reason: str
    attempts: int
    spans: dict[str, tuple[int, int]] = field(default_factory=dict)
    dates: dict | None = None
    ask: str = ""
    verified_supplement: bool = False
    coverage_gap: bool = False
    dismissed: str = ""
    consult: str = ""

