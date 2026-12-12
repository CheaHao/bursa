from pathlib import Path
from typing import Literal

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

    @property
    def data_dir(self) -> Path:
        return self.bursa_data_dir.resolve()
