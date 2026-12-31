# Common Structured Format v1.2.0

The paper output (`output1`) and the code output (`output2`) use the same JSON
shape. Only `source.source_type` tells them apart (`paper` or `code`). The
discrepancy engine reads both files with the same code and writes a third file:
the comparison report. All three files share one version number.

```
parser output (docling/grobid XML) --LLM--> output1.json (schema.json)
parser output (git JSON)           --LLM--> output2.json (schema.json)
output1.json + output2.json        --engine--> comparison_report.json
                                              (comparison_report.schema.json)
```

## New in 1.2.0

- Separate report contract: `comparison_report.schema.json` and
  `examples/report_example.json`. The validator checks reports too.
- Canonical unit spellings with `normalize_unit`. The validator rejects a known
  unit written in a non-canonical way (for example `"percent"` instead of `"%"`).
- Engine helpers `comparison_key` and `group_by_comparison_key`.
- Exact engine rules: scope equality, duplicate keys, and the coverage gate per
  status direction. `MISSING_IN_CODE` needs complete code coverage only.
  `MISSING_IN_PAPER` needs complete paper coverage only.

### Added in 1.1.0, kept here

- Required `coverage` block and optional `normalization` block.
- Hyperparameter `comparator` and `value_upper`.
- Entity `extraction_mode` and `modality`.
- Evidence `location.symbol` and the evidence kind `docstring`.
- Code evidence strength rule for "missing in code" findings.

## Top level (paper and code documents)

| Field | Type | Required | Meaning |
|---|---|---|---|
| `schema_version` | `"1.2.0"` | yes | Format version. |
| `source` | object | yes | What was parsed. |
| `coverage` | object | yes | What was inspected and what was not. |
| `normalization` | object | no | How the LLM produced this file. |
| `evidence` | array | yes | Raw quotes with locations. It may be empty when no verified fact was extracted; each entity points to evidence it has. |
| `entities` | array | yes | Normalized facts the engine compares. |
| `notes` | string or null | no | Anything useful that does not fit the entities. |

### `source`

| Field | Type | Required | Meaning |
|---|---|---|---|
| `source_type` | `"paper"` or `"code"` | yes | Side of the comparison. |
| `id` | string | yes | Sample id (`PAPER_001`, `Sample1`). |
| `title` | string or null | no | Paper title or repository name. |
| `url` | string or null | no | Paper URL or repository URL. |
| `parser` | `{name, version}` | yes | Parser that made the input (`docling+grobid`, `git-parser`). |
| `source_files` | array of strings | yes | Input files the LLM received. |
| `commit_hash` | string or null | no | Git commit for the code side. Always record it. |
| `extraction_date` | string or null | no | When the parser ran. |

### `coverage`

The extractor reports what it looked at. The counts use the unit named in
`unit` (`files`, `sections`, or `mixed` when both are counted).

| Field | Type | Required | Meaning |
|---|---|---|---|
| `unit` | enum | yes | `files`, `sections` or `mixed`: what the counters count. |
| `items_discovered` | integer >= 0 | yes | Items found in the input. |
| `items_processed` | integer >= 0 | yes | Items the LLM read. `processed + failed <= discovered`. |
| `items_failed` | integer >= 0 | yes | Items that could not be processed. |
| `uninspected_scope` | array of unique strings | yes | Name each file, section, table or page that was not inspected. Use `[]` when none. |
| `warnings` | array of strings | yes | Problems found during extraction. Use `[]` when none. |

Coverage is **complete** when `items_failed == 0`,
`items_processed == items_discovered`, and `uninspected_scope` is empty.
`common_format.coverage_is_complete(coverage)` checks this.

**Coverage gate.** Absence of evidence in a scope that was not inspected is not
evidence of absence.

- `MISSING_IN_CODE` is allowed only when the **code** coverage is complete.
- `MISSING_IN_PAPER` is allowed only when the **paper** coverage is complete.
- When the needed side is not complete, use `UNVERIFIABLE` and say what was not
  inspected in `coverage_note`.

The validator enforces this in the report.

### `normalization`

