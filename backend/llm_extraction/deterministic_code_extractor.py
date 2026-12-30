from __future__ import annotations

import ast
import re
from typing import Any, Dict, List, Optional, Tuple

from backend.llm_extraction.chunker import Chunk

MODEL_SCOPE_HINTS = (
    "hidden",
    "layer",
    "block",
    "head",
    "dim",
    "embed",
    "seg_len",
    "dynamic",
    "enc_in",
    "dec_in",
    "c_out",
    "dropout",
    "activation",
    "kernel",
    "factor",
    "moving_avg",
    "num_",
    "d_model",
    "d_ff",
    "n_heads",
)

TRAINING_SCOPE_HINTS = (
    "lr",
    "learning_rate",
    "epoch",
    "batch",
    "optim",
    "loss",
    "weight_decay",
    "patience",
    "lradj",
    "itr",
    "seed",
    "gpu",
    "is_training",
    "use_amp",
    "warmup",
    "grad",
)

DATA_SCOPE_HINTS = (
    "data",
    "root_path",
    "data_path",
    "features",
    "target",
    "freq",
    "seq_len",
    "label_len",
    "pred_len",
    "split",
    "stride",
    "window",
)

EVALUATION_SCOPE_HINTS = (
    "metric",
    "eval",
    "test",
)

SCRIPT_CONTEXT_KEYS = (
    "model_id",
    "model",
    "data",
    "data_path",
    "seq_len",
    "pred_len",
    "features",
)

FLAG_CANONICAL_ALIASES = {
    "lr": "learning_rate",
    "hidden_layers": "num_layers",
    "train_epochs": "epochs",
    "n_heads": "num_heads",
    "d_model": "hidden_dim",
}


def infer_hyperparameter_scope(name: str) -> str:
    lower = name.lower()
    if any(hint in lower for hint in DATA_SCOPE_HINTS):
        return "data"
    if any(hint in lower for hint in MODEL_SCOPE_HINTS):
        return "model"
    if any(hint in lower for hint in TRAINING_SCOPE_HINTS):
        return "training"
    if any(hint in lower for hint in EVALUATION_SCOPE_HINTS):
        return "evaluation"
    return "other"


def _canonical_flag_name(flag_name: str) -> str:
    cleaned = flag_name.lstrip("-").strip().replace("-", "_")
    return FLAG_CANONICAL_ALIASES.get(cleaned.lower(), cleaned)


