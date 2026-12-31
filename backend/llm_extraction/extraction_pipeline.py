from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sys
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple, Union
from urllib.parse import urlsplit

from backend.common_format import common_format as cf
from backend.llm_extraction.code_extractor import extract_code
from backend.llm_extraction.groq_client import GroqClient
from backend.llm_extraction.paper_extractor import extract_paper

DEFAULT_OUTPUT_DIR = Path(__file__).resolve().parents[1] / "data" / "llm_extracted"
DEFAULT_CHECKPOINT_DIR = DEFAULT_OUTPUT_DIR / "checkpoints"

PAPER_ALLOWED_EVIDENCE_KINDS = {
    "abstract",
    "section",
    "paragraph",
    "table",
    "figure",
    "formula",
    "footnote",
    "references",
    "front_matter",
}
CODE_ALLOWED_EVIDENCE_KINDS = {
    "file",
    "function",
    "class",
    "docstring",
    "config",
    "readme",
    "script",
    "dependency_file",
}


_UNICODE_PUNCT_TRANSLATION = str.maketrans({
    "\u2212": "-",
    "\u2010": "-",
    "\u2011": "-",
    "\u2012": "-",
    "\u2013": "-",
    "\u2014": "-",
    "\u2018": "'",
    "\u2019": "'",
    "\u201c": '"',
    "\u201d": '"',
    "\u00a0": " ",
})


def _normalize_for_match(text: str) -> str:
    folded = unicodedata.normalize("NFKC", text or "").translate(_UNICODE_PUNCT_TRANSLATION)
    return re.sub(r"\s+", " ", folded.strip()).lower()


def _normalize_table_text(text: str) -> str:
    base = _normalize_for_match(text)
    return re.sub(r"\s+", " ", base.replace("|", " ")).strip()


def _stable_id(prefix: str, payload: str) -> str:
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:12]
    return f"{prefix}_{digest}"


def _contains_whole_tokens(needle: str, haystack: str, numeric_strict: bool = False) -> bool:
    if not needle or not haystack:
        return False
    escaped = re.escape(needle)
    left_is_word = needle[0].isalnum() or needle[0] == "_"
    right_is_word = needle[-1].isalnum() or needle[-1] == "_"
    if numeric_strict:
        left_bound = r"(?<![\w.])" if left_is_word else ""
        right_bound = r"(?![\w.])" if right_is_word else ""
    else:
        left_bound = r"(?<!\w)" if left_is_word else ""
        right_bound = r"(?!\w)" if right_is_word else ""
    return re.search(f"{left_bound}{escaped}{right_bound}", haystack) is not None


def _numeric_surface_forms(value: float | int) -> List[str]:
    forms: List[str] = []
    if isinstance(value, int) and not isinstance(value, bool):
        forms.append(str(value))
        return forms

    fval = float(value)
    forms.append(str(fval))
    if fval.is_integer():
        forms.append(str(int(fval)))
    # Include compact and scientific-notation representations (e.g. 0.001 <-> 1e-3 / 1e-03).
    formatted_g = f"{fval:g}"
    if formatted_g not in forms:
        forms.append(formatted_g)
    sci = f"{fval:.0e}".lower()
    if sci not in forms:
        forms.append(sci)
    sci_compact = re.sub(r"e([+-])0+(\d+)", r"e\1\2", sci)
    if sci_compact not in forms:
        forms.append(sci_compact)
    return forms


