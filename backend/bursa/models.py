from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ReviewDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_id: str = Field(min_length=1, max_length=100, pattern=r"^[A-Za-z0-9_-]+$")
    review_round: int = Field(ge=1)
    decision: Literal["accept", "investigate"]
    note: str = Field(default="", max_length=4000)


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