def parse_scalar_value(raw_val: Any, type_hint: Optional[str] = None) -> Tuple[Any, str]:
    """Parse a raw CLI/AST scalar into (typed_value, value_type)."""
    if isinstance(raw_val, bool):
        return raw_val, "boolean"
    if isinstance(raw_val, int):
        if type_hint == "float":
            return float(raw_val), "number"
        return raw_val, "integer"
    if isinstance(raw_val, float):
        return raw_val, "number"

    text = str(raw_val).strip()
    lower = text.lower()
    if lower == "true":
        return True, "boolean"
    if lower == "false":
        return False, "boolean"

    if type_hint == "int" or re.fullmatch(r"[+-]?\d+", text):
        try:
            return int(text), "integer"
        except ValueError:
            pass

    if type_hint == "float" or re.fullmatch(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?", text):
        try:
            num = float(text)
            return num, "number"
        except ValueError:
            pass

    return text, "string"


def _find_matching_excerpt(candidates: List[str], chunk_text: str) -> str:
    for item in candidates:
        if item and item in chunk_text:
            return item
    return candidates


def extract_requirements_chunk_candidates(
    chunk: Chunk,
    extracted_data: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """Deterministically extract dependency candidates from requirements.txt."""
    deps = extracted_data.get("dependencies") or []
    rel_path = (chunk.location or {}).get("file") or chunk.source_ref
    candidates: List[Dict[str, Any]] = []
    for raw_dep in deps:
        if not isinstance(raw_dep, str):
            continue
        spec = raw_dep.strip()
        if not spec or spec.startswith("#") or spec.startswith("-"):
            continue
        match = re.match(r"^([A-Za-z0-9_.\-]+)(?:\[[^\]]+\])?\s*([<>=!~].+)?$", spec)
        if not match:
            continue
        package = match.group(1)
        version = match.group(2).strip() if match.group(2) else None
        candidates.append({
            "kind": "dependency",
            "name": package,
            "aliases": [],
            "description": f"Dependency declared in {rel_path}.",
            "confidence": 1.0,
            "extraction_mode": "direct",
            "modality": None,
            "evidence_kind": "dependency_file",
            "evidence_excerpt": spec if spec in chunk.raw_text else package,
            "details": {
                "package": package,
                "version": version,
                "ecosystem": "python",
                "requirement_type": "runtime",
            },
        })
    return candidates[0] if candidates else ""


def extract_sh_chunk_candidates(
    chunk: Chunk,
    extracted_data: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """Deterministically extract hyperparameter candidates from a parsed .sh file."""
    candidates: List[Dict[str, Any]] = []
    parameters = extracted_data.get("parameters") or []
    rel_path = (chunk.location or {}).get("file") or chunk.source_ref

    for param_entry in parameters:
        if not isinstance(param_entry, dict):
            continue
        flags = param_entry.get("flags") or {}
        if not isinstance(flags, dict):
            continue

        context_parts = [f"script={rel_path}"]
        for ctx_key in SCRIPT_CONTEXT_KEYS:
            val = flags.get(f"--{ctx_key}")
            if val is not None:
                context_parts.append(f"{ctx_key}={val}")
        source_context = ", ".join(context_parts)

        for flag, raw_val in flags.items():
            if not isinstance(flag, str) or not flag.startswith("--"):
                continue
            canonical_name = _canonical_flag_name(flag)
            if not canonical_name:
                continue

            typed_val, val_type = parse_scalar_value(raw_val)
            if isinstance(raw_val, bool):
                json_snippet = f'"{flag}": {"true" if raw_val else "false"}'
            else:
                json_snippet = f'"{flag}": "{raw_val}"'

            excerpt = _find_matching_excerpt(
                [json_snippet, f"{flag} {raw_val}", f"{flag}={raw_val}"],
                chunk.raw_text,
            )

            candidates.append({
                "kind": "hyperparameter",
                "name": canonical_name,
                "aliases": [flag] if flag != canonical_name else [],
                "description": f"Shell script CLI flag {flag} in {rel_path}.",
                "confidence": 1.0,
                "extraction_mode": "direct",
                "modality": None,
                "evidence_kind": "script",
                "evidence_excerpt": excerpt,
                "details": {
                    "value": typed_val,
                    "value_type": val_type,
                    "unit": None,
                    "comparator": "eq",
                    "value_upper": None,
                    "scope": infer_hyperparameter_scope(canonical_name),
                    "symbol": None,
                    "source_context": source_context,
                },
            })

    return candidates


def extract_requirements_chunk_candidates(
    chunk: Chunk,
    extracted_data: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """Deterministically extract dependency candidates from requirements.txt."""
    deps = extracted_data.get("dependencies") or []
    rel_path = (chunk.location or {}).get("file") or chunk.source_ref
    candidates: List[Dict[str, Any]] = []
    for raw_dep in deps:
        if not isinstance(raw_dep, str):
            continue
        spec = raw_dep.strip()
        if not spec or spec.startswith("#") or spec.startswith("-"):
            continue
        match = re.match(r"^([A-Za-z0-9_.\-]+)(?:\[[^\]]+\])?\s*([<>=!~].+)?$", spec)
        if not match:
            continue
        package = match.group(1)
        version = match.group(2).strip() if match.group(2) else None
        candidates.append({
            "kind": "dependency",
            "name": package,
            "aliases": [],
            "description": f"Dependency declared in {rel_path}.",
            "confidence": 1.0,
            "extraction_mode": "direct",
            "modality": None,
            "evidence_kind": "dependency_file",
            "evidence_excerpt": spec if spec in chunk.raw_text else package,
            "details": {
                "package": package,
                "version": version,
                "ecosystem": "python",
                "requirement_type": "runtime",
            },
        })
    return candidates


def _safe_literal(expr: Optional[str]) -> Tuple[bool, Any]:
    if expr is None:
        return False, None
    try:
        val = ast.literal_eval(expr)
        if isinstance(val, (int, float, bool, str)):
            return True, val
    except (ValueError, SyntaxError):
        pass
    return False, None


def extract_argparse_chunk_candidates(
    chunk: Chunk,
    file_entry: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """Deterministically extract argparse add_argument defaults from a Python chunk."""
    extracted = file_entry.get("extracted_data") or {}
    calls = extracted.get("function_calls") or []
    rel_path = file_entry.get("relative_path") or (chunk.location or {}).get("file") or "unknown.py"
    line_start = (chunk.location or {}).get("line_start") or 1
    line_end = (chunk.location or {}).get("line_end") or 10**9

    chunk_lines = {line.strip(): line.strip() for line in chunk.raw_text.splitlines()}
    candidates: List[Dict[str, Any]] = []

    for call in calls:
        callable_name = call.get("callable") or ""
        if not callable_name.endswith("add_argument"):
            continue
        call_loc = call.get("location") or {}
        call_line = call_loc.get("start_line")
        if call_line is not None and not (line_start <= call_line <= line_end):
            continue

        pos_args = call.get("positional_arguments") or []
        flag_names: List[str] = []
        for raw_arg in pos_args:
            ok, parsed = _safe_literal(raw_arg)
            if ok and isinstance(parsed, str) and parsed.startswith("-"):
                flag_names.append(parsed)
        if not flag_names:
            continue

        long_flags = [f for f in flag_names if f.startswith("--")]
        primary_flag = long_flags[0] if long_flags else flag_names[0]
        canonical_name = _canonical_flag_name(primary_flag)
        if not canonical_name:
            continue

        kw_map = {
            kw.get("name"): kw.get("value")
            for kw in (call.get("keyword_arguments") or [])
            if isinstance(kw, dict) and kw.get("name")
        }
        if "default" not in kw_map:
            continue

        ok_default, default_val = _safe_literal(kw_map["default"])
        if not ok_default or default_val is None:
            continue

        type_hint = kw_map.get("type")
        typed_val, val_type = parse_scalar_value(default_val, type_hint=type_hint)

        _, help_val = _safe_literal(kw_map.get("help"))
        context_parts = [f"argparse default in {rel_path}"]
        if isinstance(help_val, str) and help_val.strip():
            context_parts.append(f"help={help_val.strip()}")

        line_prefix = f"L{call_line}:" if call_line is not None else "call "
        matching_line = next(
            (line for line in chunk_lines if line.startswith(line_prefix) and "add_argument" in line),
            None,
        )
        if matching_line is None:
            continue

        candidates.append({
            "kind": "hyperparameter",
            "name": canonical_name,
            "aliases": [f for f in flag_names if f != canonical_name],
            "description": f"Argparse default for {primary_flag} in {rel_path}.",
            "confidence": 1.0,
            "extraction_mode": "direct",
            "modality": None,
            "evidence_kind": chunk.unit_kind,
            "evidence_excerpt": matching_line[:4000],
            "details": {
                "value": typed_val,
                "value_type": val_type,
                "unit": None,
                "comparator": "eq",
                "value_upper": None,
                "scope": infer_hyperparameter_scope(canonical_name),
                "symbol": (chunk.location or {}).get("symbol"),
                "source_context": "; ".join(context_parts),
            },
        })

    return candidates


def extract_requirements_chunk_candidates(
    chunk: Chunk,
    extracted_data: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """Deterministically extract dependency candidates from requirements.txt."""
    deps = extracted_data.get("dependencies") or []
    rel_path = (chunk.location or {}).get("file") or chunk.source_ref
    candidates: List[Dict[str, Any]] = []
    for raw_dep in deps:
        if not isinstance(raw_dep, str):
            continue
        spec = raw_dep.strip()
        if not spec or spec.startswith("#") or spec.startswith("-"):
            continue
        match = re.match(r"^([A-Za-z0-9_.\-]+)(?:\[[^\]]+\])?\s*([<>=!~].+)?$", spec)
        if not match:
            continue
        package = match.group(1)
        version = match.group(2).strip() if match.group(2) else None
        candidates.append({
            "kind": "dependency",
            "name": package,
            "aliases": [],
            "description": f"Dependency declared in {rel_path}.",
            "confidence": 1.0,
            "extraction_mode": "direct",
            "modality": None,
            "evidence_kind": "dependency_file",
            "evidence_excerpt": spec if spec in chunk.raw_text else package,
            "details": {
                "package": package,
                "version": version,
                "ecosystem": "python",
                "requirement_type": "runtime",
            },
        })
    return candidates