def _value_appears_in_excerpt(
    kind: str,
    details: Dict[str, Any],
    excerpt: str,
) -> bool:
    norm_excerpt = _normalize_for_match(excerpt)
    if not norm_excerpt:
        return False

    if kind in {"hyperparameter", "metric_result"}:
        val = details.get("value")
        if isinstance(val, bool):
            candidates = ["true", "1", "yes"] if val else ["false", "0", "no"]
            return any(_contains_whole_tokens(c, norm_excerpt) for c in candidates)
        if isinstance(val, (int, float)):
            forms = _numeric_surface_forms(val)
            matched_val = any(
                _contains_whole_tokens(_normalize_for_match(f), norm_excerpt, numeric_strict=True)
                for f in forms
            )
            if not matched_val:
                return False
            if kind == "hyperparameter" and details.get("comparator") == "range":
                upper = details.get("value_upper")
                if isinstance(upper, (int, float)):
                    upper_forms = _numeric_surface_forms(upper)
                    return any(
                        _contains_whole_tokens(_normalize_for_match(f), norm_excerpt, numeric_strict=True)
                        for f in upper_forms
                    )
            return True
        if isinstance(val, str):
            norm_val = _normalize_for_match(val)
            if not norm_val:
                return False
            return _contains_whole_tokens(norm_val, norm_excerpt)
        return False

    if kind == "dependency":
        pkg = _normalize_for_match(details.get("package") or "")
        return bool(pkg) and _contains_whole_tokens(pkg, norm_excerpt)

    if kind == "link":
        raw_url = details.get("url") or ""
        url = cf.canonical_url(raw_url) if isinstance(raw_url, str) else ""
        norm_url = _normalize_for_match(url)
        if norm_url and norm_url in norm_excerpt:
            return True
        raw_norm_url = _normalize_for_match(raw_url)
        return bool(raw_norm_url) and raw_norm_url in norm_excerpt

    return True