Records how the normalized file was made. Keep it out of `source` because it
describes the LLM step, not the input.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `llm_model` | string or null | yes | Model name and version, for example `claude-sonnet-4-5`. |
| `normalized_at` | string or null | yes | ISO 8601 date or date-time, for example `2026-12-29T14:05:00Z`. |
| `validation_status` | enum | yes | `pending`, `valid` or `invalid`. |
| `warnings` | array of strings | yes | Non-fatal issues from the LLM step. Use `[]` when none. |

### `evidence`

Evidence is never used for matching. It exists so a finding can show the quote
and location on both sides.

| Field | Type | Meaning |
|---|---|---|
| `id` | string | Unique in the file. Entities refer to it. |
| `kind` | enum | `abstract`, `section`, `paragraph`, `table`, `figure`, `formula`, `footnote`, `references`, `front_matter`, `file`, `function`, `class`, `docstring`, `config`, `readme`, `script`, `dependency_file`. |
| `location` | object | `file`, `symbol`, `section`, `page`, `line_start`, `line_end`, `table`, `figure`. At least one of `file`, `section`, `page`, `line_start`, `table`, `figure` must be non-null. `symbol` is a label, not a locator: it must be null or come with a non-null `file`. |
| `excerpt` | string | Short verbatim quote (1 to 4000 characters). |

Paper evidence uses `section`, `page`, `table`, `figure`. Code evidence uses
`file`, `line_start`, `line_end`, and `symbol` for the qualified name (for
example `Model.forward` or `FourierFilter`).

## Entities

Every entity has these common fields:

| Field | Type | Required | Meaning |
|---|---|---|---|
| `id` | string | yes | Unique in the file. |
| `kind` | enum | yes | One of the seven kinds below. |
| `name` | string | yes | Human-readable label. For `hyperparameter`, use the canonical concept name when one exists (see the list below). |
| `canonical_key` | string | yes | Join key. Must equal the value from the rules below. |
| `aliases` | array of strings | no | Other labels seen in the source (for example `KP`, `--learning_rate`). |
| `description` | string or null | no | One sentence of context. |
| `evidence_ids` | array of strings | yes | One or more ids from `evidence`. |
| `confidence` | number 0..1 | no | LLM confidence. The engine can drop low-confidence entities. |
| `extraction_mode` | `direct` or `inferred` | yes | `direct`: the source states or shows the fact. `inferred`: the LLM derived it (a translation, a relation, a unit change, a computed value). |
| `modality` | `asserted`, `hedged`, or null | no | Paper side only. `asserted`: the paper presents this as its own method or result. `hedged`: a conjecture, limitation, or future-work mention. `null` means `asserted`. Code side must use `null`. |
| `details` | object | yes | Kind-specific fields below. No extra keys. |

How the engine uses these two fields:

- `extraction_mode = inferred` lowers the effective confidence. A finding that
  depends only on inferred facts is reported as lower confidence, or as
  `UNVERIFIABLE` when the inference is not supported by a quote.
- `modality = hedged` entities are skipped by default. A plan stated for future
  work is not a claim about the released code.

### 1. `hyperparameter` - one configuration value

`details`: `value` (number, string or boolean), `value_type`
(`number`, `integer`, `string`, `boolean`), `comparator`, `scope`
(`model`, `training`, `data`, `evaluation`, `other`), optional `unit`,
`value_upper`, `symbol` (paper notation such as `L` or `h`), `source_context`
(for example `Table 2`, `configs/config.yaml:transformer`).

| `comparator` | Meaning | `value_upper` |
|---|---|---|
| `eq` | The value equals the target value. Default for exact numbers, strings and booleans. | Must be `null`. |
| `gte` | The value is a lower bound ("at least 32"). | Must be `null`. |
| `lte` | The value is an upper bound ("at most 100"). | Must be `null`. |
| `range` | The value lies between `value` (lower bound) and `value_upper` ("between 0.001 and 0.01"). | Required number, `>= value`. |

Rules: `gte`, `lte`, and `range` need a numeric `value_type`. Strings and
booleans only support `eq`. A code config value is normally `eq`.

`canonical_key = normalize_name(name)`.

Use these names for common hyperparameters so both sides match:
`learning_rate`, `batch_size`, `num_layers`, `num_heads`, `hidden_dim`,
`embed_dim`, `dropout`, `weight_decay`, `epochs`, `optimizer`, `seed`,
`num_blocks`, `lookback_window_length`, `forecast_horizon`, `loss_function`.
Put the original wording in `aliases`.

