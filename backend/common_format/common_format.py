"""Common Structured Format v1.2.0: keys, helpers, and schema-based validation.

Both the paper LLM output (output1) and the code LLM output (output2) follow
schema.json in this folder. The comparison engine writes a third file that
follows comparison_report.schema.json. This module gives:

* the deterministic canonical-key and unit rules shared by both outputs,
* semantic validation that mirrors both schemas without third-party packages,
* engine helpers for coverage, evidence strength, and join keys,
* a command line tool to validate source documents and comparison reports.

Usage:
    python common_format.py file1.json [file2.json ...]
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Tuple
from urllib.parse import urlsplit, urlunsplit
from jsonschema.validators import validator_for
from jsonschema.exceptions import SchemaError

SCHEMA_VERSION = "1.2.0"
SCHEMA_PATH = Path(__file__).with_name("schema.json")
REPORT_SCHEMA_PATH = Path(__file__).with_name("comparison_report.schema.json")

SOURCE_TYPES = ("paper", "code")

EVIDENCE_KINDS = (
    "abstract",
    "section",
    "paragraph",
    "table",
    "figure",
    "formula",
    "footnote",
    "references",
    "front_matter",
    "file",
    "function",
    "class",
    "docstring",
    "config",
    "readme",
    "script",
    "dependency_file",
)

ENTITY_KINDS = (
    "hyperparameter",
    "metric_result",
    "component",
    "method",
    "dataset",
    "dependency",
    "link",
)

VALUE_TYPES = ("number", "integer", "string", "boolean")
COMPARATORS = ("eq", "gte", "lte", "range")
SCOPES = ("model", "training", "data", "evaluation", "other")
ROLES = ("model", "module", "layer", "block", "pipeline_stage", "other")
METHOD_CATEGORIES = (
    "algorithm",
    "technique",
    "training_procedure",
    "evaluation_procedure",
    "other",
)
LINK_TYPES = ("code_repository", "dataset", "paper", "project_page", "other")
DIRECTIONS = ("higher_is_better", "lower_is_better", None)
ECOSYSTEMS = ("python", "conda", "npm", "system", "other", None)
REQUIREMENT_TYPES = ("runtime", "development", "optional", "unknown", None)
EXTRACTION_MODES = ("direct", "inferred")
MODALITIES = ("asserted", "hedged", None)
COVERAGE_UNITS = ("files", "sections", "mixed")
VALIDATION_STATUSES = ("pending", "valid", "invalid")
NUMERIC_VALUE_TYPES = ("number", "integer")

# The code evidence strength rule. Only these evidence kinds prove that a
# component, method, dataset, or value exists in the repository. readme,
# docstring, dependency_file, and paper kinds can describe a thing but do not
# prove it.
IMPLEMENTATION_EVIDENCE_KINDS = (
    "file",
    "function",
    "class",
    "config",
    "script",
)

DEPENDENCY_EVIDENCE_KINDS = (
    *IMPLEMENTATION_EVIDENCE_KINDS,
    "dependency_file",
)

ISO_DATETIME = re.compile(
    r"^\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?$"
)

# Known unit spellings. The canonical form is the value on the right.
UNIT_ALIASES = {
    "%": "%",
    "percent": "%",
    "pct": "%",
    "percentage": "%",
    "per cent": "%",
    "s": "s",
    "sec": "s",
    "secs": "s",
    "second": "s",
    "seconds": "s",
    "ms": "ms",
    "msec": "ms",
    "msecs": "ms",
    "millisecond": "ms",
    "milliseconds": "ms",
    "min": "min",
    "mins": "min",
    "minute": "min",
    "minutes": "min",
    "h": "h",
    "hr": "h",
    "hrs": "h",
    "hour": "h",
    "hours": "h",
    "b": "B",
    "byte": "B",
    "bytes": "B",
    "kb": "KB",
    "kilobyte": "KB",
    "kilobytes": "KB",
    "mb": "MB",
    "megabyte": "MB",
    "megabytes": "MB",
    "gb": "GB",
    "gigabyte": "GB",
    "gigabytes": "GB",
}

TOP_LEVEL_KEYS = {
    "schema_version",
    "source",
    "coverage",
    "normalization",
    "evidence",
    "entities",
    "notes",
}
TOP_LEVEL_REQUIRED = ("schema_version", "source", "coverage", "evidence", "entities")
SOURCE_KEYS = {
    "source_type",
    "id",
    "title",
    "url",
    "parser",
    "source_files",
    "commit_hash",
    "extraction_date",
}
COVERAGE_KEYS = {
    "unit",
    "items_discovered",
    "items_processed",
    "items_failed",
    "uninspected_scope",
    "warnings",
}
COVERAGE_REQUIRED = (
    "unit",
    "items_discovered",
    "items_processed",
    "items_failed",
    "uninspected_scope",
    "warnings",
)
NORMALIZATION_KEYS = {"llm_model", "normalized_at", "validation_status", "warnings"}
NORMALIZATION_REQUIRED = (
    "llm_model",
    "normalized_at",
    "validation_status",
    "warnings",
)
EVIDENCE_KEYS = {"id", "kind", "location", "excerpt"}
LOCATION_KEYS = {
    "file",
    "symbol",
    "section",
    "page",
    "line_start",
    "line_end",
    "table",
    "figure",
}
LOCATOR_KEYS = ("file", "section", "page", "line_start", "table", "figure")
ENTITY_BASE_KEYS = {
    "id",
    "kind",
    "name",
    "canonical_key",
    "aliases",
    "description",
    "evidence_ids",
    "confidence",
    "extraction_mode",
    "modality",
    "details",
}
ENTITY_REQUIRED = (
    "id",
    "kind",
    "name",
    "canonical_key",
    "evidence_ids",
    "extraction_mode",
    "details",
)

DETAILS_KEYS = {
    "hyperparameter": {
        "value",
        "value_type",
        "unit",
        "comparator",
        "value_upper",
        "scope",
        "symbol",
        "source_context",
    },
    "metric_result": {
        "metric",
        "dataset",
        "model",
        "value",
        "unit",
        "split",
        "direction",
    },
    "component": {"role", "parent", "attributes"},
    "method": {"category", "formula"},
    "dataset": {"source", "attributes"},
    "dependency": {"package", "version", "ecosystem", "requirement_type"},
    "link": {"url", "link_type"},
}
DETAILS_REQUIRED = {
    "hyperparameter": ("value", "value_type", "comparator", "scope"),
    "metric_result": ("metric", "dataset", "model", "value"),
    "component": ("role",),
    "method": ("category",),
    "dataset": (),
    "dependency": ("package", "version"),
    "link": ("url", "link_type"),
}
ATTRIBUTE_KEYS = {"name", "canonical_key", "value", "value_type", "unit"}
ATTRIBUTE_REQUIRED = ("name", "canonical_key", "value", "value_type")

REPORT_TOP_LEVEL_KEYS = {
    "schema_version",
    "comparison_id",
    "generated_at",
    "engine_version",
    "paper",
    "code",
    "findings",
    "summary",
    "notes",
}
REPORT_TOP_LEVEL_REQUIRED = (
    "schema_version",
    "comparison_id",
    "paper",
    "code",
    "findings",
    "summary",
)
REPORT_INPUT_KEYS = {"document_id", "source_files", "commit_hash", "coverage_complete"}
REPORT_INPUT_REQUIRED = ("document_id", "source_files", "commit_hash", "coverage_complete")
REPORT_SIDE_KEYS = {"entity_ids", "name", "display", "value", "unit", "source_refs"}
REPORT_SIDE_REQUIRED = ("entity_ids", "name", "display", "value", "unit", "source_refs")
REPORT_KEY_KEYS = {"kind", "canonical_key", "scope"}
REPORT_KEY_REQUIRED = ("kind", "canonical_key", "scope")
REPORT_FINDING_KEYS = {
    "id",
    "category",
    "status",
    "severity",
    "confidence",
    "key",
    "title",
    "explanation",
    "paper",
    "code",
    "evidence",
    "coverage_note",
}
REPORT_FINDING_REQUIRED = (
    "id",
    "category",
    "status",
    "severity",
    "confidence",
    "key",
    "title",
    "explanation",
    "paper",
    "code",
    "evidence",
    "coverage_note",
)
REPORT_SNAPSHOT_KEYS = {"side", "evidence_id", "kind", "location", "excerpt"}
REPORT_SNAPSHOT_REQUIRED = ("side", "evidence_id", "kind", "location", "excerpt")
REPORT_CATEGORIES = (
    "NUMERICAL",
    "CONFIGURATION",
    "STRUCTURAL",
    "METHOD",
    "DATASET",
    "METRIC",
    "DEPENDENCY",
    "LINK",
)
REPORT_STATUSES = (
    "MATCH",
    "PARTIAL_MATCH",
    "POTENTIAL_MISMATCH",
    "MISSING_IN_CODE",
    "MISSING_IN_PAPER",
    "UNVERIFIABLE",
    "NOT_APPLICABLE",
)
REPORT_SEVERITIES = ("INFO", "LOW", "MEDIUM", "HIGH")
SUMMARY_STATUS_FIELDS = (
    ("matches", "MATCH"),
    ("partial_matches", "PARTIAL_MATCH"),
    ("potential_mismatches", "POTENTIAL_MISMATCH"),
    ("missing_in_code", "MISSING_IN_CODE"),
    ("missing_in_paper", "MISSING_IN_PAPER"),
    ("unverifiable", "UNVERIFIABLE"),
    ("not_applicable", "NOT_APPLICABLE"),
)
SUMMARY_KEYS = ("total_findings",) + tuple(field for field, _ in SUMMARY_STATUS_FIELDS)
BOTH_SIDED_STATUSES = ("MATCH", "PARTIAL_MATCH", "POTENTIAL_MISMATCH")


# ---------------------------------------------------------------------------
# Canonicalization rules (the same rules are written in SCHEMA.md).
# ---------------------------------------------------------------------------


def normalize_name(text: str) -> str:
    """Turn a label into one canonical snake_case key.

    "Koopman Predictor", "KoopmanPredictor", "koopman-predictor" all become
    "koopman_predictor". CamelCase and acronyms are split before lowercasing.
    """
    if not isinstance(text, str):
        return ""
    value = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    value = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1_\2", value)
    value = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", value)
    value = re.sub(r"[^0-9A-Za-z]+", "_", value)
    return re.sub(r"_+", "_", value).strip("_").lower()


def canonical_url(url: str) -> str:
    """Lowercase scheme and host, drop www., query, fragment, trailing slash and .git."""
    if not isinstance(url, str):
        return ""
    raw = url.strip()
    if not raw:
        return ""
    parts = urlsplit(raw)
    scheme = parts.scheme.lower()
    netloc = parts.netloc.lower()
    if netloc.startswith("www."):
        netloc = netloc[4:]
    path = parts.path.rstrip("/")
    if path.lower().endswith(".git"):
        path = path[:-4]
    return urlunsplit((scheme, netloc, path, "", ""))


def normalize_unit(unit: str) -> str:
    """Return the canonical spelling of a known unit. Unknown units stay as written."""
    if not isinstance(unit, str):
        return unit
    raw = unit.strip()
    if not raw:
        return ""
    return UNIT_ALIASES.get(raw.lower(), raw)


# Canonical entity aliases. Keys are normalize_name outputs. Values are the
# canonical key used on both paper and code sides so surface spelling noise
# (NumPy vs numpy, sklearn vs scikit-learn) cannot produce contradictory
# "missing in code" and "missing in paper" findings for the same entity.
ENTITY_ALIASES: Dict[str, Dict[str, str]] = {
    "dependency": {
        "num_py": "numpy",
        "numpy": "numpy",
        "np": "numpy",
        "sci_py": "scipy",
        "scipy": "scipy",
        "py_torch": "torch",
        "pytorch": "torch",
        "scikit_learn": "scikit_learn",
        "scikitlearn": "scikit_learn",
        "sklearn": "scikit_learn",
        "opencv": "opencv_python",
        "cv2": "opencv_python",
        "open_cv": "opencv_python",
        "py_yaml": "pyyaml",
        "pyyaml": "pyyaml",
        "pil": "pillow",
        "python_imaging_library": "pillow",
    },
}

# Canonical metric names. Aliases that mean the same metric join to one key.
METRIC_ALIASES: Dict[str, str] = {
    "acc": "accuracy",
    "top1_accuracy": "accuracy",
    "top_1_accuracy": "accuracy",
    "roc_auc": "auroc",
    "roc_auc_score": "auroc",
    "au_roc": "auroc",
    "area_under_roc_curve": "auroc",
    "mean_squared_error": "mse",
    "root_mean_squared_error": "rmse",
    "mean_absolute_error": "mae",
    "mean_absolute_percentage_error": "mape",
    "f1_score": "f1",
}


def canonicalize_name(kind: str, text: str) -> str:
    """Return the canonical key for an entity name of a given kind."""
    base = normalize_name(text)
    return ENTITY_ALIASES.get(kind, {}).get(base, base)


def canonical_metric_name(text: str) -> str:
    """Return the canonical metric name, folding known aliases."""
    base = normalize_name(text)
    return METRIC_ALIASES.get(base, base)


def canonical_key_for_entity(entity: Dict[str, Any]) -> str:
    """Compute the join key for an entity. The engine matches on this key."""
    kind = entity.get("kind")
    details = entity.get("details") or {}
    if kind in ("hyperparameter", "component", "method", "dataset"):
        return canonicalize_name(kind, entity.get("name", ""))
    if kind == "dependency":
        return canonicalize_name(
            "dependency", details.get("package") or entity.get("name", "")
        )
    if kind == "link":
        return canonical_url(details.get("url") or "")
    if kind == "metric_result":
        parts = [
            canonical_metric_name(details.get("metric") or ""),
            canonicalize_name("dataset", details.get("dataset") or ""),
            canonicalize_name("component", details.get("model") or ""),
        ]
        return "::".join(part for part in parts if part)
    return ""


# ---------------------------------------------------------------------------
# Engine helpers
# ---------------------------------------------------------------------------


def evidence_by_id(document: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """Return an id -> evidence map for one validated source document."""
    result: Dict[str, Dict[str, Any]] = {}
    for item in document.get("evidence") or []:
        if isinstance(item, dict) and isinstance(item.get("id"), str):
            result[item["id"]] = item
    return result


def coverage_is_complete(coverage: Dict[str, Any]) -> bool:
    """True when every discovered item was processed, none failed, and nothing is uninspected."""
    return (
        coverage.get("items_failed") == 0
        and coverage.get("items_processed") == coverage.get("items_discovered")
        and not coverage.get("uninspected_scope")
    )


def has_existence_evidence(entity, evidence):
    """
    Check whether an entity has sufficient evidence to establish
    its existence in the source.

    Dependency declarations can establish dependency presence,
    but cannot establish implementation of a component or method.
    """
    entity_kind = entity.get("kind")

    allowed_kinds = (
        DEPENDENCY_EVIDENCE_KINDS
        if entity_kind == "dependency"
        else IMPLEMENTATION_EVIDENCE_KINDS
    )

    evidence_ids = entity.get("evidence_ids", [])

    for evidence_id in evidence_ids:
        evidence_item = evidence.get(evidence_id)

        if not evidence_item:
            continue

        if evidence_item.get("kind") in allowed_kinds:
            return True

    return False


def comparison_key(entity: Dict[str, Any]) -> Tuple[Any, Any, Any]:
    """Return the engine join key: (kind, canonical_key, scope).

    Scope is set for hyperparameters and is None for all other kinds.
    """
    kind = entity.get("kind") or ""
    key = entity.get("canonical_key") or ""
    scope = None
    if kind == "hyperparameter":
        scope = (entity.get("details") or {}).get("scope")
    return (kind, key, scope)


def group_by_comparison_key(
    entities: List[Dict[str, Any]]
) -> Dict[Tuple[Any, Any, Any], List[Dict[str, Any]]]:
    """Group entities by comparison_key. Duplicate keys stay as separate items."""
    groups: Dict[Tuple[Any, Any, Any], List[Dict[str, Any]]] = {}
    for entity in entities:
        groups.setdefault(comparison_key(entity), []).append(entity)
    return groups


# ---------------------------------------------------------------------------
# Validation primitives
# ---------------------------------------------------------------------------


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def _is_nonempty_str(value: Any) -> bool:
    return isinstance(value, str) and value.strip() != ""


def _is_str_or_none(value: Any) -> bool:
    return value is None or isinstance(value, str)


def _is_nonempty_str_or_none(value: Any) -> bool:
    return value is None or _is_nonempty_str(value)


def _value_matches_type(value: Any, value_type: str) -> bool:
    if value_type == "number":
        return _is_number(value)
    if value_type == "integer":
        return _is_int(value)
    if value_type == "string":
        return isinstance(value, str)
    if value_type == "boolean":
        return isinstance(value, bool)
    return False


def _check_string_list(
    value: Any, path: str, errors: List[str], unique: bool = False
) -> None:
    if not isinstance(value, list) or not all(_is_nonempty_str(item) for item in value):
        errors.append(f"{path}: must be an array of non-empty strings")
        return
    if unique and len(set(value)) != len(value):
        errors.append(f"{path}: must not contain duplicates")


def _check_unit(unit: Any, path: str, errors: List[str]) -> None:
    if unit is None:
        return
    if not isinstance(unit, str):
        errors.append(f"{path}: must be a string or null")
        return
    if not unit.strip():
        errors.append(f"{path}: must not be an empty string")
        return
    canonical = normalize_unit(unit)
    if unit != canonical:
        errors.append(f"{path}: use canonical unit '{canonical}'")


def _check_location(location: Any, path: str, errors: List[str]) -> None:
    if not isinstance(location, dict):
        errors.append(f"{path}: must be an object")
        return
    extra = set(location) - LOCATION_KEYS
    if extra:
        errors.append(f"{path}: unknown keys {sorted(extra)}")
    for key in ("file", "symbol", "section", "table", "figure"):
        if key in location and not _is_str_or_none(location[key]):
            errors.append(f"{path}.{key}: must be a string or null")
    if "page" in location:
        page = location["page"]
        if page is not None and (not _is_int(page) or page < 1):
            errors.append(f"{path}.page: must be an integer >= 1 or null")
    for key in ("line_start", "line_end"):
        if key in location:
            value = location[key]
            if value is not None and (not _is_int(value) or value < 1):
                errors.append(f"{path}.{key}: must be an integer >= 1 or null")
    if all(location.get(key) is None for key in LOCATOR_KEYS):
        errors.append(f"{path}: at least one location field must be non-null")
    if (
        _is_int(location.get("line_start"))
        and _is_int(location.get("line_end"))
        and location["line_end"] < location["line_start"]
    ):
        errors.append(f"{path}.line_end: must be >= line_start")
    for key in ("file", "symbol", "section", "table", "figure"):
        if location.get(key) == "":
            errors.append(f"{path}.{key}: must not be an empty string")
    if _is_nonempty_str(location.get("symbol")) and not _is_nonempty_str(
        location.get("file")
    ):
        errors.append(f"{path}.symbol: needs a non-null location.file")


def load_schema() -> Dict[str, Any]:
    """Return schema.json as a dict."""
    with SCHEMA_PATH.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def load_report_schema() -> Dict[str, Any]:
    """Return comparison_report.schema.json as a dict."""
    with REPORT_SCHEMA_PATH.open("r", encoding="utf-8") as handle:
        return json.load(handle)

def validate_against_json_schema(
    document: Any,
    schema_path: Path,
) -> List[str]:
    """
    Validate a JSON-compatible object against a JSON Schema file.
    """
    try:
        with schema_path.open("r", encoding="utf-8") as handle:
            schema = json.load(handle)

        validator_class = validator_for(schema)
        validator_class.check_schema(schema)

        validator = validator_class(schema)

        errors = []

        for error in validator.iter_errors(document):
            location = ".".join(
                str(part) for part in error.absolute_path
            ) or "<root>"

            errors.append(
                f"{schema_path.name} at {location}: {error.message}"
            )

        return errors

    except (OSError, json.JSONDecodeError, SchemaError) as exc:
        return [
            f"{schema_path.name}: cannot load or validate schema ({exc})"
        ]

# ---------------------------------------------------------------------------
# Source document validation
# ---------------------------------------------------------------------------


def _check_coverage(coverage: Any, errors: List[str]) -> None:
    path = "coverage"
    if not isinstance(coverage, dict):
        errors.append(f"{path}: must be an object")
        return
    extra = set(coverage) - COVERAGE_KEYS
    if extra:
        errors.append(f"{path}: unknown keys {sorted(extra)}")
    for key in COVERAGE_REQUIRED:
        if key not in coverage:
            errors.append(f"{path}: missing key '{key}'")
    if "unit" in coverage and coverage["unit"] not in COVERAGE_UNITS:
        errors.append(f"{path}.unit: must be one of {list(COVERAGE_UNITS)}")
    for key in ("items_discovered", "items_processed", "items_failed"):
        if key in coverage:
            value = coverage[key]
            if not _is_int(value) or value < 0:
                errors.append(f"{path}.{key}: must be an integer >= 0")
    counts = [
        coverage.get(key)
        for key in ("items_discovered", "items_processed", "items_failed")
    ]
    if all(_is_int(value) and value >= 0 for value in counts):
        if counts[1] + counts[2] > counts[0]:
            errors.append(
                f"{path}: items_processed + items_failed must not exceed items_discovered"
            )
    if "uninspected_scope" in coverage:
        _check_string_list(
            coverage["uninspected_scope"],
            f"{path}.uninspected_scope",
            errors,
            unique=True,
        )
    if "warnings" in coverage:
        _check_string_list(coverage["warnings"], f"{path}.warnings", errors)


def _check_normalization(normalization: Any, errors: List[str]) -> None:
    path = "normalization"
    if not isinstance(normalization, dict):
        errors.append(f"{path}: must be an object")
        return
    extra = set(normalization) - NORMALIZATION_KEYS
    if extra:
        errors.append(f"{path}: unknown keys {sorted(extra)}")
    for key in NORMALIZATION_REQUIRED:
        if key not in normalization:
            errors.append(f"{path}: missing key '{key}'")
    for key in ("llm_model", "normalized_at"):
        if key in normalization and not _is_nonempty_str_or_none(normalization[key]):
            errors.append(f"{path}.{key}: must be a non-empty string or null")
    normalized_at = normalization.get("normalized_at")
    if _is_nonempty_str(normalized_at) and not ISO_DATETIME.match(normalized_at):
        errors.append(f"{path}.normalized_at: must be an ISO 8601 date or date-time")
    if (
        "validation_status" in normalization
        and normalization["validation_status"] not in VALIDATION_STATUSES
    ):
        errors.append(
            f"{path}.validation_status: must be one of {list(VALIDATION_STATUSES)}"
        )
    if "warnings" in normalization:
        _check_string_list(normalization["warnings"], f"{path}.warnings", errors)


def _check_attributes(attributes: Any, path: str, errors: List[str]) -> None:
    if not isinstance(attributes, list):
        errors.append(f"{path}: must be an array")
        return
    for index, attribute in enumerate(attributes):
        item_path = f"{path}[{index}]"
        if not isinstance(attribute, dict):
            errors.append(f"{item_path}: must be an object")
            continue
        extra = set(attribute) - ATTRIBUTE_KEYS
        if extra:
            errors.append(f"{item_path}: unknown keys {sorted(extra)}")
        for key in ATTRIBUTE_REQUIRED:
            if key not in attribute:
                errors.append(f"{item_path}: missing key '{key}'")
        if "name" in attribute and not _is_nonempty_str(attribute["name"]):
            errors.append(f"{item_path}.name: must be a non-empty string")
        if "canonical_key" in attribute:
            if not _is_nonempty_str(attribute["canonical_key"]):
                errors.append(f"{item_path}.canonical_key: must be a non-empty string")
            elif _is_nonempty_str(attribute.get("name")):
                expected = normalize_name(attribute["name"])
                if attribute["canonical_key"] != expected:
                    errors.append(
                        f"{item_path}.canonical_key: expected '{expected}'"
                    )
        if "value_type" in attribute and attribute["value_type"] not in VALUE_TYPES:
            errors.append(
                f"{item_path}.value_type: must be one of {list(VALUE_TYPES)}"
            )
        elif "value" in attribute and "value_type" in attribute:
            if not _value_matches_type(attribute["value"], attribute["value_type"]):
                errors.append(
                    f"{item_path}.value: does not match value_type "
                    f"'{attribute['value_type']}'"
                )
        _check_unit(attribute.get("unit"), f"{item_path}.unit", errors)


def _check_hyperparameter_details(
    details: Dict[str, Any], path: str, errors: List[str]
) -> None:
    if "value_type" in details and details["value_type"] not in VALUE_TYPES:
        errors.append(
            f"{path}.details.value_type: must be one of {list(VALUE_TYPES)}"
        )
        return
    value_type = details.get("value_type")
    if "value" in details and value_type is not None:
        if not _value_matches_type(details["value"], value_type):
            errors.append(
                f"{path}.details.value: does not match value_type '{value_type}'"
            )
    comparator = details.get("comparator")
    if comparator is not None and comparator not in COMPARATORS:
        errors.append(
            f"{path}.details.comparator: must be one of {list(COMPARATORS)}"
        )
        comparator = None
    if "value_upper" in details:
        value_upper = details["value_upper"]
        if value_upper is not None and not _is_number(value_upper):
            errors.append(f"{path}.details.value_upper: must be a number or null")
    value_upper = details.get("value_upper")
    if comparator == "range":
        if value_type not in NUMERIC_VALUE_TYPES:
            errors.append(
                f"{path}.details.comparator: 'range' needs a numeric value_type"
            )
        if not _is_number(value_upper):
            errors.append(
                f"{path}.details.value_upper: must be a number when comparator is 'range'"
            )
        elif _is_number(details.get("value")) and value_upper < details["value"]:
            errors.append(f"{path}.details.value_upper: must be >= value")
    elif comparator is not None:
        if value_upper is not None:
            errors.append(
                f"{path}.details.value_upper: must be null unless comparator is 'range'"
            )
        if comparator in ("gte", "lte") and value_type not in NUMERIC_VALUE_TYPES:
            errors.append(
                f"{path}.details.comparator: '{comparator}' needs a numeric value_type"
            )
    if comparator in ("gte", "lte", "range") and value_type in ("string", "boolean"):
        errors.append(
            f"{path}.details.comparator: strings and booleans only support 'eq'"
        )
    if "scope" in details and details["scope"] not in SCOPES:
        errors.append(f"{path}.details.scope: must be one of {list(SCOPES)}")
    _check_unit(details.get("unit"), f"{path}.details.unit", errors)
    for key in ("symbol", "source_context"):
        if key in details and not _is_str_or_none(details[key]):
            errors.append(f"{path}.details.{key}: must be a string or null")


def _check_details(entity: Dict[str, Any], path: str, errors: List[str]) -> None:
    kind = entity.get("kind")
    details = entity.get("details")
    if not isinstance(details, dict):
        errors.append(f"{path}.details: must be an object")
        return
    allowed = DETAILS_KEYS[kind]
    extra = set(details) - allowed
    if extra:
        errors.append(f"{path}.details: unknown keys {sorted(extra)}")
    for key in DETAILS_REQUIRED[kind]:
        if key not in details:
            errors.append(f"{path}.details: missing key '{key}'")

    def small_enum(key: str, allowed_values: Any) -> None:
        if key in details and details[key] not in allowed_values:
            errors.append(
                f"{path}.details.{key}: must be one of {list(allowed_values)}"
            )

    if kind == "hyperparameter":
        _check_hyperparameter_details(details, path, errors)

    elif kind == "metric_result":
        if "metric" in details and not _is_nonempty_str(details["metric"]):
            errors.append(f"{path}.details.metric: must be a non-empty string")
        for key in ("dataset", "model", "split"):
            if key in details and not _is_str_or_none(details[key]):
                errors.append(f"{path}.details.{key}: must be a string or null")
        _check_unit(details.get("unit"), f"{path}.details.unit", errors)
        if "value" in details and not _is_number(details["value"]):
            errors.append(f"{path}.details.value: must be a JSON number")
        if "direction" in details and details["direction"] not in DIRECTIONS:
            errors.append(
                f"{path}.details.direction: must be 'higher_is_better', "
                "'lower_is_better' or null"
            )

    elif kind == "component":
        small_enum("role", ROLES)
        if "parent" in details and not _is_str_or_none(details["parent"]):
            errors.append(f"{path}.details.parent: must be a string or null")
        if "attributes" in details:
            _check_attributes(details["attributes"], f"{path}.details.attributes", errors)

    elif kind == "method":
        small_enum("category", METHOD_CATEGORIES)
        if "formula" in details and not _is_str_or_none(details["formula"]):
            errors.append(f"{path}.details.formula: must be a string or null")

    elif kind == "dataset":
        if "source" in details and not _is_str_or_none(details["source"]):
            errors.append(f"{path}.details.source: must be a string or null")
        if "attributes" in details:
            _check_attributes(details["attributes"], f"{path}.details.attributes", errors)

    elif kind == "dependency":
        if "package" in details and not _is_nonempty_str(details["package"]):
            errors.append(f"{path}.details.package: must be a non-empty string")
        if "version" in details and not _is_str_or_none(details["version"]):
            errors.append(f"{path}.details.version: must be a string or null")
        small_enum("ecosystem", ECOSYSTEMS)
        small_enum("requirement_type", REQUIREMENT_TYPES)

    elif kind == "link":
        small_enum("link_type", LINK_TYPES)
        if "url" in details:
            if not _is_nonempty_str(details["url"]):
                errors.append(f"{path}.details.url: must be a non-empty string")
            else:
                parts = urlsplit(details["url"])
                if not parts.scheme or not parts.netloc:
                    errors.append(
                        f"{path}.details.url: must be an absolute URL with scheme and host"
                    )


def validate_document(document: Any) -> List[str]:
    """Validate one source output. Returns a list of error strings (empty = valid)."""
    errors: List[str] = []
    if not isinstance(document, dict):
        return ["document: must be a JSON object"]

    extra = set(document) - TOP_LEVEL_KEYS
    if extra:
        errors.append(f"document: unknown keys {sorted(extra)}")
    for key in TOP_LEVEL_REQUIRED:
        if key not in document:
            errors.append(f"document: missing key '{key}'")

    if document.get("schema_version") != SCHEMA_VERSION:
        errors.append(f"schema_version: must be '{SCHEMA_VERSION}'")

    if "notes" in document:
        notes = document["notes"]
        if notes is not None and (not isinstance(notes, str) or len(notes) > 2000):
            errors.append("notes: must be a string of at most 2000 characters or null")

    # -- source ------------------------------------------------------------
    source = document.get("source")
    source_type = None
    if not isinstance(source, dict):
        errors.append("source: must be an object")
    else:
        extra = set(source) - SOURCE_KEYS
        if extra:
            errors.append(f"source: unknown keys {sorted(extra)}")
        for key in ("source_type", "id", "parser", "source_files"):
            if key not in source:
                errors.append(f"source: missing key '{key}'")
        source_type = source.get("source_type")
        if source_type not in SOURCE_TYPES:
            errors.append(
                f"source.source_type: must be one of {list(SOURCE_TYPES)}"
            )
        if not _is_nonempty_str(source.get("id")):
            errors.append("source.id: must be a non-empty string")
        for key in ("title", "url", "commit_hash", "extraction_date"):
            if key in source and not _is_str_or_none(source[key]):
                errors.append(f"source.{key}: must be a string or null")
        parser = source.get("parser")
        if not isinstance(parser, dict):
            errors.append("source.parser: must be an object")
        else:
            extra = set(parser) - {"name", "version"}
            if extra:
                errors.append(f"source.parser: unknown keys {sorted(extra)}")
            if not _is_nonempty_str(parser.get("name")):
                errors.append("source.parser.name: must be a non-empty string")
            if "version" in parser and not _is_str_or_none(parser["version"]):
                errors.append("source.parser.version: must be a string or null")
        files = source.get("source_files")
        if (
            not isinstance(files, list)
            or not files
            or not all(_is_nonempty_str(item) for item in files)
        ):
            errors.append(
                "source.source_files: must be a non-empty array of non-empty strings"
            )

    # -- coverage ----------------------------------------------------------
    if "coverage" in document:
        _check_coverage(document["coverage"], errors)

    # -- normalization -----------------------------------------------------
    if "normalization" in document:
        _check_normalization(document["normalization"], errors)

    # -- evidence ----------------------------------------------------------
    evidence = document.get("evidence")
    evidence_ids = set()
    if not isinstance(evidence, list) or not evidence:
        errors.append("evidence: must be a non-empty array")
    else:
        for index, item in enumerate(evidence):
            path = f"evidence[{index}]"
            if not isinstance(item, dict):
                errors.append(f"{path}: must be an object")
                continue
            extra = set(item) - EVIDENCE_KEYS
            if extra:
                errors.append(f"{path}: unknown keys {sorted(extra)}")
            for key in EVIDENCE_KEYS:
                if key not in item:
                    errors.append(f"{path}: missing key '{key}'")
            evidence_id = item.get("id")
            if not _is_nonempty_str(evidence_id):
                errors.append(f"{path}.id: must be a non-empty string")
            elif evidence_id in evidence_ids:
                errors.append(f"{path}.id: duplicate id '{evidence_id}'")
            else:
                evidence_ids.add(evidence_id)
            if item.get("kind") not in EVIDENCE_KINDS:
                errors.append(
                    f"{path}.kind: must be one of {list(EVIDENCE_KINDS)}"
                )
            excerpt = item.get("excerpt")
            if not _is_nonempty_str(excerpt) or len(excerpt) > 4000:
                errors.append(
                    f"{path}.excerpt: must be a non-empty string of at most 4000 characters"
                )
            if "location" in item:
                _check_location(item["location"], f"{path}.location", errors)

    # -- entities ----------------------------------------------------------
    entities = document.get("entities")
    entity_ids = set()
    if not isinstance(entities, list):
        errors.append("entities: must be an array")
    else:
        for index, entity in enumerate(entities):
            path = f"entities[{index}]"
            if not isinstance(entity, dict):
                errors.append(f"{path}: must be an object")
                continue
            extra = set(entity) - ENTITY_BASE_KEYS
            if extra:
                errors.append(f"{path}: unknown keys {sorted(extra)}")
            for key in ENTITY_REQUIRED:
                if key not in entity:
                    errors.append(f"{path}: missing key '{key}'")
            entity_id = entity.get("id")
            if not _is_nonempty_str(entity_id):
                errors.append(f"{path}.id: must be a non-empty string")
            elif entity_id in entity_ids:
                errors.append(f"{path}.id: duplicate id '{entity_id}'")
            else:
                entity_ids.add(entity_id)
            kind = entity.get("kind")
            if kind not in ENTITY_KINDS:
                errors.append(
                    f"{path}.kind: must be one of {list(ENTITY_KINDS)}"
                )
                continue
            if not _is_nonempty_str(entity.get("name")):
                errors.append(f"{path}.name: must be a non-empty string")
            if "aliases" in entity:
                aliases = entity["aliases"]
                if (
                    not isinstance(aliases, list)
                    or not all(_is_nonempty_str(alias) for alias in aliases)
                    or len(set(aliases)) != len(aliases)
                ):
                    errors.append(
                        f"{path}.aliases: must be an array of unique non-empty strings"
                    )
            if "description" in entity and not _is_str_or_none(entity["description"]):
                errors.append(f"{path}.description: must be a string or null")
            if "confidence" in entity:
                confidence = entity["confidence"]
                if not _is_number(confidence) or not 0 <= confidence <= 1:
                    errors.append(
                        f"{path}.confidence: must be a number between 0 and 1"
                    )
            if (
                "extraction_mode" in entity
                and entity["extraction_mode"] not in EXTRACTION_MODES
            ):
                errors.append(
                    f"{path}.extraction_mode: must be one of {list(EXTRACTION_MODES)}"
                )
            if "modality" in entity and entity["modality"] not in MODALITIES:
                errors.append(
                    f"{path}.modality: must be 'asserted', 'hedged' or null"
                )
            elif source_type == "code" and entity.get("modality") is not None:
                errors.append(f"{path}.modality: code entities must use null")
            refs = entity.get("evidence_ids")
            if (
                not isinstance(refs, list)
                or not refs
                or not all(_is_nonempty_str(ref) for ref in refs)
                or len(set(refs)) != len(refs)
            ):
                errors.append(
                    f"{path}.evidence_ids: must be a non-empty array of unique strings"
                )
            else:
                for ref in refs:
                    if ref not in evidence_ids:
                        errors.append(
                            f"{path}.evidence_ids: unknown evidence id '{ref}'"
                        )
            canonical_key = entity.get("canonical_key")
            if not _is_nonempty_str(canonical_key):
                errors.append(f"{path}.canonical_key: must be a non-empty string")
            _check_details(entity, path, errors)
            if isinstance(entity.get("details"), dict) and isinstance(kind, str):
                expected_key = canonical_key_for_entity(entity)
                if expected_key and canonical_key != expected_key:
                    errors.append(
                        f"{path}.canonical_key: expected '{expected_key}'"
                    )
    errors.extend(
        validate_against_json_schema(document, SCHEMA_PATH)
    )   
    return errors


# ---------------------------------------------------------------------------
# Comparison report validation
# ---------------------------------------------------------------------------


def _check_report_input(obj: Any, path: str, errors: List[str]) -> None:
    if not isinstance(obj, dict):
        errors.append(f"{path}: must be an object")
        return
    extra = set(obj) - REPORT_INPUT_KEYS
    if extra:
        errors.append(f"{path}: unknown keys {sorted(extra)}")
    for key in REPORT_INPUT_REQUIRED:
        if key not in obj:
            errors.append(f"{path}: missing key '{key}'")
    if "document_id" in obj and not _is_nonempty_str(obj["document_id"]):
        errors.append(f"{path}.document_id: must be a non-empty string")
    if "source_files" in obj:
        _check_string_list(obj["source_files"], f"{path}.source_files", errors)
    if "commit_hash" in obj and not _is_nonempty_str_or_none(obj["commit_hash"]):
        errors.append(f"{path}.commit_hash: must be a non-empty string or null")
    if "coverage_complete" in obj and not isinstance(obj["coverage_complete"], bool):
        errors.append(f"{path}.coverage_complete: must be a boolean")


def _check_report_side(side: Any, path: str, errors: List[str]) -> None:
    if side is None:
        return
    if not isinstance(side, dict):
        errors.append(f"{path}: must be an object or null")
        return
    extra = set(side) - REPORT_SIDE_KEYS
    if extra:
        errors.append(f"{path}: unknown keys {sorted(extra)}")
    for key in REPORT_SIDE_REQUIRED:
        if key not in side:
            errors.append(f"{path}: missing key '{key}'")
    if "entity_ids" in side:
        ids = side["entity_ids"]
        if (
            not isinstance(ids, list)
            or not ids
            or not all(_is_nonempty_str(item) for item in ids)
            or len(set(ids)) != len(ids)
        ):
            errors.append(
                f"{path}.entity_ids: must be a non-empty array of unique strings"
            )
    if "name" in side and not _is_nonempty_str(side["name"]):
        errors.append(f"{path}.name: must be a non-empty string")
    if "display" in side and not _is_nonempty_str_or_none(side["display"]):
        errors.append(f"{path}.display: must be a non-empty string or null")
    if "value" in side:
        value = side["value"]
        if value is not None and not (
            isinstance(value, str) or isinstance(value, bool) or _is_number(value)
        ):
            errors.append(f"{path}.value: must be a number, string, boolean or null")
    _check_unit(side.get("unit"), f"{path}.unit", errors)
    if "source_refs" in side:
        refs = side["source_refs"]
        if (
            not isinstance(refs, list)
            or not refs
            or not all(_is_nonempty_str(ref) for ref in refs)
            or len(set(refs)) != len(refs)
        ):
            errors.append(
                f"{path}.source_refs: must be a non-empty array of unique strings"
            )


def _check_report_key(key: Any, path: str, errors: List[str]) -> None:
    if not isinstance(key, dict):
        errors.append(f"{path}: must be an object")
        return
    extra = set(key) - REPORT_KEY_KEYS
    if extra:
        errors.append(f"{path}: unknown keys {sorted(extra)}")
    for name in REPORT_KEY_REQUIRED:
        if name not in key:
            errors.append(f"{path}: missing key '{name}'")
    kind = key.get("kind")
    if kind not in ENTITY_KINDS:
        errors.append(f"{path}.kind: must be one of {list(ENTITY_KINDS)}")
    if "canonical_key" in key and not _is_nonempty_str(key["canonical_key"]):
        errors.append(f"{path}.canonical_key: must be a non-empty string")
    scope = key.get("scope")
    if "scope" in key and scope is not None and scope not in SCOPES:
        errors.append(f"{path}.scope: must be one of {list(SCOPES)} or null")
    if kind == "hyperparameter":
        if scope is None:
            errors.append(f"{path}.scope: must be set for hyperparameters")
    elif "scope" in key and scope is not None:
        errors.append(f"{path}.scope: must be null unless kind is hyperparameter")


def _check_snapshot(
    snapshot: Any, path: str, errors: List[str], seen: set
) -> None:
    if not isinstance(snapshot, dict):
        errors.append(f"{path}: must be an object")
        return
    extra = set(snapshot) - REPORT_SNAPSHOT_KEYS
    if extra:
        errors.append(f"{path}: unknown keys {sorted(extra)}")
    for key in REPORT_SNAPSHOT_REQUIRED:
        if key not in snapshot:
            errors.append(f"{path}: missing key '{key}'")
    side = snapshot.get("side")
    if side not in ("paper", "code"):
        errors.append(f"{path}.side: must be 'paper' or 'code'")
    evidence_id = snapshot.get("evidence_id")
    if not _is_nonempty_str(evidence_id):
        errors.append(f"{path}.evidence_id: must be a non-empty string")
    elif side in ("paper", "code"):
        token = (side, evidence_id)
        if token in seen:
            errors.append(
                f"{path}.evidence_id: duplicate snapshot for {side} evidence '{evidence_id}'"
            )
        else:
            seen.add(token)
    if snapshot.get("kind") not in EVIDENCE_KINDS:
        errors.append(f"{path}.kind: must be one of {list(EVIDENCE_KINDS)}")
    if "location" in snapshot:
        _check_location(snapshot["location"], f"{path}.location", errors)
    excerpt = snapshot.get("excerpt")
    if not _is_nonempty_str(excerpt) or len(excerpt) > 4000:
        errors.append(
            f"{path}.excerpt: must be a non-empty string of at most 4000 characters"
        )


def _check_finding(
    finding: Any,
    path: str,
    seen_ids: set,
    counts: Dict[str, int],
    paper_complete: bool,
    code_complete: bool,
    errors: List[str],
) -> None:
    if not isinstance(finding, dict):
        errors.append(f"{path}: must be an object")
        return
    extra = set(finding) - REPORT_FINDING_KEYS
    if extra:
        errors.append(f"{path}: unknown keys {sorted(extra)}")
    for key in REPORT_FINDING_REQUIRED:
        if key not in finding:
            errors.append(f"{path}: missing key '{key}'")
    finding_id = finding.get("id")
    if not _is_nonempty_str(finding_id):
        errors.append(f"{path}.id: must be a non-empty string")
    elif finding_id in seen_ids:
        errors.append(f"{path}.id: duplicate id '{finding_id}'")
    else:
        seen_ids.add(finding_id)
    category = finding.get("category")
    if "category" in finding and category not in REPORT_CATEGORIES:
        errors.append(f"{path}.category: must be one of {list(REPORT_CATEGORIES)}")
    status = finding.get("status")
    status_ok = status in REPORT_STATUSES
    if "status" in finding and not status_ok:
        errors.append(f"{path}.status: must be one of {list(REPORT_STATUSES)}")
    if "severity" in finding and finding["severity"] not in REPORT_SEVERITIES:
        errors.append(f"{path}.severity: must be one of {list(REPORT_SEVERITIES)}")
    if "confidence" in finding:
        confidence = finding["confidence"]
        if not _is_number(confidence) or not 0 <= confidence <= 1:
            errors.append(f"{path}.confidence: must be a number between 0 and 1")
    if "key" in finding:
        _check_report_key(finding["key"], f"{path}.key", errors)
    for name in ("title", "explanation"):
        if name in finding and not _is_nonempty_str(finding[name]):
            errors.append(f"{path}.{name}: must be a non-empty string")

    paper_side = finding.get("paper")
    code_side = finding.get("code")
    if "paper" in finding:
        _check_report_side(paper_side, f"{path}.paper", errors)
    if "code" in finding:
        _check_report_side(code_side, f"{path}.code", errors)

    if "paper" in finding and "code" in finding:
        if paper_side is None and code_side is None:
            errors.append(
                f"{path}: at least one of paper or code must be an object"
            )
        if status_ok:
            if status == "MISSING_IN_CODE":
                if paper_side is None or code_side is not None:
                    errors.append(
                        f"{path}: status MISSING_IN_CODE needs a paper side and a null code side"
                    )
                if not code_complete:
                    errors.append(
                        f"{path}: status MISSING_IN_CODE needs code.coverage_complete = true"
                    )
            elif status == "MISSING_IN_PAPER":
                if code_side is None or paper_side is not None:
                    errors.append(
                        f"{path}: status MISSING_IN_PAPER needs a code side and a null paper side"
                    )
                if not paper_complete:
                    errors.append(
                        f"{path}: status MISSING_IN_PAPER needs paper.coverage_complete = true"
                    )
            elif status in BOTH_SIDED_STATUSES:
                if paper_side is None or code_side is None:
                    errors.append(
                        f"{path}: status {status} needs both a paper side and a code side"
                    )

    evidence = finding.get("evidence")
    if "evidence" in finding:
        if not isinstance(evidence, list):
            errors.append(f"{path}.evidence: must be an array")
        else:
            seen_snapshots: set = set()
            for index, snapshot in enumerate(evidence):
                _check_snapshot(
                    snapshot,
                    f"{path}.evidence[{index}]",
                    errors,
                    seen_snapshots,
                )
            for side_name, side_obj in (("paper", paper_side), ("code", code_side)):
                if isinstance(side_obj, dict):
                    for ref in side_obj.get("source_refs") or []:
                        if (
                            _is_nonempty_str(ref)
                            and (side_name, ref) not in seen_snapshots
                        ):
                            errors.append(
                                f"{path}.evidence: missing snapshot for {side_name} evidence '{ref}'"
                            )
                elif side_obj is None:
                    for index, snapshot in enumerate(evidence):
                        if isinstance(snapshot, dict) and snapshot.get("side") == side_name:
                            errors.append(
                                f"{path}.evidence[{index}].side: no evidence for the absent {side_name} side"
                            )
    if "coverage_note" in finding:
        note = finding["coverage_note"]
        if not _is_nonempty_str_or_none(note):
            errors.append(
                f"{path}.coverage_note: must be a non-empty string or null"
            )
    if status_ok:
        counts[status] += 1


def _check_report_summary(
    summary: Any,
    counts: Dict[str, int],
    total: Any,
    errors: List[str],
) -> None:
    path = "summary"
    if not isinstance(summary, dict):
        errors.append(f"{path}: must be an object")
        return
    extra = set(summary) - set(SUMMARY_KEYS)
    if extra:
        errors.append(f"{path}: unknown keys {sorted(extra)}")
    for key in SUMMARY_KEYS:
        if key not in summary:
            errors.append(f"{path}: missing key '{key}'")
        else:
            value = summary[key]
            if not _is_int(value) or value < 0:
                errors.append(f"{path}.{key}: must be an integer >= 0")
    if _is_int(total) and _is_int(summary.get("total_findings")):
        if summary["total_findings"] != total:
            errors.append(
                f"{path}.total_findings: must equal the number of findings ({total})"
            )
    for field, status in SUMMARY_STATUS_FIELDS:
        value = summary.get(field)
        if _is_int(value) and value >= 0 and value != counts[status]:
            errors.append(
                f"{path}.{field}: must equal the number of {status} findings ({counts[status]})"
            )


def validate_report(report: Any) -> List[str]:
    """Validate one comparison report. Returns a list of error strings (empty = valid)."""
    errors: List[str] = []
    if not isinstance(report, dict):
        return ["report: must be a JSON object"]

    extra = set(report) - REPORT_TOP_LEVEL_KEYS
    if extra:
        errors.append(f"report: unknown keys {sorted(extra)}")
    for key in REPORT_TOP_LEVEL_REQUIRED:
        if key not in report:
            errors.append(f"report: missing key '{key}'")
    if report.get("schema_version") != SCHEMA_VERSION:
        errors.append(f"schema_version: must be '{SCHEMA_VERSION}'")
    if "comparison_id" in report and not _is_nonempty_str(report["comparison_id"]):
        errors.append("comparison_id: must be a non-empty string")
    if "generated_at" in report:
        generated_at = report["generated_at"]
        if not _is_nonempty_str_or_none(generated_at):
            errors.append("generated_at: must be a non-empty string or null")
        elif _is_nonempty_str(generated_at) and not ISO_DATETIME.match(generated_at):
            errors.append("generated_at: must be an ISO 8601 date or date-time")
    if "engine_version" in report and not _is_nonempty_str_or_none(
        report["engine_version"]
    ):
        errors.append("engine_version: must be a non-empty string or null")
    if "notes" in report:
        notes = report["notes"]
        if notes is not None and (not isinstance(notes, str) or len(notes) > 2000):
            errors.append("notes: must be a string of at most 2000 characters or null")

    paper_complete = False
    code_complete = False
    if "paper" in report:
        inputs = report["paper"]
        _check_report_input(inputs, "paper", errors)
        if isinstance(inputs, dict) and isinstance(inputs.get("coverage_complete"), bool):
            paper_complete = inputs["coverage_complete"]
    if "code" in report:
        inputs = report["code"]
        _check_report_input(inputs, "code", errors)
        if isinstance(inputs, dict) and isinstance(inputs.get("coverage_complete"), bool):
            code_complete = inputs["coverage_complete"]

    counts = {status: 0 for status in REPORT_STATUSES}
    findings = report.get("findings")
    total = None
    if "findings" in report:
        if not isinstance(findings, list):
            errors.append("findings: must be an array")
        else:
            total = len(findings)
            seen_ids: set = set()
            for index, finding in enumerate(findings):
                _check_finding(
                    finding,
                    f"findings[{index}]",
                    seen_ids,
                    counts,
                    paper_complete,
                    code_complete,
                    errors,
                )
    if "summary" in report:
        _check_report_summary(report["summary"], counts, total, errors)

    errors.extend(
        validate_against_json_schema(report, REPORT_SCHEMA_PATH)
    )
    return errors


def is_report_document(document: Any) -> bool:
    """True when a loaded JSON object looks like a comparison report, not a source document."""
    if not isinstance(document, dict):
        return False
    if "entities" in document or "source" in document:
        return False
    return any(key in document for key in ("findings", "comparison_id", "summary"))


def validate_file(path: str) -> List[str]:
    """Load a JSON file, validate it as a source document or report, and return errors."""
    try:
        with open(path, "r", encoding="utf-8") as handle:
            document = json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        return [f"{path}: cannot read JSON ({exc})"]
    if is_report_document(document):
        return validate_report(document)
    return validate_document(document)


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate structured paper/code outputs and comparison reports."
    )
    parser.add_argument("files", nargs="+", help="JSON files to validate")
    args = parser.parse_args(argv)
    failed = False
    for path in args.files:
        errors = validate_file(path)
        if errors:
            failed = True
            print(f"INVALID {path}")
            for error in errors:
                print(f"  - {error}")
        else:
            print(f"OK {path}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
