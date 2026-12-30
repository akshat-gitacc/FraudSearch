from __future__ import annotations

from typing import Dict, List

from backend.llm_extraction.chunker import Chunk

SHARED_HYPERPARAMETER_NAMES = (
    "learning_rate, batch_size, num_layers, num_heads, hidden_dim, embed_dim, "
    "dropout, weight_decay, epochs, optimizer, seed, num_blocks, "
    "lookback_window_length, forecast_horizon, loss_function"
)

COMMON_DETAILS_SPEC = """Allowed details per kind (NO extra keys):
- hyperparameter: {"value": num|str|bool, "value_type": "number"|"integer"|"string"|"boolean", "unit": str|null, "comparator": "eq"|"gte"|"lte"|"range", "value_upper": num|null, "scope": "model"|"training"|"data"|"evaluation"|"other", "symbol": str|null, "source_context": str|null}. JSON numbers only (0.001 not "1e-3"); value_upper is null unless comparator="range"; str/bool use "eq". Prefer names: """ + SHARED_HYPERPARAMETER_NAMES + """.
- metric_result: {"metric": str, "dataset": str|null, "model": str|null, "value": num, "unit": str|null, "split": str|null, "direction": "higher_is_better"|"lower_is_better"|null}
- component: {"role": "model"|"module"|"layer"|"block"|"pipeline_stage"|"other", "parent": str|null, "attributes": [{"name": str, "value": num|str|bool, "value_type": "number"|"integer"|"string"|"boolean", "unit": str|null}]}
- method: {"category": "algorithm"|"technique"|"training_procedure"|"evaluation_procedure"|"other", "formula": str|null}
- dataset: {"source": str|null, "attributes": [<same as component.attributes>]}
- dependency: {"package": str, "version": str|null, "ecosystem": "python"|"conda"|"npm"|"system"|"other"|null, "requirement_type": "runtime"|"development"|"optional"|"unknown"|null}
- link: {"url": absolute_url, "link_type": "code_repository"|"dataset"|"paper"|"project_page"|"other"}"""

CANONICAL_UNITS_SPEC = """Units: "%", "s", "ms", "min", "h", "B", "KB", "MB", "GB" (else as written or null)."""

PAPER_SYSTEM_PROMPT = f"""Extract atomic, evidence-backed facts from ONE research paper chunk (Common Format v1.2.0).
Kinds: hyperparameter (one value/entity), metric_result (proposed model/variants), component, method, dataset, dependency (only if explicit), link (absolute URLs).
Rules:
- modality: "asserted" (own method/setup/result) | "hedged" (conjecture/limitation/optional/future) | null.
- extraction_mode: "direct" (explicit) | "inferred" (derived).
- evidence_excerpt MUST be an EXACT verbatim substring of the chunk body containing the value (no paraphrasing or "..."). Omit any fact without a verbatim quote.
- Put surface spellings in aliases. Do NOT generate IDs, canonical_key, or coverage.

{COMMON_DETAILS_SPEC}
{CANONICAL_UNITS_SPEC}

Return ONLY JSON:
{{"candidates":[{{"kind":"...","name":"...","aliases":[],"description":"str|null","confidence":0.9,"extraction_mode":"direct|inferred","modality":"asserted|hedged|null","evidence_kind":"abstract|section|paragraph|table|figure|formula|footnote|references|front_matter","evidence_excerpt":"verbatim quote","details":{{}}}}]}}
If none, return {{"candidates":[]}}."""

CODE_SYSTEM_PROMPT = f"""Extract atomic, evidence-backed facts from ONE Git repository chunk (Common Format v1.2.0).
Kinds: component (classes/models/modules/layers/blocks/key functions), hyperparameter (configs/constants/defaults), dataset, dependency, link (absolute URLs), method (only if implemented).
Rules:
- modality MUST be null. extraction_mode: "direct" | "inferred".
- evidence_excerpt MUST be an EXACT verbatim substring of the chunk body containing the value (no paraphrasing or "..."). Omit any fact without a verbatim quote.
- Put original flag/var names in aliases. Code hyperparameters use comparator="eq" unless enforcing a bound. Do NOT generate IDs, canonical_key, or coverage.

{COMMON_DETAILS_SPEC}
{CANONICAL_UNITS_SPEC}

Return ONLY JSON:
{{"candidates":[{{"kind":"component|hyperparameter|dataset|dependency|link|method","name":"...","aliases":[],"description":"str|null","confidence":0.9,"extraction_mode":"direct|inferred","modality":null,"evidence_kind":"file|function|class|docstring|config|readme|script|dependency_file","evidence_excerpt":"verbatim quote","details":{{}}}}]}}
If none, return {{"candidates":[]}}."""


def build_paper_extraction_messages(chunk: Chunk) -> List[Dict[str, str]]:
    user_content = (
        f"Chunk ID: {chunk.chunk_id}\n"
        f"Unit Kind: {chunk.unit_kind}\n"
        f"Source Ref: {chunk.source_ref}\n\n"
        f"{chunk.text}\n\n"
        "Extract all supported candidate facts from the chunk above as JSON."
    )
    return [
        {"role": "system", "content": PAPER_SYSTEM_PROMPT},
        {"role": "user", "content": user_content},
    ]


def build_code_extraction_messages(chunk: Chunk) -> List[Dict[str, str]]:
    user_content = (
        f"Chunk ID: {chunk.chunk_id}\n"
        f"Unit Kind: {chunk.unit_kind}\n"
        f"Source Ref: {chunk.source_ref}\n\n"
        f"{chunk.text}\n\n"
        "Extract all supported candidate facts from the chunk above as JSON."
    )
    return [
        {"role": "system", "content": CODE_SYSTEM_PROMPT},
        {"role": "user", "content": user_content},
    ]
