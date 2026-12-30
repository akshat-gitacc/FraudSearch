from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from backend.common_format import common_format as cf

# Contextual synonym map for keys/metrics/hyperparameters that may use different canonical spellings.
SYNONYM_GROUPS: Tuple[Tuple[str, ...], ...] = (
    ("learning_rate", "lr", "initial_learning_rate", "init_lr", "base_lr"),
    ("epochs", "num_epochs", "train_epochs", "max_epochs", "n_epochs"),
    ("batch_size", "bs", "train_batch_size", "mini_batch_size"),
    ("num_layers", "n_layers", "hidden_layers", "e_layers", "d_layers"),
    ("num_heads", "n_heads", "attention_heads"),
    ("hidden_dim", "d_model", "hidden_size", "model_dim"),
    ("embed_dim", "embedding_dim", "d_embed"),
    ("lookback_window_length", "seq_len", "lookback_length", "input_length", "context_length"),
    ("forecast_horizon", "pred_len", "prediction_length", "horizon"),
    ("dropout", "dropout_rate", "drop_prob"),
    ("weight_decay", "l2_reg", "l2_regularization"),
    ("mse", "mean_squared_error"),
    ("mae", "mean_absolute_error"),
    ("rmse", "root_mean_squared_error"),
    ("mape", "mean_absolute_percentage_error"),
    ("accuracy", "acc", "top1_accuracy"),
)

_SYNONYM_CANONICAL: Dict[str, str] = {}
for _group in SYNONYM_GROUPS:
    _root = _group[0]
    for _alias in _group:
        _SYNONYM_CANONICAL[_alias] = _root


@dataclass
class MatchGroup:
    kind: str
    canonical_key: str
    scope: Optional[str]
    paper_entities: List[Dict[str, Any]] = field(default_factory=list)
    code_entities: List[Dict[str, Any]] = field(default_factory=list)
    match_reason: str = "exact"  # exact | alias | synonym | fuzzy | scope_conflict | unmatched
    match_confidence: float = 1.0
    notes: List[str] = field(default_factory=list)


def _synonym_root(key: str) -> str:
    return _SYNONYM_CANONICAL.get(key, key)


def _entity_candidate_keys(entity: Dict[str, Any]) -> List[str]:
    keys: List[str] = []
    ck = entity.get("canonical_key") or ""
    if ck:
        keys.append(ck)
        root = _synonym_root(ck)
        if root not in keys:
            keys.append(root)
    for alias in entity.get("aliases") or []:
        norm = cf.normalize_name(alias)
        if norm and norm not in keys:
            keys.append(norm)
            root = _synonym_root(norm)
            if root not in keys:
                keys.append(root)
    return keys