### 2. `metric_result` - one reported number

`details`: `metric` (string), `dataset` (string or null), `model` (string or
null), `value` (JSON number), optional `unit`, `split`, `direction`
(`higher_is_better`, `lower_is_better` or null).

`canonical_key = normalize_name(metric)::normalize_name(dataset)::normalize_name(model)`
with null parts left out. Example: `auroc::bank_marketing::saint`.

### 3. `component` - one architectural piece

A class or module in code, or a named block/layer in the paper.
`details`: `role` (`model`, `module`, `layer`, `block`, `pipeline_stage`,
`other`), optional `parent` (canonical key or name of the parent component),
optional `attributes` (array of `{name, canonical_key, value, value_type, unit}`).

`canonical_key = normalize_name(name)`. Example: `KoopmanPredictor` and
`Koopman Predictor` both give `koopman_predictor`.

### 4. `method` - one named technique

A technique, algorithm or procedure that is not a concrete code class
(for example `Dynamic Mode Decomposition`, `contrastive pre-training`).
`details`: `category` (`algorithm`, `technique`, `training_procedure`,
`evaluation_procedure`, `other`), optional `formula`.

`canonical_key = normalize_name(name)`.

### 5. `dataset` - one dataset

`details`: optional `source` (for example `UCI`), optional `attributes`
(same shape as component attributes, for example `num_samples`, `num_features`).

`canonical_key = normalize_name(name)`.

### 6. `dependency` - one library requirement

`details`: `package` (string), `version` (string or null, for example `==2.0.1`),
optional `ecosystem` (`python`, `conda`, `npm`, `system`, `other`),
optional `requirement_type` (`runtime`, `development`, `optional`, `unknown`).

`canonical_key = normalize_name(package)`.

### 7. `link` - one URL

`details`: `url` (absolute URL), `link_type` (`code_repository`, `dataset`,
`paper`, `project_page`, `other`).

`canonical_key = canonical_url(url)`: lowercase scheme and host, drop `www.`,
query, fragment, trailing `/` and a final `.git`.

## Canonical units

`unit` is a string or null. Known units use one canonical spelling.
`common_format.normalize_unit(text)` returns the canonical form. The validator
rejects a known unit written in another way.

| Canonical | Accepted spellings (case-insensitive) |
|---|---|
| `%` | percent, pct, percentage, per cent |
| `s` | sec, secs, second, seconds |
| `ms` | msec, msecs, millisecond, milliseconds |
| `min` | mins, minute, minutes |
| `h` | hr, hrs, hour, hours |
| `B` | byte, bytes |
| `KB` | kb, kilobyte, kilobytes |
| `MB` | mb, megabyte, megabytes |
| `GB` | gb, gigabyte, gigabytes |

Other units (for example `epochs`, `FLOPs`) stay as written. Keep the unit the
source uses. A unit mismatch between both sides is reported by the engine, not
hidden by the schema.

## Code evidence strength rule

A code entity counts as present only when it cites at least one evidence item
of kind `file`, `function`, `class`, `config`, or `script`. Those kinds show
static structure or configuration.

Other kinds can support a description but do not prove presence: `readme`,
`docstring`, `dependency_file`, and all paper kinds. A README line that says
"we implement X" is not an implementation.

`common_format.has_existence_evidence(entity, evidence_by_id)` applies the rule.
It applies to every code entity: components, methods, datasets, and values.

Engine rule for one-sided findings:

1. Check coverage of the side that would need the item. For `MISSING_IN_CODE`,
   that is the code side. For `MISSING_IN_PAPER`, that is the paper side.
2. Count a code entity as present only when `has_existence_evidence` is true.
3. If the needed coverage is incomplete, report `UNVERIFIABLE`.
4. Otherwise report `MISSING_IN_CODE` or `MISSING_IN_PAPER`, show the evidence
   from the side that has the item, and state the coverage in `coverage_note`.

## Canonicalization rules (exact)

Both LLM outputs must use the functions in `common_format.py`.

1. `normalize_name(text)`:
   - ASCII-fold the text.
   - Split CamelCase and acronyms: `KoopmanPredictor` and `TimeVarKP` become
     `koopman_predictor` and `time_var_kp`.
   - Replace every non-alphanumeric run with `_`, collapse `_`, strip `_`,
     lowercase.
