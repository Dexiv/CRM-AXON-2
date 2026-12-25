"""No intent can create an operation. Only the workflow can commit a field change."""
from dataclasses import dataclass, field
from typing import Literal
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .alternatives import Query

from .common import digest


class MisplacedGuide(ValueError):
    """A clarification without changes used a guide reference instead of a missing field."""

    def __init__(self, message="misplaced_guide", *, topic=None):
        super().__init__(message)
        self.topic = topic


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
class IncompleteRead:
    """A candidate for one further blind check. No field is approved yet."""
    changes: list
    # Local offsets only. Never disclose either proposed number to the reader.
    alternate_span: tuple[str, int, int] | None = None
    literal_choice: str = ""


@dataclass(frozen=True)
class VerifiedAdditions:
    """Only the common, fresh fields may advance this turn."""
    keys: frozenset[str]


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
    withheld: str = ""
    # A possible subject for a question, never authority to reuse the text.
    topic: str = ""
    unbind: str = ""
    verified_correction: bool = False
    review_period: tuple[str, ...] = ()
    period: dict = field(default_factory=dict)
    price_reply: tuple[str, ...] = ()
    preview_end: str = ""
    privacy_language: str = ""
    salutation: tuple[str, ...] = ()
    comparison: "Query | None" = None
    discussing_lapsed_quote: bool = False
    estimate_only: bool = False
    reply_language: str = ""
    price_inquiry: bool = False

