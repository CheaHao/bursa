from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ReviewDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_id: str = Field(min_length=1, max_length=100, pattern=r"^[A-Za-z0-9_-]+$")
    review_round: int = Field(ge=1)
    decision: Literal["accept", "investigate"]
    note: str = Field(default="", max_length=4000)
    # The review ledger revision the reviewer saw when accepting (M5). If the ledger has changed
    # since, the decision is refused so the frozen calculation is the one the reviewer checked.
    ledger_revision: int | None = Field(default=None, ge=0)


class Allocation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    policy_id: str = Field(min_length=1, max_length=80)
    share: str = Field(min_length=1, max_length=20, description="Decimal between 0 and 1, e.g. 0.4")


class LedgerDecision(BaseModel):
    """One reviewer decision on one item of the review ledger (design decisions 12)."""
    model_config = ConfigDict(extra="forbid")
    subject: str = Field(min_length=3, max_length=120, pattern=r"^[a-z_]+:[A-Za-z0-9_.-]+$")
    action: Literal["accept", "correct", "reject", "reopen", "confirm_absent", "applies", "does_not_apply", "close", "acknowledge"]
    rationale: str = Field(default="", max_length=2000)
    values: dict[str, str | None] | None = None
    allocations: list[Allocation] | None = Field(default=None, max_length=10)
    evidence_ids: list[str] = Field(default_factory=list, max_length=10)


class LedgerDecisions(BaseModel):
    model_config = ConfigDict(extra="forbid")
    based_on_revision: int = Field(ge=0)
    decisions: list[LedgerDecision] = Field(min_length=1, max_length=50)


class CalculateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    based_on_revision: int = Field(ge=0)


class ReportMetadata(BaseModel):
    issuer: str = Field(min_length=1, max_length=200)
    fiscal_year_end: date
    # Optional: currency and scale are taken from each figure in the report itself.
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    unit: Literal["units", "thousands", "millions"] | None = None


class ManualEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid")
    page: int = Field(ge=1)
    bbox: list[float] = Field(min_length=4, max_length=4)
    text: str = Field(min_length=1, max_length=2000)
    rationale: str = Field(min_length=1, max_length=2000)

    @model_validator(mode="after")
    def valid_box(self):
        import math
        if any(not math.isfinite(v) or v < 0 or v > 1 for v in self.bbox):
            raise ValueError("Coordinates must be finite normalized values between 0 and 1")
        if self.bbox[0] >= self.bbox[2] or self.bbox[1] >= self.bbox[3]:
            raise ValueError("Selection must have positive width and height")
        return self
