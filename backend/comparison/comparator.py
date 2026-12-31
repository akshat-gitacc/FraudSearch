from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import math
import re
from pathlib import Path
import sys
from typing import Any, Dict, List, Optional, Tuple, Union

from backend.common_format import common_format as cf
from backend.comparison.matcher import MatchGroup, align_entities
from backend.comparison.normalizer import (
    convert_to_compatible_units,
    normalize_ml_string,
    select_effective_code_entities,
)

ENGINE_VERSION = "1.0.0"

_CATEGORY_FOR_KIND = {
    "component": "STRUCTURAL",
    "method": "METHOD",
    "dataset": "DATASET",
    "metric_result": "METRIC",
    "dependency": "DEPENDENCY",
    "link": "LINK",
}


def _numbers_equal(a: float | int, b: float | int, rel_tol: float, abs_tol: float) -> bool:
    return math.isclose(float(a), float(b), rel_tol=rel_tol, abs_tol=abs_tol)


def _format_entity_display(entity: Dict[str, Any]) -> str:
    kind = entity.get("kind")
    name = entity.get("name") or ""
    details = entity.get("details") or {}

    if kind == "hyperparameter":
        comp = details.get("comparator", "eq")
        val = details.get("value")
        unit = f" {details['unit']}" if details.get("unit") else ""
        if comp == "range":
            return f"{name} in [{val}, {details.get('value_upper')}]{unit}"
        if comp == "gte":
            return f"{name} >= {val}{unit}"
        if comp == "lte":
            return f"{name} <= {val}{unit}"
        ctx = details.get("source_context")
        base = f"{name} = {val}{unit}"
        return f"{base} ({ctx})" if ctx else base

    if kind == "metric_result":
        unit = f" {details['unit']}" if details.get("unit") else ""
        ds = f" on {details['dataset']}" if details.get("dataset") else ""
        return f"{details.get('metric', name)}{ds}: {details.get('value')}{unit}"

    if kind == "component":
        return f"{name} ({details.get('role', 'component')})"

    if kind == "method":
        return f"{name} ({details.get('category', 'method')})"

    if kind == "dependency":
        ver = details.get("version")
        return f"{details.get('package', name)}{f' {ver}' if ver else ''}"

    if kind == "link":
        return str(details.get("url") or name)

    return name


def _extract_primary_value_and_unit(
    entities: List[Dict[str, Any]],
) -> Tuple[Optional[Union[int, float, str, bool]], Optional[str]]:
    first = entities[0]
    kind = first.get("kind")
    details = first.get("details") or {}
    if kind in {"hyperparameter", "metric_result"}:
        unit = details.get("unit")
        return details.get("value"), (cf.normalize_unit(unit) if unit else None)
    if kind == "dependency":
        return details.get("version"), None
    if kind == "link":
        return details.get("url"), None
    return first.get("name"), None