def _token_jaccard(a: str, b: str) -> float:
    ta = {t for t in a.split("_") if t}
    tb = {t for t in b.split("_") if t}
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def align_entities(
    paper_entities: List[Dict[str, Any]],
    code_entities: List[Dict[str, Any]],
    fuzzy_threshold: float = 0.75,
) -> List[MatchGroup]:
    """Align paper and code entities into MatchGroups using exact, scope, alias/synonym, and fuzzy rules."""
    paper_groups = cf.group_by_comparison_key(paper_entities)
    code_groups = cf.group_by_comparison_key(code_entities)

    matched_paper_keys: set[Tuple[Any, Any, Any]] = set()
    matched_code_keys: set[Tuple[Any, Any, Any]] = set()
    results: List[MatchGroup] = []

    # 1. Exact comparison_key matches: (kind, canonical_key, scope)
    for key, p_ents in paper_groups.items():
        if key in code_groups:
            matched_paper_keys.add(key)
            matched_code_keys.add(key)
            results.append(
                MatchGroup(
                    kind=key[0],
                    canonical_key=key[1],
                    scope=key[2],
                    paper_entities=list(p_ents),
                    code_entities=list(code_groups[key]),
                    match_reason="exact",
                    match_confidence=1.0,
                )
            )

    # 2. Scope conflicts for hyperparameters with identical (kind, canonical_key) but different scopes
    unmatched_paper = {k: v for k, v in paper_groups.items() if k not in matched_paper_keys}
    unmatched_code = {k: v for k, v in code_groups.items() if k not in matched_code_keys}

    for p_key, p_ents in list(unmatched_paper.items()):
        p_kind, p_ck, p_scope = p_key
        if p_kind != "hyperparameter":
            continue
        same_ck_code = [
            (c_key, c_ents)
            for c_key, c_ents in unmatched_code.items()
            if c_key[0] == "hyperparameter" and c_key[1] == p_ck
        ]
        if same_ck_code:
            c_key, c_ents = same_ck_code[0]
            matched_paper_keys.add(p_key)
            matched_code_keys.add(c_key)
            results.append(
                MatchGroup(
                    kind=p_kind,
                    canonical_key=p_ck,
                    scope=p_scope,
                    paper_entities=list(p_ents),
                    code_entities=list(c_ents),
                    match_reason="scope_conflict",
                    match_confidence=0.8,
                    notes=[f"Paper scope '{p_scope}' differs from code scope '{c_key[2]}'."],
                )
            )

    # 3. Alias / synonym matching for remaining unmatched groups
    rem_paper = [
        (k, v) for k, v in paper_groups.items() if k not in matched_paper_keys
    ]
    rem_code = [
        (k, v) for k, v in code_groups.items() if k not in matched_code_keys
    ]

    code_by_alias: Dict[Tuple[str, str], List[Tuple[Tuple[Any, Any, Any], List[Dict[str, Any]]]]] = {}
    for c_key, c_ents in rem_code:
        c_kind = c_key[0]
        seen_c_keys: set[str] = set()
        for ent in c_ents:
            for cand in _entity_candidate_keys(ent):
                if cand not in seen_c_keys:
                    seen_c_keys.add(cand)
                    code_by_alias.setdefault((c_kind, cand), []).append((c_key, c_ents))

    for p_key, p_ents in rem_paper:
        p_kind, p_ck, p_scope = p_key
        p_candidates: List[str] = []
        for ent in p_ents:
            for cand in _entity_candidate_keys(ent):
                if cand not in p_candidates:
                    p_candidates.append(cand)

        best_c: Optional[Tuple[Tuple[Any, Any, Any], List[Dict[str, Any]], str]] = None
        for cand in p_candidates:
            for c_key, c_ents in code_by_alias.get((p_kind, cand), []):
                if c_key in matched_code_keys:
                    continue
                if p_kind == "hyperparameter" and p_scope != c_key[2]:
                    best_c = (c_key, c_ents, "scope_conflict")
                else:
                    best_c = (c_key, c_ents, "synonym")
                    break
            if best_c and best_c[2] == "synonym":
                break

        if best_c is not None:
            c_key, c_ents, reason = best_c
            matched_paper_keys.add(p_key)
            matched_code_keys.add(c_key)
            notes = (
                [f"Matched '{p_ck}' with '{c_key[1]}' via alias/synonym."]
                if reason == "synonym"
                else [f"Matched '{p_ck}' ({p_scope}) with '{c_key[1]}' ({c_key[2]}) via alias with scope difference."]
            )
            results.append(
                MatchGroup(
                    kind=p_kind,
                    canonical_key=p_ck,
                    scope=p_scope,
                    paper_entities=list(p_ents),
                    code_entities=list(c_ents),
                    match_reason=reason,
                    match_confidence=0.85 if reason == "synonym" else 0.7,
                    notes=notes,
                )
            )

    # 4. Token-Jaccard fuzzy matching for structural/method/dataset entities
    fuzzy_kinds = {"component", "method", "dataset"}
    for p_key, p_ents in paper_groups.items():
        if p_key in matched_paper_keys or p_key[0] not in fuzzy_kinds:
            continue
        p_kind, p_ck, p_scope = p_key
        best_score = 0.0
        best_match: Optional[Tuple[Tuple[Any, Any, Any], List[Dict[str, Any]]]] = None
        for c_key, c_ents in code_groups.items():
            if c_key in matched_code_keys or c_key[0] != p_kind:
                continue
            score = _token_jaccard(p_ck, c_key[1])
            if score >= fuzzy_threshold and score > best_score:
                best_score = score
                best_match = (c_key, c_ents)
        if best_match is not None:
            c_key, c_ents = best_match
            matched_paper_keys.add(p_key)
            matched_code_keys.add(c_key)
            results.append(
                MatchGroup(
                    kind=p_kind,
                    canonical_key=p_ck,
                    scope=p_scope,
                    paper_entities=list(p_ents),
                    code_entities=list(c_ents),
                    match_reason="fuzzy",
                    match_confidence=round(min(0.85, best_score), 3),
                    notes=[f"Contextual token match ({best_score:.2f}) between '{p_ck}' and '{c_key[1]}'."],
                )
            )

    # 5. Remaining unmatched paper-only and code-only groups
    for p_key, p_ents in paper_groups.items():
        if p_key not in matched_paper_keys:
            results.append(
                MatchGroup(
                    kind=p_key[0],
                    canonical_key=p_key[1],
                    scope=p_key[2],
                    paper_entities=list(p_ents),
                    code_entities=[],
                    match_reason="unmatched",
                    match_confidence=1.0,
                )
            )

    for c_key, c_ents in code_groups.items():
        if c_key not in matched_code_keys:
            results.append(
                MatchGroup(
                    kind=c_key[0],
                    canonical_key=c_key[1],
                    scope=c_key[2],
                    paper_entities=[],
                    code_entities=list(c_ents),
                    match_reason="unmatched",
                    match_confidence=1.0,
                )
            )

    return results
