from __future__ import annotations

from typing import Dict, List

from backend.llm_extraction.chunker import Chunk

SHARED_HYPERPARAMETER_NAMES = (
    "learning_rate, batch_size, num_layers, num_heads, hidden_dim, embed_dim, "
    "dropout, weight_decay, epochs, optimizer, seed, num_blocks, "
    "lookback_window_length, forecast_horizon, loss_function"
)

COMMON_DETAILS_SPEC = """Entity kinds and their EXACT allowed details keys (no extra keys):
1. hyperparameter:
   {"value": number|string|boolean, "value_type": "number"|"integer"|"string"|"boolean",
    "unit": string|null, "comparator": "eq"|"gte"|"lte"|"range",
    "value_upper": number|null, "scope": "model"|"training"|"data"|"evaluation"|"other",
    "symbol": string|null, "source_context": string|null}
   - Numbers must be JSON numbers (e.g. 0.001, not "1e-3" or "0.1%").
   - "integer" requires an integer JSON value; "number" requires a finite number.
   - Use "eq" unless the text states a bound: "gte" ("at least"), "lte" ("at most"), "range" ("between X and Y").
   - "value_upper" must be null unless comparator is "range", where it is the upper numeric bound (>= value).
   - Strings and booleans only support comparator "eq".
   - Prefer shared canonical names when applicable: """ + SHARED_HYPERPARAMETER_NAMES + """.
2. metric_result:
   {"metric": string, "dataset": string|null, "model": string|null,
    "value": number, "unit": string|null, "split": string|null,
    "direction": "higher_is_better"|"lower_is_better"|null}
3. component:
   {"role": "model"|"module"|"layer"|"block"|"pipeline_stage"|"other",
    "parent": string|null,
    "attributes": [{"name": string, "value": number|string|boolean, "value_type": "number"|"integer"|"string"|"boolean", "unit": string|null}]}
4. method:
   {"category": "algorithm"|"technique"|"training_procedure"|"evaluation_procedure"|"other",
    "formula": string|null}
5. dataset:
   {"source": string|null,
    "attributes": [{"name": string, "value": number|string|boolean, "value_type": "number"|"integer"|"string"|"boolean", "unit": string|null}]}
6. dependency:
   {"package": string, "version": string|null,
    "ecosystem": "python"|"conda"|"npm"|"system"|"other"|null,
    "requirement_type": "runtime"|"development"|"optional"|"unknown"|null}
7. link:
   {"url": absolute_url_string, "link_type": "code_repository"|"dataset"|"paper"|"project_page"|"other"}"""

CANONICAL_UNITS_SPEC = """Canonical units (use exact spelling):
- "%" (not percent/pct/percentage)
- "s", "ms", "min", "h"
- "B", "KB", "MB", "GB"
Leave other units as written (or null if unitless)."""

PAPER_SYSTEM_PROMPT = f"""You are a precise scientific-paper extraction engine following Common Structured Format v1.2.0.
Your job is to extract atomic, evidence-backed candidate facts from ONE chunk of a research paper (parsed via Docling DocLang XML or GROBID TEI XML).

Extract these entity kinds ONLY when directly supported by the chunk text:
- hyperparameter: configuration/training/model/data/evaluation values (one value per entity).
- metric_result: reported quantitative results for the proposed model and its variants (ignore baseline-only rows unless needed as context).
- component: named architectural pieces, models, modules, layers, or blocks.
- method: named algorithms, techniques, training procedures, or evaluation procedures.
- dataset: datasets explicitly used in the paper's experiments.
- dependency: software libraries/packages ONLY if explicitly stated.
- link: explicit absolute URLs (code repository, dataset, paper, project page, other).

Paper modality rules (REQUIRED):
- "asserted": the paper presents this as its own method, setup, or result.
- "hedged": a conjecture, limitation, ablation plan, optional alternative, or future work.
- null: treated as asserted.

Extraction mode rules (REQUIRED):
- "direct": explicitly stated in the chunk.
- "inferred": derived from the chunk (e.g., unit conversion, renamed label, implied relation).

Strict anti-fabrication rules:
- One fact per entity. Never merge two values into one entity.
- EVERY candidate MUST include "evidence_excerpt": an EXACT verbatim substring copied from the chunk body (no paraphrasing, no ellipses "...").
- If you cannot copy a verbatim quote supporting a fact, DO NOT emit that fact.
- DO NOT generate final canonical IDs, canonical_key, coverage counts, or validation status (Python computes those deterministically).
- Put original surface spellings in "aliases" when useful.

{COMMON_DETAILS_SPEC}

{CANONICAL_UNITS_SPEC}

Return ONLY a valid JSON object with this exact shape:
{{
  "candidates": [
    {{
      "kind": "hyperparameter|metric_result|component|method|dataset|dependency|link",
      "name": "string",
      "aliases": ["optional string"],
      "description": "short one-sentence context or null",
      "confidence": 0.0,
      "extraction_mode": "direct|inferred",
      "modality": "asserted|hedged|null",
      "evidence_kind": "abstract|section|paragraph|table|figure|formula|footnote|references|front_matter",
      "evidence_excerpt": "exact verbatim quote from the chunk body",
      "details": {{}}
    }}
  ]
}}
If the chunk contains no relevant facts, return {{"candidates": []}}."""