def verify_evidence_excerpt(
    excerpt: str,
    chunk_text: str,
    full_corpus_texts: Optional[List[str]] = None,
) -> Tuple[bool, str]:
    del full_corpus_texts  # Corpus-wide fallback disabled to prevent cross-chunk false positives.
    if not isinstance(excerpt, str) or not excerpt.strip():
        return False, "empty_excerpt"

    needle = _normalize_for_match(excerpt)
    if len(needle) < 2:
        return False, "excerpt_too_short"

    haystack = _normalize_for_match(chunk_text)
    is_numeric = bool(re.fullmatch(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?", needle))
    if _contains_whole_tokens(needle, haystack, numeric_strict=is_numeric):
        return True, "chunk"

    if "|" in chunk_text or "|" in excerpt:
        table_needle = _normalize_table_text(excerpt)
        table_haystack = _normalize_table_text(chunk_text)
        if len(table_needle) >= 2 and _contains_whole_tokens(
            table_needle, table_haystack, numeric_strict=is_numeric
        ):
            return True, "chunk_table"

    return False, "not_found"


def _coerce_value(raw_value: Any, declared_type: Optional[str]) -> Tuple[Any, Optional[str], bool]:
    if isinstance(raw_value, bool):
        return raw_value, "boolean", False

    if isinstance(raw_value, int):
        if declared_type == "number":
            return raw_value, "number", False
        return raw_value, "integer", False

    if isinstance(raw_value, float):
        if not math.isfinite(raw_value):
            return None, None, False
        if declared_type == "integer" and raw_value.is_integer():
            return int(raw_value), "integer", True
        return raw_value, "number", False

    if isinstance(raw_value, str):
        stripped = raw_value.strip()
        if declared_type == "boolean":
            lower = stripped.lower()
            if lower == "true":
                return True, "boolean", True
            if lower == "false":
                return False, "boolean", True
            return None, None, False

        if declared_type in {"integer", "number"}:
            try:
                num = float(stripped)
                if not math.isfinite(num):
                    return None, None, False
                if declared_type == "integer" and num.is_integer():
                    return int(num), "integer", True
                if declared_type == "number":
                    return (int(num) if num.is_integer() and "." not in stripped and "e" not in stripped.lower() else num), "number", True
            except ValueError:
                return None, None, False

        if declared_type == "string" or declared_type is None:
            return raw_value, "string", False

    return None, None, False


def _normalize_attributes(raw_attrs: Any) -> List[Dict[str, Any]]:
    if not isinstance(raw_attrs, list):
        return []
    normalized: List[Dict[str, Any]] = []
    for attr in raw_attrs:
        if not isinstance(attr, dict):
            continue
        name = attr.get("name")
        if not isinstance(name, str) or not name.strip():
            continue
        value, value_type, _ = _coerce_value(attr.get("value"), attr.get("value_type"))
        if value_type is None:
            continue
        entry: Dict[str, Any] = {
            "name": name.strip(),
            "canonical_key": cf.normalize_name(name),
            "value": value,
            "value_type": value_type,
        }
        unit = attr.get("unit")
        if isinstance(unit, str) and unit.strip():
            entry["unit"] = cf.normalize_unit(unit)
        else:
            entry["unit"] = None
        normalized.append(entry)
    return normalized


def _normalize_details(kind: str, raw_details: Any) -> Tuple[Optional[Dict[str, Any]], bool, Optional[str]]:
    if not isinstance(raw_details, dict):
        return None, False, "details must be an object"

    inferred = False

    if kind == "hyperparameter":
        value, value_type, coerced = _coerce_value(raw_details.get("value"), raw_details.get("value_type"))
        if value_type is None:
            return None, False, "invalid hyperparameter value/value_type"
        inferred = inferred or coerced

        comparator = raw_details.get("comparator") or "eq"
        if comparator not in cf.COMPARATORS:
            comparator = "eq"
        value_upper = raw_details.get("value_upper")
        if comparator == "range":
            if value_type not in cf.NUMERIC_VALUE_TYPES:
                comparator = "eq"
                value_upper = None
            else:
                upper_val, upper_type, _ = _coerce_value(value_upper, "number")
                if upper_type not in cf.NUMERIC_VALUE_TYPES or upper_val < value:
                    return None, False, "invalid range comparator bounds"
                value_upper = upper_val
        else:
            value_upper = None
            if comparator in {"gte", "lte"} and value_type not in cf.NUMERIC_VALUE_TYPES:
                comparator = "eq"

        scope = raw_details.get("scope") or "other"
        if scope not in cf.SCOPES:
            scope = "other"

        unit_raw = raw_details.get("unit")
        unit = cf.normalize_unit(unit_raw) if isinstance(unit_raw, str) and unit_raw.strip() else None

        details: Dict[str, Any] = {
            "value": value,
            "value_type": value_type,
            "unit": unit,
            "comparator": comparator,
            "value_upper": value_upper,
            "scope": scope,
            "symbol": raw_details.get("symbol") if isinstance(raw_details.get("symbol"), str) else None,
            "source_context": (
                raw_details.get("source_context")
                if isinstance(raw_details.get("source_context"), str)
                else None
            ),
        }
        return details, inferred, None

    if kind == "metric_result":
        metric = raw_details.get("metric")
        if not isinstance(metric, str) or not metric.strip():
            return None, False, "metric_result requires non-empty metric"
        value, value_type, coerced = _coerce_value(raw_details.get("value"), "number")
        if value_type not in cf.NUMERIC_VALUE_TYPES:
            return None, False, "metric_result value must be numeric"
        inferred = inferred or coerced

        unit_raw = raw_details.get("unit")
        unit = cf.normalize_unit(unit_raw) if isinstance(unit_raw, str) and unit_raw.strip() else None
        direction = raw_details.get("direction")
        if direction not in cf.DIRECTIONS:
            direction = None
        dataset = raw_details.get("dataset")
        model = raw_details.get("model")
        split = raw_details.get("split")

        return {
            "metric": metric.strip(),
            "dataset": dataset.strip() if isinstance(dataset, str) and dataset.strip() else None,
            "model": model.strip() if isinstance(model, str) and model.strip() else None,
            "value": value,
            "unit": unit,
            "split": split.strip() if isinstance(split, str) and split.strip() else None,
            "direction": direction,
        }, inferred, None

    if kind == "component":
        role = raw_details.get("role") or "other"
        if role not in cf.ROLES:
            role = "other"
        parent = raw_details.get("parent")
        return {
            "role": role,
            "parent": parent.strip() if isinstance(parent, str) and parent.strip() else None,
            "attributes": _normalize_attributes(raw_details.get("attributes")),
        }, inferred, None

    if kind == "method":
        category = raw_details.get("category") or "other"
        if category not in cf.METHOD_CATEGORIES:
            category = "other"
        formula = raw_details.get("formula")
        return {
            "category": category,
            "formula": formula.strip() if isinstance(formula, str) and formula.strip() else None,
        }, inferred, None

    if kind == "dataset":
        source = raw_details.get("source")
        return {
            "source": source.strip() if isinstance(source, str) and source.strip() else None,
            "attributes": _normalize_attributes(raw_details.get("attributes")),
        }, inferred, None

    if kind == "dependency":
        package = raw_details.get("package")
        if not isinstance(package, str) or not package.strip():
            return None, False, "dependency requires non-empty package"
        version = raw_details.get("version")
        ecosystem = raw_details.get("ecosystem")
        if ecosystem not in cf.ECOSYSTEMS:
            ecosystem = None
        req_type = raw_details.get("requirement_type")
        if req_type not in cf.REQUIREMENT_TYPES:
            req_type = None
        return {
            "package": package.strip(),
            "version": version.strip() if isinstance(version, str) and version.strip() else None,
            "ecosystem": ecosystem,
            "requirement_type": req_type,
        }, inferred, None

    if kind == "link":
        url = raw_details.get("url")
        if not isinstance(url, str) or not url.strip():
            return None, False, "link requires absolute url"
        parsed = urlsplit(url.strip())
        if not parsed.scheme or not parsed.netloc:
            return None, False, "link url must be absolute with scheme and host"
        link_type = raw_details.get("link_type") or "other"
        if link_type not in cf.LINK_TYPES:
            link_type = "other"
        return {
            "url": url.strip(),
            "link_type": link_type,
        }, inferred, None

    return None, False, f"unsupported entity kind: {kind}"


def _build_ground_location(raw_location: Dict[str, Any]) -> Dict[str, Any]:
    loc = {
        "file": raw_location.get("file") or None,
        "symbol": raw_location.get("symbol") or None,
        "section": raw_location.get("section") or None,
        "page": raw_location.get("page") if isinstance(raw_location.get("page"), int) and raw_location.get("page") >= 1 else None,
        "line_start": (
            raw_location.get("line_start")
            if isinstance(raw_location.get("line_start"), int) and raw_location.get("line_start") >= 1
            else None
        ),
        "line_end": (
            raw_location.get("line_end")
            if isinstance(raw_location.get("line_end"), int) and raw_location.get("line_end") >= 1
            else None
        ),
        "table": raw_location.get("table") or None,
        "figure": raw_location.get("figure") or None,
    }
    if loc["line_start"] is not None and loc["line_end"] is not None and loc["line_end"] < loc["line_start"]:
        loc["line_end"] = loc["line_start"]
    if loc["symbol"] and not loc["file"]:
        loc["symbol"] = None
    if all(loc.get(key) is None for key in cf.LOCATOR_KEYS):
        loc["section"] = "Document"
    return loc


def _entity_dedupe_signature(entity: Dict[str, Any]) -> str:
    kind = entity["kind"]
    details = entity["details"]
    scope = details.get("scope") if kind == "hyperparameter" else None
    key_parts = [
        kind,
        entity["canonical_key"],
        scope or "",
        json.dumps(details, sort_keys=True, ensure_ascii=False),
    ]
    return "|".join(key_parts)


def normalize_extraction(extraction: Dict[str, Any]) -> Dict[str, Any]:
    source = dict(extraction["source"])
    source_type = source["source_type"]
    allowed_ev_kinds = (
        PAPER_ALLOWED_EVIDENCE_KINDS if source_type == "paper" else CODE_ALLOWED_EVIDENCE_KINDS
    )

    chunk_texts: Dict[str, str] = extraction.get("chunk_texts") or {}
    full_corpus_texts: List[str] = extraction.get("full_corpus_texts") or []
    candidates: List[Dict[str, Any]] = extraction.get("candidates") or []
    coverage = dict(extraction["coverage"])
    norm_warnings: List[str] = []

    evidence_map: Dict[str, Dict[str, Any]] = {}
    entities_by_sig: Dict[str, Dict[str, Any]] = {}

    rejected_unverified = 0
    rejected_invalid = 0

    for candidate in candidates:
        kind = candidate.get("kind")
        if kind not in cf.ENTITY_KINDS:
            rejected_invalid += 1
            norm_warnings.append(f"Dropped candidate with invalid kind '{kind}'.")
            continue

        name = candidate.get("name")
        if not isinstance(name, str) or not name.strip():
            rejected_invalid += 1
            norm_warnings.append(f"Dropped {kind} candidate with missing name.")
            continue

        chunk_id = candidate.get("_chunk_id") or ""
        chunk_text = chunk_texts.get(chunk_id, "")
        excerpt = candidate.get("evidence_excerpt") or candidate.get("excerpt") or ""
        excerpt_clean = excerpt.strip()[:4000]

        verified, match_source = verify_evidence_excerpt(
            excerpt_clean,
            chunk_text=chunk_text,
        )
        if not verified:
            rejected_unverified += 1
            norm_warnings.append(
                f"Rejected unverified {kind} '{name.strip()}' ({match_source}) from {candidate.get('_source_ref')}."
            )
            continue

        if source_type == "code":
            ev_kind = candidate.get("_chunk_unit_kind") or "file"
            if ev_kind not in CODE_ALLOWED_EVIDENCE_KINDS:
                ev_kind = "file"
        else:
            ev_kind = candidate.get("evidence_kind") or candidate.get("_chunk_unit_kind")
            if ev_kind not in PAPER_ALLOWED_EVIDENCE_KINDS:
                fallback_kind = candidate.get("_chunk_unit_kind")
                ev_kind = fallback_kind if fallback_kind in PAPER_ALLOWED_EVIDENCE_KINDS else "section"

        location = _build_ground_location(candidate.get("_chunk_location") or {})
        ev_payload = f"{ev_kind}|{json.dumps(location, sort_keys=True)}|{_normalize_for_match(excerpt_clean)}"
        ev_id = _stable_id("ev", ev_payload)

        details, coerced_inferred, details_err = _normalize_details(kind, candidate.get("details"))
        if details_err or details is None:
            rejected_invalid += 1
            norm_warnings.append(f"Dropped invalid {kind} '{name.strip()}': {details_err}.")
            continue

        if not _value_appears_in_excerpt(kind, details, excerpt_clean):
            rejected_unverified += 1
            norm_warnings.append(
                f"Rejected {kind} '{name.strip()}': extracted value not found in evidence excerpt."
            )
            continue

        if ev_id not in evidence_map:
            evidence_map[ev_id] = {
                "id": ev_id,
                "kind": ev_kind,
                "location": location,
                "excerpt": excerpt_clean,
            }

        extraction_mode = candidate.get("extraction_mode")
        if extraction_mode not in cf.EXTRACTION_MODES:
            extraction_mode = "direct"
        if coerced_inferred:
            extraction_mode = "inferred"

        modality = candidate.get("modality")
        if source_type == "code":
            modality = None
        elif modality not in cf.MODALITIES:
            modality = "asserted"

        raw_aliases = candidate.get("aliases")
        aliases: List[str] = []
        if isinstance(raw_aliases, list):
            for alias in raw_aliases:
                if isinstance(alias, str) and alias.strip() and alias.strip() not in aliases:
                    aliases.append(alias.strip())

        description = candidate.get("description")
        description_val = description.strip() if isinstance(description, str) and description.strip() else None

        confidence = candidate.get("confidence")
        if not isinstance(confidence, (int, float)) or isinstance(confidence, bool) or not math.isfinite(confidence):
            confidence_val = 0.8 if extraction_mode == "direct" else 0.5
        else:
            confidence_val = max(0.0, min(1.0, float(confidence)))

        temp_entity: Dict[str, Any] = {
            "kind": kind,
            "name": name.strip(),
            "details": details,
        }
        canonical_key = cf.canonical_key_for_entity(temp_entity)
        if not canonical_key:
            rejected_invalid += 1
            norm_warnings.append(f"Dropped {kind} '{name.strip()}': empty canonical_key.")
            continue

        entity_record: Dict[str, Any] = {
            "id": "",
            "kind": kind,
            "name": name.strip(),
            "canonical_key": canonical_key,
            "aliases": aliases,
            "description": description_val,
            "evidence_ids": [ev_id],
            "confidence": confidence_val,
            "extraction_mode": extraction_mode,
            "modality": modality,
            "details": details,
        }

        sig = _entity_dedupe_signature(entity_record)
        if sig in entities_by_sig:
            existing = entities_by_sig[sig]
            if ev_id not in existing["evidence_ids"]:
                existing["evidence_ids"].append(ev_id)
            for alias in aliases:
                if alias not in existing["aliases"]:
                    existing["aliases"].append(alias)
            if entity_record["confidence"] > existing["confidence"]:
                existing["confidence"] = entity_record["confidence"]
            if existing["extraction_mode"] == "inferred" and entity_record["extraction_mode"] == "direct":
                existing["extraction_mode"] = "direct"
        else:
            entities_by_sig[sig] = entity_record

    entities: List[Dict[str, Any]] = []
    for sig in sorted(entities_by_sig.keys()):
        entity = entities_by_sig[sig]
        entity["evidence_ids"] = sorted(set(entity["evidence_ids"]))
        entity["id"] = _stable_id(
            "ent",
            f"{entity['kind']}|{entity['canonical_key']}|{'|'.join(entity['evidence_ids'])}|{sig}",
        )
        entities.append(entity)

    if rejected_unverified:
        norm_warnings.append(f"Rejected {rejected_unverified} candidate(s) with unverified evidence.")
    if rejected_invalid:
        norm_warnings.append(f"Rejected {rejected_invalid} malformed candidate(s).")

    evidence_list = [evidence_map[eid] for eid in sorted(evidence_map.keys())]

    document: Dict[str, Any] = {
        "schema_version": cf.SCHEMA_VERSION,
        "source": source,
        "coverage": coverage,
        "normalization": {
            "llm_model": extraction.get("llm_model") or None,
            "normalized_at": datetime.now(timezone.utc).isoformat(),
            "validation_status": "pending",
            "warnings": norm_warnings,
        },
        "evidence": evidence_list,
        "entities": entities,
        "notes": None,
    }

    if not evidence_list:
        fallback_warning = "No verified evidence items were extracted."
        document["normalization"]["warnings"].append(fallback_warning)
        document["normalization"]["validation_status"] = "valid"
        return {
            "document": document,
            "validation_errors": cf.validate_document(document),
            "rejected_unverified": rejected_unverified,
            "rejected_invalid": rejected_invalid,
            "coverage_complete": cf.coverage_is_complete(coverage),
        }

    ev_lookup = cf.evidence_by_id(document)
    if source_type == "code":
        weak_only = [
            e["canonical_key"]
            for e in entities
            if not cf.has_existence_evidence(e, ev_lookup)
        ]
        if weak_only:
            document["normalization"]["warnings"].append(
                f"{len(weak_only)} code entity(ies) cite only weak evidence (readme/docstring/dependency_file)."
            )

    errors = cf.validate_document(document)
    document["normalization"]["validation_status"] = "valid" if not errors else "invalid"
    if errors:
        document["normalization"]["warnings"].append(
            f"Document validation reported {len(errors)} error(s)."
        )

    return {
        "document": document,
        "validation_errors": errors,
        "rejected_unverified": rejected_unverified,
        "rejected_invalid": rejected_invalid,
        "coverage_complete": cf.coverage_is_complete(coverage),
    }


def _atomic_write_json(path: Path, data: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    with tmp_path.open("w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2, ensure_ascii=False)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp_path, path)


def identify_source_type(
    input_path: Optional[Union[str, Path]] = None,
    docling_xml: Optional[Union[str, Path]] = None,
    grobid_xml: Optional[Union[str, Path]] = None,
    source_type: Optional[str] = None,
) -> str:
    if source_type in {"paper", "code"}:
        return source_type
    if docling_xml is not None or grobid_xml is not None:
        return "paper"
    if input_path is not None:
        suffix = Path(input_path).suffix.lower()
        if suffix == ".xml":
            return "paper"
        if suffix == ".json":
            return "code"
    raise ValueError(
        "Could not identify source type. Pass source_type='paper'|'code', XML inputs, or a Git parser JSON file."
    )


def run_extraction_pipeline(
    input_path: Optional[Union[str, Path]] = None,
    *,
    source_type: Optional[str] = None,
    docling_xml: Optional[Union[str, Path]] = None,
    grobid_xml: Optional[Union[str, Path]] = None,
    output_path: Optional[Union[str, Path]] = None,
    checkpoint_path: Optional[Union[str, Path]] = None,
    source_id: Optional[str] = None,
    title: Optional[str] = None,
    url: Optional[str] = None,
    model: Optional[str] = None,
    groq_client: Optional[GroqClient] = None,
    max_chunk_chars: int = 6000,
    resume: bool = True,
    max_concurrency: int = 3,
    on_progress: Optional[Callable[[int, int, str, str], None]] = None,
) -> Dict[str, Any]:
    resolved_type = identify_source_type(
        input_path=input_path,
        docling_xml=docling_xml,
        grobid_xml=grobid_xml,
        source_type=source_type,
    )

    client = groq_client if groq_client is not None else GroqClient(model=model)

    if resolved_type == "paper":
        resolved_docling = docling_xml
        resolved_grobid = grobid_xml
        if input_path is not None and resolved_docling is None and resolved_grobid is None:
            path_obj = Path(input_path)
            if "tei" in path_obj.name.lower():
                resolved_grobid = path_obj
            else:
                resolved_docling = path_obj
        resolved_id = source_id or "PAPER_001"
        resolved_ckpt = (
            Path(checkpoint_path)
            if checkpoint_path
            else DEFAULT_CHECKPOINT_DIR / f"{resolved_id}_paper.checkpoint.json"
        )
        extraction = extract_paper(
            docling_xml=resolved_docling,
            grobid_xml=resolved_grobid,
            groq_client=client,
            source_id=resolved_id,
            title=title,
            url=url,
            max_chunk_chars=max_chunk_chars,
            checkpoint_path=resolved_ckpt,
            resume=resume,
            max_concurrency=max_concurrency,
            on_progress=on_progress,
        )
        resolved_output = Path(output_path) if output_path else DEFAULT_OUTPUT_DIR / "output1.json"
    else:
        if input_path is None:
            raise ValueError("input_path is required for code extraction.")
        resolved_id = source_id or Path(input_path).stem
        resolved_ckpt = (
            Path(checkpoint_path)
            if checkpoint_path
            else DEFAULT_CHECKPOINT_DIR / f"{resolved_id}_code.checkpoint.json"
        )
        extraction = extract_code(
            git_input=input_path,
            groq_client=client,
            source_id=source_id,
            max_chunk_chars=max_chunk_chars,
            checkpoint_path=resolved_ckpt,
            resume=resume,
            max_concurrency=max_concurrency,
            on_progress=on_progress,
        )
        resolved_output = Path(output_path) if output_path else DEFAULT_OUTPUT_DIR / "output2.json"

    normalized = normalize_extraction(extraction)
    _atomic_write_json(resolved_output, normalized["document"])

    return {
        "source_type": resolved_type,
        "output_path": str(resolved_output),
        "checkpoint_path": str(resolved_ckpt),
        "validation_status": normalized["document"]["normalization"]["validation_status"],
        "validation_errors": normalized["validation_errors"],
        "entity_count": len(normalized["document"]["entities"]),
        "evidence_count": len(normalized["document"]["evidence"]),
        "rejected_unverified": normalized["rejected_unverified"],
        "rejected_invalid": normalized["rejected_invalid"],
        "coverage": normalized["document"]["coverage"],
        "coverage_complete": normalized["coverage_complete"],
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Run the FraudSearch LLM extraction pipeline.")
    parser.add_argument("--source-type", choices=("paper", "code"), default=None)
    parser.add_argument("--input", dest="input_path", default=None)
    parser.add_argument("--docling-xml", default=None)
    parser.add_argument("--grobid-xml", default=None)
    parser.add_argument("--output", dest="output_path", default=None)
    parser.add_argument("--checkpoint", dest="checkpoint_path", default=None)
    parser.add_argument("--source-id", default=None)
    parser.add_argument("--title", default=None)
    parser.add_argument("--url", default=None)
    parser.add_argument("--model", default=None)
    parser.add_argument("--max-chunk-chars", type=int, default=6000)
    parser.add_argument("--max-concurrency", type=int, default=3)
    parser.add_argument("--no-resume", action="store_true")
    args = parser.parse_args(argv)

    result = run_extraction_pipeline(
        input_path=args.input_path,
        source_type=args.source_type,
        docling_xml=args.docling_xml,
        grobid_xml=args.grobid_xml,
        output_path=args.output_path,
        checkpoint_path=args.checkpoint_path,
        source_id=args.source_id,
        title=args.title,
        url=args.url,
        model=args.model,
        max_chunk_chars=args.max_chunk_chars,
        resume=not args.no_resume,
        max_concurrency=args.max_concurrency,
    )
    print(json.dumps(result, indent=2))
    return 0 if result["validation_status"] == "valid" else 1


if __name__ == "__main__":
    sys.exit(main())
