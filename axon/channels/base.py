from dataclasses import dataclass


@dataclass(frozen=True)
class Reference:
    kind: str
    key: str
    excerpt: str = ""


@dataclass(frozen=True)
class Inbound:
    event_id: str
    sender: str
    text: str
    timestamp: int
    kind: str = "message"
    references: tuple[Reference, ...] = ()
    public: bool = False
    plain_text: bool = False