2. Values:
   - Numbers are JSON numbers, not strings. Write `0.001`, not `"1e-3"` or
     `"0.1%"`.
   - `value_type` must match the JSON type. `integer` needs an int, not a float.
   - Put scale in `unit` (`"%"`, `"ms"`).
   - Strings are case-sensitive in the stored value. The engine compares
     `string` and `boolean` values case-insensitively.
3. Units: use the canonical spelling from the table above. `normalize_unit`
   maps spelling only; it does not convert between units such as `%` and a
   fraction.
4. One fact per entity. Do not merge two values into one entity.
5. Links: `canonical_url(url)` is the key. Keep the full `url` in `details`.

## Why the format looks like this

- **One schema, two `source_type` values.** The LLM prompt and the engine need
  one contract. Differences between a paper and a repository stay in the data
  (`section`/`table` vs `file`/`line`/`symbol`), not in the schema.
- **Evidence is separate from entities.** Papers and code give quotes, not
  clean records. Separate evidence keeps entities small and typed. Every entity
  points to evidence, so a finding can show proof and the LLM cannot invent a
  value without a quote.
- **Entities are atomic, typed facts.** A discrepancy is then simple:
  structural = same join key exists on one side only; numeric = same join key
  exists on both sides but the value differs. The mismatch class comes from the
  kind, so the engine has no special cases.
- **Deterministic `canonical_key`.** Surface labels differ between the two
  sources (`Koopman Predictor` vs `KoopmanPredictor`, `learning rate` vs
  `--learning_rate`). The key removes that noise before matching. The `name` and
  `aliases` keep the original words for the report.
- **Coverage makes absence honest.** A structural finding says the other side
  has no matching evidence. That claim is only safe when that side was fully
  inspected. `coverage` records the inspected scope, so the engine can downgrade
  to `UNVERIFIABLE` when files or sections are missing.
- **Comparators stop false numeric findings.** A paper bound ("at most 64") is
  not a mismatch against the code value `64`. `comparator` and `value_upper`
  keep bounds as bounds. The engine compares numbers by rule, not by string.
- **Canonical units stop spelling noise.** `"%"` and `"percent"` mean the same
  thing. One spelling keeps equality checks simple and makes unit differences
  visible instead of hidden.
- **`extraction_mode` and `modality` separate evidence from inference and
  plans.** The LLM marks derived facts and hedged statements, so the engine can
  lower confidence or skip them instead of reporting them as paper claims.
- **Code evidence strength.** A class or config value proves code exists. A
  README or docstring only describes intent. The rule keeps marketing text from
  hiding a missing implementation.
- **The report is separate.** Inputs stay pure source data. The engine result
  can be regenerated when the matching rules change, without re-running the LLM.
  The report carries its own evidence snapshots and coverage notes so it can be
  read alone.
- **Seven kinds cover all five samples.** `doclang`/`tei` give sections, tables,
  figures and formulas. The git JSON gives classes, functions, configs, scripts,
  README and requirements. The kinds map to those: architecture text and classes
  become `component`, tables and configs become `hyperparameter` and
  `metric_result`, and so on. Nothing else is needed for the two flag types.
- **Strict validation.** `additionalProperties: false` and required fields stop
  the LLM from dropping provenance or inventing keys. `schema.json` works as an
  LLM structured-output schema and as a contract check.

## How the engine should use it (not built yet)

1. Load both documents. Build evidence maps with `evidence_by_id`.
2. Drop `modality = hedged` entities for the default run.
3. Check `coverage_is_complete` for each side.
4. Build groups with `group_by_comparison_key`. The join key is
   `(kind, canonical_key, scope)` for hyperparameters and
   `(kind, canonical_key, None)` for all other kinds.
   - Scopes must be equal to match. `other` matches only `other`.
   - If the same `(kind, canonical_key)` exists on both sides but no scope is
     equal, the engine reports `UNVERIFIABLE` with a scope note, not a missing
     finding.
   - Duplicate keys stay as separate entities. The engine compares every paper
     and code pair and carries all entity ids in the side summary. Do not merge
     duplicate entities silently.
