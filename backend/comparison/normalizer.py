from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from backend.common_format import common_format as cf

# Unit conversion factors to each family's base unit.
_TIME_FACTORS = {
    "ms": 0.001,
    "s": 1.0,
    "min": 60.0,
    "h": 3600.0,
}

_SIZE_FACTORS = {
    "B": 1.0,
    "KB": 1024.0,
    "MB": 1024.0 ** 2,
    "GB": 1024.0 ** 3,
}

_ML_STRING_ALIASES = {
    "adam": "adam",
    "adamoptimizer": "adam",
    "adamw": "adamw",
    "adamwoptimizer": "adamw",
    "sgd": "sgd",
    "sgdoptimizer": "sgd",
    "rmsprop": "rmsprop",
    "adagrad": "adagrad",
    "adadelta": "adadelta",
    "relu": "relu",
    "gelu": "gelu",
    "silu": "silu",
    "swish": "silu",
    "tanh": "tanh",
    "sigmoid": "sigmoid",
    "leakyrelu": "leaky_relu",
    "leaky_relu": "leaky_relu",
    "mse": "mse",
    "mseloss": "mse",
    "l2": "mse",
    "l2loss": "mse",
    "mae": "mae",
    "l1": "mae",
    "l1loss": "mae",
    "crossentropy": "cross_entropy",
    "crossentropyloss": "cross_entropy",
    "cross_entropy": "cross_entropy",
    "bce": "bce",
    "bceloss": "bce",
    "bcewithlogitsloss": "bce_with_logits",
    "cosineannealinglr": "cosine_annealing",
    "cosine": "cosine_annealing",
}


def convert_to_compatible_units(
    p_val: float | int,
    p_unit: Optional[str],
    c_val: float | int,
    c_unit: Optional[str],
) -> Tuple[bool, float, float, Optional[str]]:
    """Convert numeric values to a shared unit when both belong to a known unit family.

    Returns (compatible, converted_p, converted_c, conversion_note).
    """
    pu = cf.normalize_unit(p_unit) if p_unit else None
    cu = cf.normalize_unit(c_unit) if c_unit else None
    if pu == cu:
        return True, float(p_val), float(c_val), None

    if pu in _TIME_FACTORS and cu in _TIME_FACTORS:
        p_sec = float(p_val) * _TIME_FACTORS[pu]
        c_sec = float(c_val) * _TIME_FACTORS[cu]
        return True, p_sec, c_sec, f"Converted {p_val} {pu} and {c_val} {cu} to seconds."

    if pu in _SIZE_FACTORS and cu in _SIZE_FACTORS:
        p_bytes = float(p_val) * _SIZE_FACTORS[pu]
        c_bytes = float(c_val) * _SIZE_FACTORS[cu]
        return True, p_bytes, c_bytes, f"Converted {p_val} {pu} and {c_val} {cu} to bytes."

    # Percentage vs unitless ratio (e.g. 10% vs 0.1)
    if pu == "%" and cu is None and 0.0 <= float(c_val) <= 1.0:
        return True, float(p_val) / 100.0, float(c_val), f"Converted {p_val}% to ratio {float(p_val) / 100.0}."
    if cu == "%" and pu is None and 0.0 <= float(p_val) <= 1.0:
        return True, float(p_val), float(c_val) / 100.0, f"Converted {c_val}% to ratio {float(c_val) / 100.0}."

    return False, float(p_val), float(c_val), None


def normalize_ml_string(raw: Any) -> str:
    """Normalize ML framework/optimizer/loss/activation names without conflating distinct variants."""
    text = str(raw or "").strip()
    if not text:
        return ""
    # Strip trailing call parens if present (e.g. "Adam()")
    text = re.sub(r"\(\s*\)$", "", text).strip()
    # Take the final symbol after dotted module path (e.g. torch.optim.AdamW -> AdamW)
    if "." in text and " " not in text:
        text = text.rsplit(".", 1)[-1]
    key = re.sub(r"[^0-9a-zA-Z]+", "", text).lower()
    return _ML_STRING_ALIASES.get(key, text.lower())


def _context_tokens(entity: Dict[str, Any]) -> set[str]:
    det = entity.get("details") or {}
    text = " ".join(
        str(part)
        for part in (det.get("source_context"), entity.get("description"))
        if part
    ).lower()
    # Extract meaningful dataset/horizon/script identifiers (e.g. etth1, ecl, 48, 96, weather)
    tokens = set(re.findall(r"[a-z]{2,}[a-z0-9_]*|\b(?:pred_len|seq_len|horizon)=\d+", text))
    # Ignore generic boilerplate words
    stop = {"script", "argparse", "default", "training", "model", "data", "custom", "paper", "code", "in", "for", "the", "and"}
    return {t for t in tokens if t not in stop}


def _is_argparse_default(entity: Dict[str, Any]) -> bool:
    ctx = str((entity.get("details") or {}).get("source_context") or "").lower()
    return "argparse default" in ctx


def _is_runtime_config(entity: Dict[str, Any], code_ev_map: Dict[str, Dict[str, Any]]) -> bool:
    for ev_id in entity.get("evidence_ids") or []:
        ev = code_ev_map.get(ev_id)
        if ev and ev.get("kind") in {"script", "config"}:
            return True
    return False


def select_effective_code_entities(
    paper_entities: List[Dict[str, Any]],
    code_entities: List[Dict[str, Any]],
    code_ev_map: Dict[str, Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    """Apply context-scoped filtering and runtime-over-default config precedence."""
    if len(code_entities) <= 1:
        return code_entities, None

    notes: List[str] = []
    selected = list(code_entities)

    # 1. Config precedence: runtime script/config overrides argparse defaults.
    runtime_ents = [e for e in selected if _is_runtime_config(e, code_ev_map)]
    argparse_ents = [e for e in selected if _is_argparse_default(e)]
    if runtime_ents and argparse_ents and len(runtime_ents) < len(selected):
        non_default = [e for e in selected if not _is_argparse_default(e)]
        if non_default:
            selected = non_default
            notes.append("Runtime script/config values take precedence over argparse defaults.")

    # 2. Context-scoped matching: narrow multi-experiment code variants when paper context overlaps.
    p_tokens: set[str] = set()
    for pe in paper_entities:
        p_tokens |= _context_tokens(pe)
    if p_tokens and len(selected) > 1:
        contextual = [e for e in selected if _context_tokens(e) & p_tokens]
        if contextual and len(contextual) < len(selected):
            selected = contextual
            notes.append("Scoped comparison to code variants matching paper experiment context.")

    return selected, (" ".join(notes) if notes else None)
