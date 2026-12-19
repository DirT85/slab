"""The shape of every chain answer. Nothing leaves SLAB without its provenance."""
from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field
from typing import Any

EXPLORER = "https://solscan.io"


def tx_link(sig: str) -> str:
    return f"{EXPLORER}/tx/{sig}"


def account_link(addr: str) -> str:
    return f"{EXPLORER}/account/{addr}"


@dataclass
class Evidence:
    """A verifiable pointer: anyone can open the link and check the claim."""
    kind: str  # "tx" | "account" | "api"
    ref: str
    link: str
    note: str = ""


@dataclass
class Answer:
    question: str
    intent: str
    status: str  # "ok" | "incomplete" | "unavailable" | "error"
    summary: str
    metric_definition: str = ""
    period: str = ""
    coverage: str = ""
    source: list[str] = field(default_factory=list)
    observed_at: float = field(default_factory=time.time)
    verification: str = "unverified"  # "on-chain evidence" | "third-party aggregate" | "unverified"
    limitations: list[str] = field(default_factory=list)
    facts: list[str] = field(default_factory=list)
    hypotheses: list[str] = field(default_factory=list)
    evidence: list[Evidence] = field(default_factory=list)
    data: dict[str, Any] = field(default_factory=dict)
    cached: bool = False
    stale: bool = False

    def to_dict(self) -> dict:
        d = asdict(self)
        d["observed_at_iso"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self.observed_at))
        return d

    @classmethod
    def from_dict(cls, value: dict) -> "Answer":
        fields = {k: v for k, v in value.items() if k in cls.__dataclass_fields__}
        fields["evidence"] = [e if isinstance(e, Evidence) else Evidence(**e) for e in fields.get("evidence", [])]
        return cls(**fields)


def unavailable(question: str, intent: str, why: str, source: list[str] | None = None) -> Answer:
    return Answer(question=question, intent=intent, status="unavailable", summary=why,
                  source=source or [], limitations=[why])