5. Code-side presence requires `has_existence_evidence`. Ignore a code entity
   that cites only README, docstring, `dependency_file`, or paper evidence when
   deciding presence or numeric equality.
6. Structural findings:
   - Paper group with no present code group: `MISSING_IN_CODE` if code coverage
     is complete, else `UNVERIFIABLE`.
   - Code group with no paper group: `MISSING_IN_PAPER` if paper coverage is
     complete, else `UNVERIFIABLE`.
   - Keep paper-only `link` findings only for `code_repository` links if needed.
7. Numeric findings:
   - `hyperparameter`: same join key. Compare by comparator:
     - `eq`: numeric tolerance from engine config; exact case-insensitive
       compare for `string`/`boolean`.
     - `gte`: flag only when the code value is below the paper lower bound.
     - `lte`: flag only when the code value is above the paper upper bound.
     - `range`: flag only when the code value is outside `[value, value_upper]`.
   - `metric_result`: same join key; compare `value` with tolerance.
   - Units must be equal to compare numbers. If units differ, report a
     `CONFIGURATION` finding with status `UNVERIFIABLE` (or `POTENTIAL_MISMATCH`
     if one side clearly states the same quantity in another unit). Do not
     convert silently.
8. Lower confidence for findings that use `extraction_mode = inferred` entities.
9. Write the report with the rules below. Every finding carries the input
   entity ids, both side summaries, and evidence snapshots from both files.

### Finding statuses

| Status | Meaning |
|---|---|
| `MATCH` | Both sides agree. Severity is normally `INFO`. |
| `PARTIAL_MATCH` | Some parts agree, others do not. |
| `POTENTIAL_MISMATCH` | Evidence looks inconsistent. |
| `MISSING_IN_CODE` | No matching code evidence in a fully inspected code scope. |
| `MISSING_IN_PAPER` | No matching paper evidence in a fully inspected paper scope. |
| `UNVERIFIABLE` | Coverage or evidence is not enough to decide. |
| `NOT_APPLICABLE` | The comparison does not apply. |

### Finding categories

| Category | Used for |
|---|---|
| `NUMERICAL` | Hyperparameter with a numeric value or numeric bound. |
| `CONFIGURATION` | String/boolean hyperparameter, unit mismatch, scope conflict. |
| `STRUCTURAL` | Component presence. |
| `METHOD` | Method presence. |
| `DATASET` | Dataset presence or attributes. |
| `METRIC` | `metric_result` rows. |
| `DEPENDENCY` | Dependency presence. |
| `LINK` | Link presence. |

The category names the aspect of the comparison. The status gives the result.
For example, a matched component is `category = STRUCTURAL`, `status = MATCH`.

## Comparison report (`comparison_report.json`)

The engine writes this file. It follows `comparison_report.schema.json`.
`common_format.validate_report(document)` and the CLI check it.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `schema_version` | `"1.2.0"` | yes | Format version. |
| `comparison_id` | string | yes | Unique report id (for example `CMP_PAPER_001__Sample1`). |
| `generated_at` | string or null | no | ISO 8601 date or date-time. |
| `engine_version` | string or null | no | Engine version that made the report. |
| `paper` | input object | yes | Paper input summary. |
| `code` | input object | yes | Code input summary. |
| `findings` | array | yes | One entry per comparison. |
| `summary` | object | yes | Counts by status. |
| `notes` | string or null | no | Free note, up to 2000 characters. |

### Input summary (`paper`, `code`)

| Field | Type | Required | Meaning |
|---|---|---|---|
| `document_id` | string | yes | `source.id` of the input document. |
| `source_files` | array of strings | yes | `source.source_files` of the input document. |
| `commit_hash` | string or null | yes | Commit hash for code, null for paper. |
| `coverage_complete` | boolean | yes | Result of `coverage_is_complete` for the input. |

### Finding