def _build_side_summary(
    entities: List[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    if not entities:
        return None
    entity_ids = list(dict.fromkeys(e["id"] for e in entities if e.get("id")))
    source_refs: List[str] = []
    for ent in entities:
        for ev_id in ent.get("evidence_ids") or []:
            if ev_id not in source_refs:
                source_refs.append(ev_id)

    displays = []
    for ent in entities[:3]:
        disp = _format_entity_display(ent)
        if disp and disp not in displays:
            displays.append(disp)
    display_text = "; ".join(displays)
    if len(entities) > 3:
        display_text += f" (+{len(entities) - 3} more)"

    value, unit = _extract_primary_value_and_unit(entities)
    return {
        "entity_ids": entity_ids,
        "name": entities[0].get("name") or "",
        "display": display_text or None,
        "value": value,
        "unit": unit,
        "source_refs": source_refs,
    }


def _collect_evidence_snapshots(
    paper_side: Optional[Dict[str, Any]],
    code_side: Optional[Dict[str, Any]],
    paper_ev_map: Dict[str, Dict[str, Any]],
    code_ev_map: Dict[str, Dict[str, Any]],
) -> List[Dict[str, Any]]:
    snapshots: List[Dict[str, Any]] = []
    seen: set[Tuple[str, str]] = set()
    for side_name, side_obj, ev_map in (
        ("paper", paper_side, paper_ev_map),
        ("code", code_side, code_ev_map),
    ):
        if not side_obj:
            continue
        for ev_id in side_obj.get("source_refs") or []:
            token = (side_name, ev_id)
            if token in seen:
                continue
            ev = ev_map.get(ev_id)
            if not ev:
                continue
            seen.add(token)
            snapshots.append({
                "side": side_name,
                "evidence_id": ev_id,
                "kind": ev["kind"],
                "location": dict(ev["location"]),
                "excerpt": ev["excerpt"],
            })
    return snapshots


def _base_confidence(
    paper_entities: List[Dict[str, Any]],
    code_entities: List[Dict[str, Any]],
    match_confidence: float,
) -> float:
    confs = [
        float(e["confidence"])
        for e in (paper_entities + code_entities)
        if isinstance(e.get("confidence"), (int, float))
    ]
    avg_conf = sum(confs) / len(confs) if confs else 0.8
    inferred_penalty = 0.85 if any(
        e.get("extraction_mode") == "inferred" for e in (paper_entities + code_entities)
    ) else 1.0
    score = avg_conf * match_confidence * inferred_penalty
    return round(max(0.0, min(1.0, score)), 3)


def _normalize_version_spec(version: Optional[str]) -> Optional[str]:
    if not isinstance(version, str) or not version.strip():
        return None
    cleaned = re.sub(r"^\s*(?:===|==|~=|>=|<=|!=|>|<|=)\s*", "", version.strip())
    return cleaned.strip().lower() or None


def _compare_hyperparameter_pair(
    p_ent: Dict[str, Any],
    c_ent: Dict[str, Any],
    rel_tol: float,
    abs_tol: float,
) -> Tuple[str, str, str]:
    """Compare one paper hyperparameter against one code hyperparameter.

    Returns (category, status, reason).
    """
    p_det = p_ent["details"]
    c_det = c_ent["details"]
    p_val, p_type, p_comp = p_det["value"], p_det["value_type"], p_det["comparator"]
    c_val, c_type = c_det["value"], c_det["value_type"]
    p_unit = cf.normalize_unit(p_det.get("unit") or "") or None
    c_unit = cf.normalize_unit(c_det.get("unit") or "") or None

    p_is_num = p_type in cf.NUMERIC_VALUE_TYPES and isinstance(p_val, (int, float))
    c_is_num = c_type in cf.NUMERIC_VALUE_TYPES and isinstance(c_val, (int, float))

    if p_is_num and c_is_num:
        compatible, p_num, c_num, conv_note = convert_to_compatible_units(p_val, p_unit, c_val, c_unit)
        if not compatible:
            return (
                "CONFIGURATION",
                "UNVERIFIABLE",
                f"Unit mismatch between paper ('{p_unit}') and code ('{c_unit}'); cannot compare without conversion.",
            )
        conv_prefix = f"{conv_note} " if conv_note else ""
        if p_comp == "eq":
            if _numbers_equal(p_num, c_num, rel_tol, abs_tol):
                return ("NUMERICAL", "MATCH", f"{conv_prefix}Paper value ({p_val}) matches code value ({c_val}).")
            return ("NUMERICAL", "POTENTIAL_MISMATCH", f"{conv_prefix}Paper specifies {p_val}, whereas code uses {c_val}.")
        if p_comp == "gte":
            if c_num >= p_num - abs_tol:
                return ("NUMERICAL", "MATCH", f"{conv_prefix}Code value ({c_val}) satisfies paper lower bound (>= {p_val}).")
            return ("NUMERICAL", "POTENTIAL_MISMATCH", f"{conv_prefix}Code value ({c_val}) is below paper lower bound (>= {p_val}).")
        if p_comp == "lte":
            if c_num <= p_num + abs_tol:
                return ("NUMERICAL", "MATCH", f"{conv_prefix}Code value ({c_val}) satisfies paper upper bound (<= {p_val}).")
            return ("NUMERICAL", "POTENTIAL_MISMATCH", f"{conv_prefix}Code value ({c_val}) exceeds paper upper bound (<= {p_val}).")
        if p_comp == "range":
            upper = p_det.get("value_upper")
            if upper is not None:
                _, upper_num, _, _ = convert_to_compatible_units(upper, p_unit, c_val, c_unit)
                if p_num - abs_tol <= c_num <= upper_num + abs_tol:
                    return ("NUMERICAL", "MATCH", f"{conv_prefix}Code value ({c_val}) is within paper range [{p_val}, {upper}].")
            return ("NUMERICAL", "POTENTIAL_MISMATCH", f"{conv_prefix}Code value ({c_val}) is outside paper range [{p_val}, {upper}].")

    if p_unit != c_unit and (p_unit is not None or c_unit is not None):
        return (
            "CONFIGURATION",
            "UNVERIFIABLE",
            f"Unit mismatch between paper ('{p_unit}') and code ('{c_unit}'); cannot compare.",
        )

    if p_type == "boolean" and c_type == "boolean":
        if bool(p_val) == bool(c_val):
            return ("CONFIGURATION", "MATCH", f"Both paper and code set {p_ent['name']} = {p_val}.")
        return ("CONFIGURATION", "POTENTIAL_MISMATCH", f"Paper sets {p_val}, whereas code sets {c_val}.")

    if normalize_ml_string(p_val) == normalize_ml_string(c_val):
        return ("CONFIGURATION", "MATCH", f"Paper ('{p_val}') matches code ('{c_val}').")
    return ("CONFIGURATION", "POTENTIAL_MISMATCH", f"Paper specifies '{p_val}', whereas code uses '{c_val}'.")


_SPLIT_ALIASES = {
    "test": "test",
    "testing": "test",
    "test_set": "test",
    "validation": "validation",
    "valid": "validation",
    "val": "validation",
    "dev": "validation",
    "development": "validation",
    "train": "train",
    "training": "train",
    "train_set": "train",
}


def _normalize_split(value: Optional[str]) -> Optional[str]:
    if not isinstance(value, str) or not value.strip():
        return None
    normalized = cf.normalize_name(value)
    return _SPLIT_ALIASES.get(normalized, normalized)


def _compare_metric_pair(
    p_ent: Dict[str, Any],
    c_ent: Dict[str, Any],
    rel_tol: float,
    abs_tol: float,
) -> Tuple[str, str, str, float]:
    """Compare two metric_result entities including value, unit, split, dataset and context.

    Equal numeric values are not enough for MATCH. Split, dataset, model and
    unit context must agree too, otherwise the result is PARTIAL_MATCH.
    """
    p_det = p_ent.get("details") or {}
    c_det = c_ent.get("details") or {}
    p_val, c_val = p_det.get("value"), c_det.get("value")
    if not isinstance(p_val, (int, float)) or not isinstance(c_val, (int, float)):
        return ("UNVERIFIABLE", "LOW", "Metric values are not numeric and cannot be compared.", 0.6)

    p_metric = cf.canonical_metric_name(p_det.get("metric") or "")
    c_metric = cf.canonical_metric_name(c_det.get("metric") or "")
    p_dataset = cf.canonicalize_name("dataset", p_det.get("dataset") or "") or None
    c_dataset = cf.canonicalize_name("dataset", c_det.get("dataset") or "") or None
    p_model = cf.canonicalize_name("component", p_det.get("model") or "") or None
    c_model = cf.canonicalize_name("component", c_det.get("model") or "") or None
    p_split = _normalize_split(p_det.get("split"))
    c_split = _normalize_split(c_det.get("split"))
    p_unit = cf.normalize_unit(p_det.get("unit") or "") or None
    c_unit = cf.normalize_unit(c_det.get("unit") or "") or None

    context_diffs: List[str] = []
    if p_metric and c_metric and p_metric != c_metric:
        context_diffs.append(f"metric name ('{p_det.get('metric')}' vs '{c_det.get('metric')}')")
    if p_dataset and c_dataset and p_dataset != c_dataset:
        context_diffs.append(f"dataset ('{p_det.get('dataset')}' vs '{c_det.get('dataset')}')")
    if p_model and c_model and p_model != c_model:
        context_diffs.append(f"model ('{p_det.get('model')}' vs '{c_det.get('model')}')")
    if p_split and c_split and p_split != c_split:
        context_diffs.append(f"evaluation split ('{p_det.get('split')}' vs '{c_det.get('split')}')")

    soft_notes: List[str] = []
    if p_split and not c_split:
        soft_notes.append(f"code does not state the evaluation split (paper: '{p_det.get('split')}')")
    if c_split and not p_split:
        soft_notes.append(f"paper does not state the evaluation split (code: '{c_det.get('split')}')")
    if p_dataset and not c_dataset:
        soft_notes.append(f"code does not state the dataset (paper: '{p_det.get('dataset')}')")
    if c_dataset and not p_dataset:
        soft_notes.append(f"paper does not state the dataset (code: '{c_det.get('dataset')}')")
    if p_model and not c_model:
        soft_notes.append(f"code does not state the model (paper: '{p_det.get('model')}')")
    if c_model and not p_model:
        soft_notes.append(f"paper does not state the model (code: '{c_det.get('model')}')")

    conv_prefix = ""
    unit_confirmed = True
    if p_unit != c_unit:
        if p_unit is None or c_unit is None:
            missing_side = "code" if c_unit is None else "paper"
            present_unit = p_unit or c_unit
            soft_notes.append(f"{missing_side} does not state the unit (other side: '{present_unit}')")
            unit_confirmed = False
        else:
            compatible, converted_p, converted_c, conv_note = convert_to_compatible_units(
                p_val, p_unit, c_val, c_unit
            )
            if not compatible:
                return (
                    "UNVERIFIABLE",
                    "LOW",
                    f"Metric unit mismatch: paper='{p_unit}', code='{c_unit}'. Values cannot be compared without a unit rule.",
                    0.6,
                )
            conv_prefix = f"{conv_note} " if conv_note else ""
            p_val, c_val = converted_p, converted_c

    values_equal = _numbers_equal(p_val, c_val, rel_tol, abs_tol)
    metric_label = p_det.get("metric") or c_det.get("metric") or "metric"
    if not values_equal:
        context_text = f" Context differs: {'; '.join(context_diffs)}." if context_diffs else ""
        explanation = (
            f"{conv_prefix}Paper reports {metric_label}={p_det.get('value')}, "
            f"whereas code has {c_det.get('value')}.{context_text}"
        )
        return ("POTENTIAL_MISMATCH", "HIGH" if context_diffs else "MEDIUM", explanation, 1.0)

    if context_diffs:
        explanation = (
            f"{conv_prefix}Values agree ({p_det.get('value')}), but the evaluation context differs: "
            f"{' ; '.join(context_diffs)}. Equal numbers are not treated as equivalent results."
        )
        return ("PARTIAL_MATCH", "MEDIUM", explanation, 0.9)

    if soft_notes or not unit_confirmed:
        explanation = (
            f"{conv_prefix}Values agree ({p_det.get('value')}), but the result context is incomplete: "
            f"{' ; '.join(soft_notes)}."
        )
        return ("PARTIAL_MATCH", "LOW", explanation, 0.85)

    explanation = f"{conv_prefix}Metric {metric_label}={p_det.get('value')} matches value, unit and evaluation context."
    return ("MATCH", "INFO", explanation, 1.0)


def _compare_attributes(
    p_entities: List[Dict[str, Any]],
    c_entities: List[Dict[str, Any]],
    rel_tol: float,
    abs_tol: float,
) -> Tuple[Optional[str], List[str]]:
    p_attrs = {
        a["canonical_key"]: a
        for e in p_entities
        for a in (e.get("details") or {}).get("attributes") or []
    }
    c_attrs = {
        a["canonical_key"]: a
        for e in c_entities
        for a in (e.get("details") or {}).get("attributes") or []
    }
    shared = sorted(set(p_attrs) & set(c_attrs))
    if not shared:
        return None, []
    mismatches: List[str] = []
    for key in shared:
        pa, ca = p_attrs[key], c_attrs[key]
        pv, cv = pa["value"], ca["value"]
        if isinstance(pv, (int, float)) and isinstance(cv, (int, float)) and not isinstance(pv, bool) and not isinstance(cv, bool):
            if not _numbers_equal(pv, cv, rel_tol, abs_tol):
                mismatches.append(f"attribute '{key}': paper={pv}, code={cv}")
        elif str(pv).strip().lower() != str(cv).strip().lower():
            mismatches.append(f"attribute '{key}': paper='{pv}', code='{cv}'")
    if mismatches:
        return "PARTIAL_MATCH", mismatches
    return "MATCH", []


def _evaluate_group(
    group: MatchGroup,
    paper_ev_map: Dict[str, Dict[str, Any]],
    code_ev_map: Dict[str, Dict[str, Any]],
    paper_complete: bool,
    code_complete: bool,
    rel_tol: float,
    abs_tol: float,
) -> Optional[Dict[str, Any]]:
    kind = group.kind
    p_ents = group.paper_entities
    c_ents = group.code_entities

    # Code-side existence evidence check (SCHEMA.md rule 5).
    present_c_ents = [e for e in c_ents if cf.has_existence_evidence(e, code_ev_map)]
    weak_only_c_ents = [e for e in c_ents if not cf.has_existence_evidence(e, code_ev_map)]

    # Unmatched paper-only group
    if p_ents and not c_ents:
        if kind == "link":
            link_type = (p_ents[0].get("details") or {}).get("link_type")
            if link_type != "code_repository":
                return None
        category = "NUMERICAL" if (kind == "hyperparameter" and p_ents[0]["details"]["value_type"] in cf.NUMERIC_VALUE_TYPES) else (
            "CONFIGURATION" if kind == "hyperparameter" else _CATEGORY_FOR_KIND[kind]
        )
        if code_complete:
            status = "MISSING_IN_CODE"
            severity = "HIGH" if kind in {"method", "component"} else "MEDIUM"
            explanation = f"Paper claims {kind} '{p_ents[0]['name']}', but no matching implementation was found in the repository."
            coverage_note = None
            code_side = None
        else:
            status = "UNVERIFIABLE"
            severity = "LOW"
            explanation = f"Paper claims {kind} '{p_ents[0]['name']}', and no match was found, but repository coverage is incomplete."
            coverage_note = "Repository extraction coverage is incomplete; cannot confirm absence."
            code_side = None
        paper_side = _build_side_summary(p_ents)
        return {
            "category": category,
            "status": status,
            "severity": severity,
            "confidence": _base_confidence(p_ents, [], group.match_confidence),
            "key": {"kind": kind, "canonical_key": group.canonical_key, "scope": group.scope if kind == "hyperparameter" else None},
            "title": f"{p_ents[0]['name']} ({status.replace('_', ' ').title()})",
            "explanation": explanation,
            "paper": paper_side,
            "code": code_side,
            "evidence": _collect_evidence_snapshots(paper_side, None, paper_ev_map, code_ev_map),
            "coverage_note": coverage_note,
        }

    # Unmatched code-only group
    if c_ents and not p_ents:
        if not present_c_ents:
            return None  # Ignore code-only weak evidence (e.g. README-only mentions)
        category = "NUMERICAL" if (kind == "hyperparameter" and present_c_ents[0]["details"]["value_type"] in cf.NUMERIC_VALUE_TYPES) else (
            "CONFIGURATION" if kind == "hyperparameter" else _CATEGORY_FOR_KIND[kind]
        )
        if paper_complete:
            status = "MISSING_IN_PAPER"
            severity = "LOW"
            explanation = f"Repository implements {kind} '{present_c_ents[0]['name']}', which is not documented in the paper."
            coverage_note = None
        else:
            status = "UNVERIFIABLE"
            severity = "INFO"
            explanation = f"Repository implements {kind} '{present_c_ents[0]['name']}', not found in extracted paper chunks (incomplete paper coverage)."
            coverage_note = "Paper extraction coverage is incomplete; cannot confirm omission."
        code_side = _build_side_summary(present_c_ents)
        return {
            "category": category,
            "status": status,
            "severity": severity,
            "confidence": _base_confidence([], present_c_ents, group.match_confidence),
            "key": {"kind": kind, "canonical_key": group.canonical_key, "scope": group.scope if kind == "hyperparameter" else None},
            "title": f"{present_c_ents[0]['name']} ({status.replace('_', ' ').title()})",
            "explanation": explanation,
            "paper": None,
            "code": code_side,
            "evidence": _collect_evidence_snapshots(None, code_side, paper_ev_map, code_ev_map),
            "coverage_note": coverage_note,
        }

    # Both sides present: enforce code existence evidence rule
    effective_c_ents = present_c_ents if present_c_ents else weak_only_c_ents
    paper_side = _build_side_summary(p_ents)
    code_side = _build_side_summary(effective_c_ents)
    confidence = _base_confidence(p_ents, effective_c_ents, group.match_confidence)
    note_prefix = (" ".join(group.notes) + " ") if group.notes else ""

    if not present_c_ents and weak_only_c_ents:
        category = "CONFIGURATION" if kind == "hyperparameter" else _CATEGORY_FOR_KIND[kind]
        return {
            "category": category,
            "status": "UNVERIFIABLE",
            "severity": "MEDIUM",
            "confidence": round(min(confidence, 0.6), 3),
            "key": {"kind": kind, "canonical_key": group.canonical_key, "scope": group.scope if kind == "hyperparameter" else None},
            "title": f"{p_ents[0]['name']} (Weak Code Evidence Only)",
            "explanation": (
                f"{note_prefix}Code side only cites non-implementation evidence (README/docstring/dependency_file), "
                "which does not prove implementation."
            ),
            "paper": paper_side,
            "code": code_side,
            "evidence": _collect_evidence_snapshots(paper_side, code_side, paper_ev_map, code_ev_map),
            "coverage_note": "No implementation-level code evidence (file/function/class/config/script) found.",
        }

    if group.match_reason == "scope_conflict":
        return {
            "category": "CONFIGURATION",
            "status": "UNVERIFIABLE",
            "severity": "LOW",
            "confidence": confidence,
            "key": {"kind": kind, "canonical_key": group.canonical_key, "scope": group.scope if kind == "hyperparameter" else None},
            "title": f"{p_ents[0]['name']} (Scope Conflict)",
            "explanation": f"{note_prefix}Hyperparameter appears on both sides under different scopes.",
            "paper": paper_side,
            "code": code_side,
            "evidence": _collect_evidence_snapshots(paper_side, code_side, paper_ev_map, code_ev_map),
            "coverage_note": None,
        }

    if kind == "hyperparameter":
        effective_c_ents, scope_note = select_effective_code_entities(p_ents, present_c_ents, code_ev_map)
        code_side = _build_side_summary(effective_c_ents)
        if scope_note:
            note_prefix = f"{note_prefix}{scope_note} "
        pair_results = [
            _compare_hyperparameter_pair(pe, ce, rel_tol, abs_tol)
            for pe in p_ents
            for ce in effective_c_ents
        ]
        statuses = [r[1] for r in pair_results]
        categories = [r[0] for r in pair_results]
        category = "CONFIGURATION" if "CONFIGURATION" in categories else "NUMERICAL"

        if all(s == "MATCH" for s in statuses):
            status = "MATCH" if group.match_reason in {"exact", "synonym", "scope_aligned"} else "PARTIAL_MATCH"
            severity = "INFO"
            explanation = f"{note_prefix}{pair_results[0][2]}"
        elif any(s == "MATCH" for s in statuses):
            status = "PARTIAL_MATCH"
            severity = "LOW"
            mismatches = [r[2] for r in pair_results if r[1] != "MATCH"]
            explanation = (
                f"{note_prefix}Paper matches at least one code configuration, but other code variants differ: "
                + "; ".join(mismatches[:3])
            )
        elif all(s == "UNVERIFIABLE" for s in statuses):
            status = "UNVERIFIABLE"
            severity = "LOW"
            explanation = f"{note_prefix}{pair_results[0][2]}"
        else:
            status = "POTENTIAL_MISMATCH"
            severity = "HIGH" if category == "NUMERICAL" else "MEDIUM"
            explanation = f"{note_prefix}{pair_results[0][2]}"

        return {
            "category": category,
            "status": status,
            "severity": severity,
            "confidence": confidence,
            "key": {"kind": kind, "canonical_key": group.canonical_key, "scope": group.scope},
            "title": f"{p_ents[0]['name']} ({status.replace('_', ' ').title()})",
            "explanation": explanation,
            "paper": paper_side,
            "code": code_side,
            "evidence": _collect_evidence_snapshots(paper_side, code_side, paper_ev_map, code_ev_map),
            "coverage_note": None,
        }

    if kind == "metric_result":
        p_det = p_ents[0]["details"]
        pair_results = [
            _compare_metric_pair(pe, ce, rel_tol, abs_tol)
            for pe in p_ents
            for ce in present_c_ents
        ]
        statuses = [r[0] for r in pair_results]
        if all(s == "MATCH" for s in statuses):
            status, severity = "MATCH", "INFO"
        elif any(s == "POTENTIAL_MISMATCH" for s in statuses):
            status, severity = "POTENTIAL_MISMATCH", "MEDIUM"
        elif any(s == "PARTIAL_MATCH" for s in statuses):
            status, severity = "PARTIAL_MATCH", "LOW"
        elif all(s == "UNVERIFIABLE" for s in statuses):
            status, severity = "UNVERIFIABLE", "LOW"
        elif any(s == "UNVERIFIABLE" for s in statuses):
            status, severity = "PARTIAL_MATCH", "LOW"
        else:
            status, severity = statuses[0], "LOW"
        worst = next(
            (r for r in pair_results if r[0] == status),
            next((r for r in pair_results if r[0] != "MATCH"), pair_results[0]),
        )
        explanation = f"{note_prefix}{worst[2]}"
        confidence = round(max(0.0, min(1.0, confidence * worst[3])), 3)
        return {
            "category": "METRIC",
            "status": status,
            "severity": severity,
            "confidence": confidence,
            "key": {"kind": kind, "canonical_key": group.canonical_key, "scope": None},
            "title": f"{p_det['metric']} ({status.replace('_', ' ').title()})",
            "explanation": explanation,
            "paper": paper_side,
            "code": code_side,
            "evidence": _collect_evidence_snapshots(paper_side, code_side, paper_ev_map, code_ev_map),
            "coverage_note": None,
        }

    if kind == "dependency":
        p_ver = (p_ents[0].get("details") or {}).get("version")
        c_ver = (present_c_ents[0].get("details") or {}).get("version")
        p_ver_norm = _normalize_version_spec(p_ver)
        c_ver_norm = _normalize_version_spec(c_ver)
        if p_ver_norm and c_ver_norm and p_ver_norm != c_ver_norm:
            status, severity = "PARTIAL_MATCH", "LOW"
            explanation = f"{note_prefix}Package '{p_ents[0]['details']['package']}' present on both sides with different versions (paper={p_ver}, code={c_ver})."
        else:
            status, severity = "MATCH", "INFO"
            explanation = f"{note_prefix}Dependency '{p_ents[0]['details']['package']}' is present in both paper and code."
        return {
            "category": "DEPENDENCY",
            "status": status,
            "severity": severity,
            "confidence": confidence,
            "key": {"kind": kind, "canonical_key": group.canonical_key, "scope": None},
            "title": f"{p_ents[0]['name']} ({status.replace('_', ' ').title()})",
            "explanation": explanation,
            "paper": paper_side,
            "code": code_side,
            "evidence": _collect_evidence_snapshots(paper_side, code_side, paper_ev_map, code_ev_map),
            "coverage_note": None,
        }

    # component, method, dataset, link
    attr_status, attr_mismatches = _compare_attributes(p_ents, present_c_ents, rel_tol, abs_tol)
    if attr_status == "PARTIAL_MATCH":
        status, severity = "PARTIAL_MATCH", "MEDIUM"
        explanation = f"{note_prefix}{kind.title()} '{p_ents[0]['name']}' matches, but attributes differ: {'; '.join(attr_mismatches)}."
    elif group.match_reason == "fuzzy":
        status, severity = "PARTIAL_MATCH", "INFO"
        explanation = f"{note_prefix}{kind.title()} '{p_ents[0]['name']}' contextually matched '{present_c_ents[0]['name']}'."
    else:
        status, severity = "MATCH", "INFO"
        explanation = f"{note_prefix}{kind.title()} '{p_ents[0]['name']}' is present in both paper and repository."

    return {
        "category": _CATEGORY_FOR_KIND[kind],
        "status": status,
        "severity": severity,
        "confidence": confidence,
        "key": {"kind": kind, "canonical_key": group.canonical_key, "scope": None},
        "title": f"{p_ents[0]['name']} ({status.replace('_', ' ').title()})",
        "explanation": explanation,
        "paper": paper_side,
        "code": code_side,
        "evidence": _collect_evidence_snapshots(paper_side, code_side, paper_ev_map, code_ev_map),
        "coverage_note": None,
    }


def compare_documents(
    paper_doc: Dict[str, Any],
    code_doc: Dict[str, Any],
    *,
    rel_tol: float = 1e-4,
    abs_tol: float = 1e-6,
    include_hedged: bool = False,
    comparison_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Deterministically compare validated paper and code Common Format v1.2.0 documents."""
    paper_errors = cf.validate_document(paper_doc)
    if paper_errors:
        raise ValueError(f"Invalid paper document: {'; '.join(paper_errors[:5])}")
    code_errors = cf.validate_document(code_doc)
    if code_errors:
        raise ValueError(f"Invalid code document: {'; '.join(code_errors[:5])}")

    paper_ev_map = cf.evidence_by_id(paper_doc)
    code_ev_map = cf.evidence_by_id(code_doc)

    paper_complete = cf.coverage_is_complete(paper_doc["coverage"])
    code_complete = cf.coverage_is_complete(code_doc["coverage"])

    paper_entities = [
        e for e in paper_doc.get("entities") or []
        if include_hedged or e.get("modality") != "hedged"
    ]
    code_entities = list(code_doc.get("entities") or [])

    groups = align_entities(paper_entities, code_entities)
    groups.sort(key=lambda g: (g.kind, g.canonical_key, g.scope or ""))

    findings: List[Dict[str, Any]] = []
    for group in groups:
        finding = _evaluate_group(
            group=group,
            paper_ev_map=paper_ev_map,
            code_ev_map=code_ev_map,
            paper_complete=paper_complete,
            code_complete=code_complete,
            rel_tol=rel_tol,
            abs_tol=abs_tol,
        )
        if finding is not None:
            finding["id"] = f"FND_{len(findings) + 1:03d}"
            findings.append(finding)

    counts = {status: 0 for status in cf.REPORT_STATUSES}
    for f in findings:
        counts[f["status"]] += 1

    summary = {"total_findings": len(findings)}
    for field, status in cf.SUMMARY_STATUS_FIELDS:
        summary[field] = counts[status]

    p_src = paper_doc["source"]
    c_src = code_doc["source"]
    resolved_id = comparison_id or f"CMP_{p_src['id']}__{c_src['id']}"

    report: Dict[str, Any] = {
        "schema_version": cf.SCHEMA_VERSION,
        "comparison_id": resolved_id,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "engine_version": ENGINE_VERSION,
        "paper": {
            "document_id": p_src["id"],
            "source_files": list(p_src["source_files"]),
            "commit_hash": p_src.get("commit_hash"),
            "coverage_complete": paper_complete,
        },
        "code": {
            "document_id": c_src["id"],
            "source_files": list(c_src["source_files"]),
            "commit_hash": c_src.get("commit_hash"),
            "coverage_complete": code_complete,
        },
        "findings": findings,
        "summary": summary,
        "notes": None,
    }

    report_errors = cf.validate_report(report)
    if report_errors:
        raise RuntimeError(f"Generated report failed schema validation: {'; '.join(report_errors[:5])}")

    return report


def compare_files(
    paper_path: Union[str, Path],
    code_path: Union[str, Path],
    output_path: Optional[Union[str, Path]] = None,
    **kwargs: Any,
) -> Dict[str, Any]:
    paper_doc = json.loads(Path(paper_path).read_text(encoding="utf-8"))
    code_doc = json.loads(Path(code_path).read_text(encoding="utf-8"))
    report = compare_documents(paper_doc, code_doc, **kwargs)
    if output_path is not None:
        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    return report


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Run the FraudSearch deterministic comparison engine.")
    parser.add_argument("paper_json", help="Path to canonical paper JSON (output1.json).")
    parser.add_argument("code_json", help="Path to canonical code JSON (output2.json).")
    parser.add_argument("-o", "--output", default=None, help="Optional output path for comparison_report.json.")
    parser.add_argument("--include-hedged", action="store_true", help="Include hedged paper claims.")
    parser.add_argument("--rel-tol", type=float, default=1e-4, help="Relative tolerance for numeric equality.")
    parser.add_argument("--abs-tol", type=float, default=1e-6, help="Absolute tolerance for numeric equality.")
    args = parser.parse_args(argv)

    report = compare_files(
        args.paper_json,
        args.code_json,
        output_path=args.output,
        include_hedged=args.include_hedged,
        rel_tol=args.rel_tol,
        abs_tol=args.abs_tol,
    )
    print(json.dumps(report["summary"], indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
