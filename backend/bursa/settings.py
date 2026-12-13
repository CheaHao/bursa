import re
from pathlib import Path
from typing import Literal

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    bursa_data_dir: Path = Path("data")
    anthropic_api_key: str = ""
    anthropic_model: str = "claude-haiku-5-5"
    bursa_workflow_mode: Literal["mock", "evidence"] = "evidence"
    bursa_docling_artifacts_path: Path | None = Path(".cache/docling")
    bursa_extraction_backend: Literal["docling", "native"] = "docling"
    # Docling stops converting when this many seconds have passed and returns
    # only the pages it finished. Large reports can need well over 10 minutes.
    bursa_docling_timeout_seconds: float = 3600
    bursa_coverage_batch_chars: int = 36000
    bursa_model_input_limit: int = 50000
    # Model turns per investigation session before it pauses for review.
    bursa_investigator_max_turns: int = 60
    # Second, independent check of classifications and group total income parts (design decisions 11.10).
    bursa_verifier_enabled: bool = True
    bursa_verifier_model: str = "claude-haiku-5-5"
    bursa_verifier_effort: Literal["low", "medium", "high", "xhigh", "max"] = "high"

    @field_validator("anthropic_model", "bursa_verifier_model")
    @classmethod
    def model_name(cls, value: str, info) -> str:
        """Catch typos (a stray dot, quote or space) at startup, not as a 404 halfway through a run."""
        value = value.strip()
        if not re.fullmatch(r"claude-[a-z0-9]+(?:-[a-z0-9]+)*", value):
            raise ValueError(f"{info.field_name.upper()}={value!r} is not a model name like claude-haiku-5-5. Check the .env file in the project root.")
        return value

    @property
    def data_dir(self) -> Path:
        return self.bursa_data_dir.resolve()