| Field | Type | Required | Meaning |
|---|---|---|---|
| `id` | string | yes | Unique in the report (`FND_001`). |
| `category` | enum | yes | One of the eight categories above. |
| `status` | enum | yes | One of the seven statuses above. |
| `severity` | enum | yes | `INFO`, `LOW`, `MEDIUM` or `HIGH`. |
| `confidence` | number 0..1 | yes | Engine confidence. Lower it for inferred facts. |
| `key` | object | yes | `{kind, canonical_key, scope}`. `scope` is set for hyperparameters and null for other kinds. |
| `title` | string | yes | Short line for the UI. |
| `explanation` | string | yes | Why the status was chosen. |
| `paper` | side summary or null | yes | Paper entity data. Null when the paper has no such entity. |
| `code` | side summary or null | yes | Code entity data. Null when the code has no such entity. |
| `evidence` | array of snapshots | yes | Evidence copies for both sides. |
| `coverage_note` | string or null | yes | Explains a coverage limit, when one applies. |

A **side summary** has `entity_ids` (non-empty unique list), `name`, `display`
(a short human-readable line, or null), `value` (number, string, boolean or
null), `unit` (string or null), and `source_refs` (non-empty unique list of
evidence ids from that input).

An **evidence snapshot** has `side` (`paper` or `code`), `evidence_id`, `kind`,
`location` (same shape and rules as in the source format), and `excerpt`.

The report format enforces these rules. The validator checks all of them:

1. At least one of `paper` and `code` is an object.
2. `MATCH`, `PARTIAL_MATCH` and `POTENTIAL_MISMATCH` need both sides.
3. `MISSING_IN_CODE` needs a paper side, a null code side, and
   `code.coverage_complete = true`.
4. `MISSING_IN_PAPER` needs a code side, a null paper side, and
   `paper.coverage_complete = true`.
5. Every id in a side's `source_refs` has a matching evidence snapshot with the
   same `side`. A side that is null has no snapshots.
6. `summary.total_findings` equals `len(findings)`. Each status count in
   `summary` equals the number of findings with that status.

## Mapping hints for the LLM

- Paper: `docling`/`grobid` sections and paragraphs -> entities; tables ->
  `metric_result` rows for the proposed model and variants, plus
  `hyperparameter`/`dataset` rows from configuration tables; abstract code URL
  and availability sections -> `link`; datasets mentioned in experiments ->
  `dataset`; named blocks/layers/modules -> `component`; named algorithms and
  training procedures -> `method`. Ignore baseline rows and citation details.
  Set `modality = hedged` for future work, limitations, and conjectures.
- Code: classes and packages -> `component` (nested scope -> `parent`);
  functions that are not methods of a class can be `component` with role
  `module` when they are named in the paper; YAML/JSON configs and argparse
  defaults -> `hyperparameter`; CLI flags in `.sh` scripts -> `hyperparameter`;
  `requirements.txt` and imports -> `dependency`; URL or `code_blocks` in README
  and metadata -> `link`; top-level dataset loaders/names -> `dataset`.
- Use the shared hyperparameter names above whenever they fit.
- Set `comparator` from the wording: "set to" -> `eq`, "at least" -> `gte`,
  "at most" -> `lte`, "between" or "from ... to ..." -> `range`. Code values
  are `eq` unless the code itself enforces a bound.
- Set `extraction_mode = inferred` when the fact is not written in the source
  (a renamed symbol, a converted unit, a computed value). Otherwise use
  `direct`.
- Use the canonical unit spelling. Put the paper's own note in `symbol` or
  `source_context` if it matters.
- Fill `coverage` truthfully. Count the input units, and name every file,
  section, table or page that was not read.

## Validation

```bash
python3 common_format/common_format.py \
  common_format/examples/paper_example.json \
  common_format/examples/code_example.json \
  common_format/examples/report_example.json
```

The script uses only the Python standard library. The CLI detects a report by
its keys and calls `validate_report`; otherwise it calls `validate_document`.
`schema.json` and `comparison_report.schema.json` are JSON Schema draft 2020-12
files for LLM structured output and contract checks. The script adds checks
that JSON Schema cannot express:

- unique ids, resolved `evidence_ids`, and `canonical_key` equality;
- coverage sums (`processed + failed <= discovered`);
- comparator and `value_upper` rules, and canonical unit spelling;
- `symbol` needs `file`, ISO 8601 times, and the code-side `modality = null` rule;
- for reports: one-sided status rules, the coverage gate, evidence snapshot
  completeness, and summary counts that match the findings.

## Versioning

The two schemas and the validator share one version number. Additive changes
(new optional fields, new enum values, new helpers) bump the minor version.
Breaking changes bump the major version. Do not change the meaning of an
existing field inside one major version.
