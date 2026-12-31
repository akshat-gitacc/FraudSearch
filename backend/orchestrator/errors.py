from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, Optional


class PipelineError(Exception):
    """Base error with a stable code and the stage where it happened."""

    code = "PIPELINE_ERROR"

    def __init__(
        self,
        message: str,
        *,
        stage: Optional[str] = None,
        details: Optional[Dict[str, Any]] = None,
        cause: Optional[BaseException] = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.stage = stage
        self.details = details or {}
        self.cause = cause

    def to_dict(self) -> Dict[str, Any]:
        record: Dict[str, Any] = {
            "code": self.code,
            "type": type(self).__name__,
            "message": self.message,
            "stage": self.stage,
            "details": self.details,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        if self.cause is not None:
            record["cause_type"] = type(self.cause).__name__
            record["cause_message"] = str(self.cause)
        return record


class InvalidPDFError(PipelineError):
    code = "INVALID_PDF"


class InvalidGitHubURLError(PipelineError):
    code = "INVALID_GITHUB_URL"


class RepositoryCloneError(PipelineError):
    code = "REPOSITORY_CLONE_FAILED"


class ParsingError(PipelineError):
    code = "PARSING_FAILED"


class GroqRateLimitError(PipelineError):
    code = "GROQ_RATE_LIMIT"


class GroqAPIError(PipelineError):
    code = "GROQ_API_ERROR"


class ExtractionError(PipelineError):
    code = "EXTRACTION_FAILED"


class SchemaValidationError(PipelineError):
    code = "SCHEMA_VALIDATION_FAILED"


class ComparisonError(PipelineError):
    code = "COMPARISON_FAILED"


class ReportGenerationError(PipelineError):
    code = "REPORT_GENERATION_FAILED"


def is_rate_limit_error(exc: BaseException) -> bool:
    status_code = getattr(exc, "status_code", None)
    if isinstance(status_code, int) and status_code == 429:
        return True
    text = f"{type(exc).__name__} {exc}".lower()
    return any(
        token in text
        for token in (
            "rate limit",
            "ratelimit",
            "rate_limit",
            "too many requests",
            "error code: 429",
            " 429",
            "tokens per minute",
            "tokens per day",
            "output tokens per minute",
        )
    )


def error_for_stage(message: str, stage: Optional[str], exc: BaseException) -> PipelineError:
    """Convert an unexpected exception into a coded pipeline error."""
    if isinstance(exc, PipelineError):
        if exc.stage is None:
            exc.stage = stage
        return exc
    if is_rate_limit_error(exc):
        return GroqRateLimitError(message, stage=stage, cause=exc)
    mapping = {
        "PARSING": ParsingError,
        "EXTRACTING": ExtractionError,
        "NORMALIZING": SchemaValidationError,
        "COMPARING": ComparisonError,
        "GENERATING_REPORT": ReportGenerationError,
    }
    error_cls = mapping.get(stage or "", PipelineError)
    return error_cls(message, stage=stage, cause=exc)