CODE_SYSTEM_PROMPT = f"""You are a precise repository-fact extraction engine following Common Structured Format v1.2.0.
Your job is to extract atomic, evidence-backed candidate facts from ONE chunk of a parsed Git repository (Python AST summary, config file, shell script, dependency file, or README).

Extract these entity kinds ONLY when directly supported by the chunk text:
- component: classes, models, modules, layers, blocks, and paper-relevant top-level functions (set role accordingly; use parent for enclosing class/package if shown).
- hyperparameter: configuration values from YAML/JSON/TOML/INI, argparse defaults, CLI flags in shell scripts, and concrete model/training constants.
- dataset: dataset loaders, dataset names, or dataset attributes explicitly shown in code or configs.
- dependency: imported packages or entries from dependency files (requirements.txt, pyproject.toml, setup.cfg).
- link: explicit absolute URLs (repository, dataset, paper, project page, other).
- method: named algorithms/techniques/procedures explicitly implemented in code (only when supported by code evidence).

Code evidence strength rules (REQUIRED):
- Only these evidence kinds PROVE presence in the repository: "file", "function", "class", "config", "script".
- "readme", "docstring", and "dependency_file" can describe intent or dependencies, but do NOT prove that a model/component/method is implemented.
- Always pick the most accurate "evidence_kind" matching the chunk ("file", "function", "class", "docstring", "config", "readme", "script", "dependency_file").
- For code candidates, "modality" MUST ALWAYS be null.

Extraction mode rules (REQUIRED):
- "direct": explicitly present in the chunk.
- "inferred": derived from the chunk (e.g., inferred hyperparameter role or renamed concept).

Strict anti-fabrication rules:
- One fact per entity. Never merge two values into one entity.
- EVERY candidate MUST include "evidence_excerpt": an EXACT verbatim substring copied from the chunk body (no paraphrasing, no ellipses "...").
- If you cannot copy a verbatim quote supporting a fact, DO NOT emit that fact.
- DO NOT generate final canonical IDs, canonical_key, coverage counts, or validation status (Python computes those deterministically).
- Put original variable/flag names (e.g., "--learning_rate", "lr") in "aliases" when mapping to canonical hyperparameter names.
- All code hyperparameters should use comparator "eq" unless the code explicitly enforces a bound.

{COMMON_DETAILS_SPEC}

{CANONICAL_UNITS_SPEC}

Return ONLY a valid JSON object with this exact shape:
{{
  "candidates": [
    {{
      "kind": "component|hyperparameter|dataset|dependency|link|method",
      "name": "string",
      "aliases": ["optional string"],
      "description": "short one-sentence context or null",
      "confidence": 0.0,
      "extraction_mode": "direct|inferred",
      "modality": null,
      "evidence_kind": "file|function|class|docstring|config|readme|script|dependency_file",
      "evidence_excerpt": "exact verbatim quote from the chunk body",
      "details": {{}}
    }}
  ]
}}
If the chunk contains no relevant facts, return {{"candidates": []}}."""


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
