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
    # Every model call goes through the LiteLLM gateway (design decisions §14). "haiku" sends the
    # requests above unchanged to its Anthropic-format endpoint; "ollama" sends them to a local model.
    bursa_llm_provider: Literal["haiku", "ollama"] = "haiku"
    bursa_gateway_url: str = "http://127.0.0.1:4000"
    litellm_master_key: str = ""   # the gateway's own key, the same .env value the gateway reads
    # The backend's own key on the gateway: the start script registers it with a budget, limits and the models
    # it may use. Empty: the backend sends the master key (no budget), as a gateway without its database needs.
    bursa_gateway_key: str = ""
    # Must be a model_name in gateway/models.yaml. Its timeout is set there, in the gateway.
    bursa_ollama_model: str = "qwen3.5:4b"
    # Sent to Ollama as num_ctx with every request: Ollama's default is far smaller and cuts longer prompts silently.
    bursa_ollama_context_tokens: int = 40960
    bursa_ollama_batch_chars: int = 12000

    @field_validator("anthropic_model", "bursa_verifier_model")
    @classmethod
    def model_name(cls, value: str, info) -> str:
        """Catch typos (a stray dot, quote or space) at startup, not as a 404 halfway through a run."""
        value = value.strip()
        if not re.fullmatch(r"claude-[a-z0-9]+(?:-[a-z0-9]+)*", value):
            raise ValueError(f"{info.field_name.upper()}={value!r} is not a model name like claude-haiku-5-5. Check the .env file in the project root.")
        return value

    @field_validator("bursa_ollama_model")
    @classmethod
    def ollama_model_name(cls, value: str) -> str:
        value = value.strip()
        if not re.fullmatch(r"[a-z0-9][a-z0-9._/-]*(?::[a-z0-9._-]*[a-z0-9])?", value, re.I) or value.endswith((".", "-")):
            raise ValueError(f"BURSA_OLLAMA_MODEL={value!r} is not an Ollama model tag like qwen3.5:4b. Check the .env file in the project root.")
        return value

    @property
    def data_dir(self) -> Path:
        return self.bursa_data_dir.resolve()

    @property
    def local(self) -> bool:
        return self.bursa_llm_provider == "ollama"

    @property
    def gateway_url(self) -> str:
        return self.bursa_gateway_url.strip().rstrip("/")

    @property
    def model(self) -> str:
        """The model every coverage and investigator call uses."""
        return self.bursa_ollama_model if self.local else self.anthropic_model

    @property
    def verifier_model(self) -> str:
        return self.bursa_ollama_model if self.local else self.bursa_verifier_model

    @property
    def coverage_batch_chars(self) -> int:
        return min(self.bursa_coverage_batch_chars, self.bursa_ollama_batch_chars) if self.local else self.bursa_coverage_batch_chars

    @property
    def model_label(self) -> str:
        return f"{self.bursa_ollama_model} (local)" if self.local else "Haiku"

    @property
    def model_configured(self) -> bool:
        """Haiku needs ANTHROPIC_API_KEY (the gateway reads it from the same .env); a local model needs no key."""
        return self.local or bool(self.anthropic_api_key)
