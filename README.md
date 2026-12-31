# FraudSearch - Team : y qwen fe

**FraudSearch compares a research paper PDF with a pinned GitHub repository and shows where the paper and the code disagree.**

> FraudSearch is a reading aid. It finds numeric and structural discrepancies and attaches evidence to each one. It does not prove misconduct or intent.

## Live Demo

**Deployed application (Frontend, for further information read [Deployment](#deployment)):** https://fraudsearch-research.vercel.app/

**Demo walkthrough:** https://drive.google.com/file/d/1TbyYx_nyow-IISE3LRUcHsnVHtw3k2q6/view?usp=sharing



**Code walkthrough:** https://drive.google.com/file/d/1zc2r75W94dZgXyxEdySbyHb9kAVDHW-d/view?usp=sharing

**Presentation:** [FraudSearchPPT.pdf](FraudSearchPPT.pdf)

---

## Table of Contents

- [Problem Statement](#problem-statement)
- [Solution](#solution)
- [Architecture](#architecture)
- [How the Pipeline Works](#how-the-pipeline-works)
- [Representative Code Snippets](#representative-code-snippets)
- [Project Structure and File Guide](#project-structure-and-file-guide)
- [Setup Guide](#setup-guide)
- [Running FraudSearch](#running-fraudsearch)
- [Web API](#web-api)
- [Output Format](#output-format)
- [Testing](#testing)
- [Demo Assets](#demo-assets)
- [Deployment](#deployment)
- [Limitations and Notes](#limitations-and-notes)

---

## Problem Statement

Reproducing a research paper is hard because the paper and its public repository describe the same work in different forms.

A paper reports claims in prose, equations, tables, and figures. A repository stores the implementation in source files, configs, scripts, and dependency files. The two often drift apart in ways that are easy to miss:

- A hyperparameter in the paper is different from the value used in code.
- A reported metric value comes from a different split, dataset, model variant, or unit.
- A component, method, or dataset described in the paper is missing from the repository.
- The code implements a component or training setting that the paper never mentions.
- A dependency version or link differs between the two sides.
- A paper reports a value with a bound or range, such as "at most 0.1", while the code uses an exact value.
- A repository has multiple configs or experiment variants, and the paper refers to only one context.

Reading both sides by hand is slow and inconsistent. Simple text search or comparing JSON dumps is not enough because the same fact can be written as `learning_rate`, `lr`, `--lr`, `initial_learning_rate`, or `L`. A metric name may match while its dataset, split, model, or unit does not. A value that is absent cannot be called missing when only part of the repository or paper was inspected.

**FraudSearch solves this by turning both inputs into one shared structured format, matching facts by meaning and context, comparing them with explicit rules, and producing a traceable report.**

---

## Solution

FraudSearch provides an end-to-end verification workflow:

1. **Parse the paper PDF.** Two independent extractors read the paper:
   - **GROBID** for scholarly structure and metadata in TEI XML.
   - **Docling** for document content and layout in DocLang XML.
   The parser validates both outputs and records partial failures instead of discarding the whole document.
2. **Clone and parse the repository at one exact commit.** A versioned URL such as `https://github.com/owner/repo/tree/<commit>` is required. The repository is scanned, Python files are parsed into an AST-based structure, and config/script/dependency files are parsed separately.
3. **Extract facts with an LLM.** The paper and code are split into evidence-bearing chunks. A Groq-hosted model extracts candidate facts with verbatim quotes. Deterministic extractors add candidates from argparse definitions, requirements files, and shell scripts.
4. **Normalize into a Common Structured Format.** Every candidate is checked against its source excerpt. Invalid candidates and candidates without a verifiable quote are rejected. Names and values are canonicalized, duplicate facts are merged, and IDs are assigned.
5. **Match paper entities to code entities.** Matching uses exact keys, scope alignment, aliases and synonyms, metric context, and token similarity. Unmatched items remain separate.
6. **Compare with context-aware rules.** The comparator checks values, units, bounds and ranges, metric splits and datasets, model context, dependency versions, attributes, and coverage.
7. **Generate a report, traceability index, and manifest.** Every finding keeps paper evidence, code evidence, source locations, commit hash, and extraction references. The web UI displays the results in a filterable table with expandable explanations and evidence.

### What gets compared

| Area | Examples | Output category |
|---|---|---|
| Hyperparameters | learning rate, batch size, layers, heads, dropout, warmup, optimizer, seed, ranges and bounds | `NUMERICAL` or `CONFIGURATION` |
| Metrics | accuracy, F1, AUROC, MSE, MAE, RMSE, BLEU, perplexity, with dataset, model, split, unit | `METRIC` |
| Components | layers, modules, classes, blocks, model parts | `STRUCTURAL` |
| Methods | algorithms, training procedures, evaluation procedures | `METHOD` |
| Datasets | dataset names, sources, attributes such as sample count and feature count | `DATASET` |
| Dependencies | package names, versions, ecosystems, requirement types | `DEPENDENCY` |
| Links | code repository, dataset, paper, project pages | `LINK` |

### Finding statuses

| Status | Meaning |
|---|---|
| `MATCH` | Both sides agree after canonicalization and context checks. |
| `PARTIAL_MATCH` | Both sides are related, but context, metadata, or some values differ. |
| `POTENTIAL_MISMATCH` | Both sides describe the same key, but values or important context conflict. |
| `MISSING_IN_CODE` | The paper claims an item and complete repository coverage found no implementation. |
| `MISSING_IN_PAPER` | The repository has an item and complete paper coverage did not find it in the paper. |
| `UNVERIFIABLE` | The comparison cannot be confirmed, often because coverage is incomplete, evidence is weak, or scopes conflict. |
| `NOT_APPLICABLE` | The item exists but the comparison rule does not apply. |

Severity is reported as `INFO`, `LOW`, `MEDIUM`, or `HIGH`. Each finding also has a confidence score from `0` to `1`.

---

## Architecture

### System overview

```mermaid
flowchart LR
    subgraph Client["Browser"]
        UI["React + Vite UI<br/>frontend/src"]
    end

    subgraph Server["FastAPI Server"]
        API["backend/server.py<br/>/api/analyze<br/>/api/runs/{id}<br/>/api/runs/{id}/report"]
        STATIC["Static frontend<br/>frontend/dist"]
    end

    subgraph Orchestrator["Pipeline Orchestrator"]
        ORCH["backend/orchestrator/orchestrator.py"]
        STATUS["Status tracker<br/>status.json"]
        ERRORS["Coded error system"]
    end

    subgraph Inputs["Input Processing"]
        PDF["PDF Parser<br/>Docling + GROBID<br/>validation + storage"]
        GIT["Git Parser<br/>pinned clone<br/>AST + configs"]
    end

    subgraph Extraction["LLM Extraction"]
        CHUNK["Chunker<br/>paper sections/tables<br/>code files/configs"]
        GROQ["Groq client<br/>JSON mode + retries"]
        DET["Deterministic extractors<br/>argparse + requirements + shell"]
        NORM["Normalization<br/>evidence verification<br/>Common Format v1.2.0"]
    end

    subgraph Comparison["Comparison Engine"]
        MATCH["Entity matcher<br/>exact, scope, aliases,<br/>metric context, fuzzy"]
        COMP["Comparator<br/>values, units, metrics,<br/>coverage gates"]
    end

    subgraph Outputs["Run Artifacts"]
        REPORT["comparison_report.json"]
        TRACE["traceability.json"]
        MANIFEST["manifest.json"]
        DOCS["output1.json + output2.json"]
    end

    UI -->|"upload PDF + repo URL"| API
    API --> ORCH
    API --> STATIC
    ORCH --> STATUS
    ORCH --> ERRORS
    ORCH --> PDF
    ORCH --> GIT
    PDF -->|"DocLang/TEI XML"| CHUNK
    GIT -->|"repository JSON"| CHUNK
    CHUNK --> GROQ
    CHUNK --> DET
    GROQ --> NORM
    DET --> NORM
    NORM --> DOCS
    DOCS --> MATCH
    MATCH --> COMP
    COMP --> REPORT
    COMP --> TRACE
    ORCH --> MANIFEST
    REPORT --> API
    REPORT --> UI
```

### Pipeline state machine

```mermaid
flowchart TD
    Q["QUEUED"] --> P["PARSING"]
    P --> E["EXTRACTING"]
    E --> N["NORMALIZING"]
    N --> C["COMPARING"]
    C --> G["GENERATING_REPORT"]
    G --> DONE{"Any partial reasons?"}
    DONE -->|"No"| COMPLETED["COMPLETED"]
    DONE -->|"Yes"| PARTIAL["PARTIAL"]
    P -.->|"invalid PDF / bad URL / clone or parse error"| FAILED["FAILED"]
    E -.->|"Groq API failure / rate limit / extraction error"| FAILED
    N -.->|"schema validation error"| FAILED
    C -.->|"comparison error"| FAILED
    G -.->|"report validation / write error"| FAILED
```

Each stage is persisted in `status.json`. The tracker writes the run state after every change, including stage timestamps, messages, progress, warnings, and the final error record when a run fails.

### Data flow and traceability

```mermaid
flowchart LR
    PDF["Paper PDF"] --> PARSEP["Docling XML<br/>GROBID TEI XML"]
    REPO["GitHub URL at commit"] --> CLONE["Pinned clone"] --> AST["AST + config JSON"]
    PARSEP --> CHUNKS["Paper chunks"]
    AST --> CHUNKC["Code chunks"]
    CHUNKS --> EXTRACTP["LLM candidates"] --> NORMP["Common Format<br/>output1.json"]
    CHUNKC --> EXTRACTC["LLM + deterministic candidates"] --> NORMC["Common Format<br/>output2.json"]
    NORMP --> CMP["Matcher + comparator"]
    NORMC --> CMP
    CMP --> RPT["comparison_report.json"]
    RPT --> TRC["traceability.json<br/>finding -> evidence -> entity -> source"]
    NORMP --> TRC
    NORMC --> TRC
    RPT --> UI["ResultsTable"]
```

The contract between stages is the **Common Structured Format v1.2.0**. The paper document and the code document share one schema. The comparator accepts only validated documents and produces a separate report schema. The full schema rules are documented in [`backend/common_format/SCHEMA.md`](backend/common_format/SCHEMA.md).

---

## How the Pipeline Works

### 1. Input validation and parsing

**Paper side**

- `PDFLoader` checks that the file exists, is a PDF, is readable, and is not encrypted. It computes SHA-256, page count, and file size.
- `DocumentClassifier` chooses a document class: `digital`, `scanned`, or `mixed`.
- `GrobidExtractor` sends the PDF to the GROBID REST API and receives TEI XML.
- `DoclingExtractor` runs Docling locally and produces DocLang XML.
- `ExtractionValidator` checks XML well-formedness and root structure.
- `StorageManager` writes each extractor output separately under `data/parsed_papers/<document_id>/`.
- A failure in one extractor does not stop the other. The parser reports `success`, `partial_success`, or `failed`.

**Repository side**

- `parse_versioned_url` accepts only `https://github.com/<owner>/<repo>/tree/<commit>`. Branch names such as `main` are rejected because they move over time.
- The repository is cloned and checked out at the requested commit.
- `git_loader` scans Python files and config files while excluding `.git`, virtual environments, caches, `node_modules`, `dist`, `build`, datasets, checkpoints, logs, and similar folders.
- `git_parser` parses Python with the `ast` module and extracts functions, classes, arguments, defaults, assignments, calls, literals, imports, control flow, and locations.
- `config_parser` parses `.json`, `.toml`, `.ini`, `.cfg`, `.yaml`, `.yml`, `.sh`, `requirements.txt`, and `README.md`.
- `file_statistics` records how many files and configs were parsed or failed.

### 2. Chunking and extraction

- Paper XML becomes chunks with a `chunk_id`, unit kind, source reference, location, and text. Docling and GROBID sections, paragraphs, tables, and figures are handled with their source locations.
- Repository JSON becomes chunks per file/config/script with file names and line context.
- Each chunk is sent to Groq with a strict JSON prompt for the side being extracted. The prompt asks for a verbatim excerpt for every fact.
- If a model response is truncated because of the token limit, the chunk is split in half recursively and retried.
- Extraction checkpoints store completed chunk results, so interrupted runs can resume without paying for the same chunks again.
- Deterministic extractors add high-confidence candidates for argparse flags, shell script flags, and requirements entries before normalization.

### 3. Normalization

The normalizer converts raw candidates into Common Format entities:

- Every evidence quote is checked against the original chunk text. A quote that does not match is rejected.
- The extracted value or name must appear in the quote.
- Details are validated per entity kind and canonicalized.
- Known names are folded through alias tables, for example `numpy` / `NumPy` / `np`, `sklearn` / `scikit-learn`, and `acc` / `accuracy`.
- Units use canonical spellings such as `%`, `s`, `ms`, `B`, `KB`, `MB`, and `GB`.
- Duplicate entities with the same key and details are merged, with evidence IDs combined.
- Stable IDs are generated for entities and evidence.
- Coverage records discovered, processed, and failed chunks plus any uninspected scope.

If the extraction coverage is incomplete, the pipeline records a partial reason. The comparator uses this coverage to avoid false "missing" findings.

### 4. Matching

The matcher groups entities by `(kind, canonical_key, scope)` and applies these rules in order:

1. **Exact match** on the comparison key.
2. **Scope handling** for hyperparameters:
   - Names such as `learning_rate`, `batch_size`, `epochs`, `optimizer`, and `weight_decay` infer a scope when the LLM leaves it as `other`.
   - A paper scope of `training` and a code scope of `model` are treated as aligned for these training-config keys.
   - Other scope differences become `scope_conflict` findings.
3. **Alias and synonym matching** for remaining groups, using aliases and a synonym table.
4. **Metric context matching** joins metrics by metric name even if dataset or model keys differ. The comparator then checks value, split, unit, dataset, and model context.
5. **Fuzzy matching** with token Jaccard similarity for components, methods, and datasets.
6. **Unmatched groups** remain paper-only or code-only.

Each unmatched code group is consumed once, so one code entity cannot satisfy two unrelated paper entities.

### 5. Comparison rules

- **Hyperparameters**
  - Supports `eq`, `gte`, `lte`, and `range`.
  - Numeric comparisons use configurable relative and absolute tolerances (`1e-4` and `1e-6` by default).
  - Compatible units are converted: time units to seconds, size units to bytes, and percent to a unitless ratio when appropriate.
  - ML strings such as `AdamW`, `torch.optim.AdamW`, and `AdamW()` normalize without merging distinct optimizer or loss names.
  - Runtime config/script values take precedence over argparse defaults.
  - Multiple code variants are narrowed when paper context tokens match one variant.
- **Metrics**
  - Compares value, metric name, dataset, model, split, and unit.
  - A value match with missing or different evaluation context becomes `PARTIAL_MATCH` or `UNVERIFIABLE`, not a full `MATCH`.
- **Dependencies**
  - Package presence is compared. Version operators such as `==` are stripped before comparing pinned versions.
- **Components, methods, datasets**
  - Presence and attributes are compared. Fuzzy matches become `PARTIAL_MATCH`.
- **Coverage gate**
  - `MISSING_IN_CODE` requires complete code coverage.
  - `MISSING_IN_PAPER` requires complete paper coverage.
  - If the needed side is incomplete, the result is `UNVERIFIABLE` with a coverage note.
- **Evidence strength**
  - README, docstring, or dependency-file mentions alone do not prove that a component or method is implemented.

### 6. Report and traceability

The report contains findings with side summaries, evidence snapshots, explanations, severity, confidence, and coverage notes. The orchestrator then builds:

- `status.json`: stage history and final state.
- `manifest.json`: inputs, outputs, parser metadata, coverage, warnings, partial reasons, and error.
- `traceability.json`: for each finding, the paper and code entities, source references, evidence excerpts, locations, commit hash, extraction document paths, and checkpoint paths.

Failures also write a manifest with the same input shape and an error record containing a stable code, stage, message, details, timestamp, and cause.

---

## Project Structure and File Guide

```text
FraudSearch/
├── api/
│   └── index.py
├── backend/
│   ├── main.py
│   ├── server.py
│   ├── common_format/
│   ├── comparison/
│   ├── ingestion/
│   │   ├── git_parser/
│   │   └── pdf_parser/
│   ├── llm_extraction/
│   └── orchestrator/
├── frontend/
│   ├── src/
│   │   └── components/
│   ├── dist/
│   ├── package.json
│   ├── vite.config.ts
│   └── tsconfig.json
├── docker/
│   └── grobid/
│       └── docker-compose.yml
├── demo/
│   ├── synthetic/
│   └── synthetic_suite/
├── tests/
│   ├── comparison/
│   ├── llm_extraction/
│   ├── orchestrator/
│   ├── pdf_parser/
│   └── test_llm_extraction.py
├── data/
│   ├── raw_papers/
│   └── parsed_papers/
├── test_pdf_parser.py
├── app.py
├── requirements.txt
├── requirements-local.txt
├── vercel.json
├── .vercelignore
├── .gitignore
└── README.md
```

### Root files

| File | Purpose |
|---|---|
| `requirements.txt` | Lightweight Python dependencies used by Vercel and the core serverless path: GitPython, Groq SDK, jsonschema, lxml, pypdf, PyYAML, python-dotenv, requests, FastAPI, uvicorn, and python-multipart. |
| `requirements-local.txt` | Full local development dependencies. Includes `requirements.txt`, Docling for high-quality PDF layout extraction, and pytest. |
| `vercel.json` | Vercel build and routing configuration. Builds the Vite frontend, exposes the FastAPI app through `api/index.py`, and enables SPA fallback routing. |
| `.vercelignore` | Keeps local environments, caches, generated data, demos, and tests out of Vercel CLI uploads. |
| `api/index.py` | Vercel Python function entry point. Adds the repository root to `sys.path` and exports the FastAPI `app` from `backend/server.py`. |
| `test_pdf_parser.py` | Small manual runner for the PDF parser. It accepts a PDF path, optional `--document-id`, and optional `--grobid-url`. |
| `app.py` | Empty placeholder file. The real application entry points are `backend/main.py` for CLI and `backend/server.py` for HTTP. |
| `.gitignore` | Ignores environment files, virtual environments, caches, generated parsed PDF/repo artifacts, backend run data, generated demo outputs, and macOS files. |
| `docker/grobid/docker-compose.yml` | Runs the GROBID `0.9.1-crf` container on port `8070`. |

### Backend entry points

| File | Purpose |
|---|---|
| `backend/main.py` | CLI entry point with three commands: `run`, `extract`, and `compare`. Loads `.env`, prints JSON results, and returns non-zero exit codes for failed runs or invalid extraction output. |
| `backend/server.py` | FastAPI bridge for the UI. Validates uploads and repository URLs, starts a background pipeline thread locally, runs the pipeline synchronously on Vercel serverless, returns reports, and serves the built frontend from `frontend/dist`. |

### Common format

| File | Purpose |
|---|---|
| `backend/common_format/common_format.py` | Core schema helpers and canonicalization: name normalization, URL canonicalization, unit normalization, alias tables, entity and metric keys, evidence helpers, coverage completeness, existence-evidence checks, document validation, and report validation. |
| `backend/common_format/schema.json` | JSON Schema for the paper and code documents. |
| `backend/common_format/comparison_report.schema.json` | JSON Schema for the comparison report. |
| `backend/common_format/SCHEMA.md` | Human-readable specification for Common Structured Format v1.2.0, including entity kinds, evidence rules, coverage gates, and validation rules. |

### PDF ingestion

| File | Purpose |
|---|---|
| `backend/ingestion/pdf_parser/pdf_parser.py` | Coordinates PDF loading, classification, independent GROBID and Docling extraction, validation, storage, and overall parse status. |
| `backend/ingestion/pdf_parser/pdf_loader.py` | Validates and loads PDFs. Produces SHA-256, page count, and metadata. Raises `PDFLoadError` for invalid input. |
| `backend/ingestion/pdf_parser/document_classifier.py` | Classifies PDFs as digital, scanned, or mixed using extractable text on sampled pages. |
| `backend/ingestion/pdf_parser/grobid_extractor.py` | Sends the PDF to GROBID and returns TEI XML. Handles HTTP errors and timeouts with `GrobidExtractionError`. |
| `backend/ingestion/pdf_parser/docling_extractor.py` | Runs Docling's local conversion pipeline and returns DocLang XML. Loads Docling lazily so the serverless bundle stays small. |
| `backend/ingestion/pdf_parser/text_extractor.py` | Lightweight pypdf fallback. Converts extractable PDF text into TEI XML when Docling and GROBID are both unavailable, which keeps the Vercel deployment functional for digital PDFs. |
| `backend/ingestion/pdf_parser/extraction_validator.py` | Checks XML well-formedness, expected root elements, and basic content validity. |
| `backend/ingestion/pdf_parser/storage_manager.py` | Creates document directories and saves XML outputs and `extraction_metadata.json`. |
| `backend/ingestion/pdf_parser/README.md` | Component-level documentation and setup notes for the PDF parser. |

### Repository ingestion

| File | Purpose |
|---|---|
| `backend/ingestion/git_parser/git_loader.py` | Validates versioned GitHub URLs, clones repositories, checks out the requested commit, scans files, and builds the intermediate repository JSON with metadata and file statistics. |
| `backend/ingestion/git_parser/git_parser.py` | Converts Python files into AST-based structured data. Extracts classes, functions, parameters, defaults, assignments, calls, imports, decorators, literals, expressions, control flow, and locations. |
| `backend/ingestion/git_parser/config_parser.py` | Parses JSON, TOML, INI/CFG, YAML, shell scripts, requirements files, and Markdown into structured data. |
| `backend/ingestion/git_parser/final_loader.py` | Convenience wrapper that clones, loads, and parses a versioned repository in one call. |

### LLM extraction

| File | Purpose |
|---|---|
| `backend/llm_extraction/chunker.py` | Builds chunks from Docling XML, GROBID XML, and Git parser JSON. Preserves source locations, handles tables and figures, enforces a maximum chunk size, and supports recursive splitting. |
| `backend/llm_extraction/prompts.py` | System prompts and message builders for paper and code extraction. Defines allowed kinds, details, units, and strict JSON response instructions. |
| `backend/llm_extraction/groq_client.py` | Wrapper around the Groq API. Uses JSON mode with fallback, retries transient failures, handles rate-limit waits, extracts JSON from model output, and raises truncation errors for recursive chunk splitting. |
| `backend/llm_extraction/paper_extractor.py` | Runs chunked paper extraction with concurrency, checkpoints, progress callbacks, evidence context, and recursive splitting on truncated responses. |
| `backend/llm_extraction/code_extractor.py` | Runs chunked repository extraction with concurrency, checkpoints, progress callbacks, deterministic candidates, and coverage tracking. |
| `backend/llm_extraction/deterministic_code_extractor.py` | Extracts high-confidence code candidates without the LLM: argparse defaults, requirements dependencies, and shell script flags. |
| `backend/llm_extraction/extraction_pipeline.py` | Normalizes extraction results into Common Format documents. Verifies verbatim evidence and values, validates details, computes canonical keys, deduplicates entities, assigns stable IDs, and tracks coverage. |
| `backend/llm_extraction/__init__.py` | Public extraction exports. |

### Comparison engine

| File | Purpose |
|---|---|
| `backend/comparison/matcher.py` | Aligns paper and code entities. Handles exact keys, scope inference and alignment, alias/synonym matching, metric context joining, fuzzy matching, and unmatched groups. |
| `backend/comparison/normalizer.py` | Comparison-time normalization: unit conversion, ML optimizer/loss/activation string normalization, and selection of effective code config values. |
| `backend/comparison/comparator.py` | Main comparison engine. Applies value, metric, attribute, dependency, link, and structural rules; enforces coverage and evidence-strength rules; produces findings, summary, severity, confidence, and report validation. |
| `backend/comparison/__init__.py` | Public comparison exports. |

### Orchestration

| File | Purpose |
|---|---|
| `backend/orchestrator/orchestrator.py` | Unified pipeline: input validation, parse cache reuse, PDF/repo resolution, extraction, normalization, schema validation, comparison, report generation, traceability, manifest, stale-output cleanup, partial handling, and failure handling. |
| `backend/orchestrator/status.py` | `PipelineStage` enum and `PipelineStatusTracker`. Persists `status.json` atomically after each stage or progress update. |
| `backend/orchestrator/errors.py` | Coded error classes for invalid PDF, invalid GitHub URL, clone failure, parsing failure, Groq rate limit, Groq API failure, extraction failure, schema validation failure, comparison failure, and report generation failure. Also converts unexpected errors to stage-aware errors. |
| `backend/orchestrator/__init__.py` | Public orchestration exports. |

### Frontend

| File | Purpose |
|---|---|
| `frontend/src/App.tsx` | Main page. Contains the hero section, PDF and repository inputs, validation, run submission, status polling, processing overlay, results section, explanatory sections, and footer. |
| `frontend/src/api.ts` | Frontend API client: starts analysis with `FormData`, fetches run state and reports, and validates versioned GitHub URLs to match backend rules. |
| `frontend/src/types.ts` | TypeScript types for findings, report summary, evidence locations, run state, and pipeline stages. |
| `frontend/src/components/ResultsTable.tsx` | Filterable results table. Shows status, category, severity, confidence, paper value, code value, expandable explanation, coverage notes, and evidence snapshots. |
| `frontend/src/components/ProcessingOverlay.tsx` | Modal overlay while a run is active. Shows elapsed time, current stage, animated stage lines, and the uploaded PDF name and repository URL. |
| `frontend/src/components/HeroBackdrop.tsx` | Decorative animated background for the hero section. |
| `frontend/src/components/NeuralBackdrop.tsx` | Decorative node-and-edge background used across the page. |
| `frontend/src/index.css` | Tailwind import, theme tokens, layout styles, animation keyframes, reveal effects, and reduced-motion handling. |
| `frontend/src/main.tsx` | React application mount point. |
| `frontend/package.json` | Frontend scripts and dependencies: React 18, Vite 6, Tailwind CSS 4, and TypeScript. |
| `frontend/vite.config.ts` | Vite configuration. Uses React and Tailwind plugins and proxies `/api` to `http://127.0.0.1:8000` in development. |
| `frontend/tsconfig.json` | Strict TypeScript configuration. |
| `frontend/dist/` | Built frontend files served by FastAPI at `/`. |

---

## Setup Guide

### Prerequisites

- **Python 3.11 or newer** recommended. The project was tested on Python 3.12. Python 3.11 is required for `tomllib`.
- **Node.js 18 or newer** and npm for the frontend.
- **Docker Desktop** for GROBID.
- **Git** on the machine because the repository parser clones GitHub repositories.
- A **Groq API key** from [console.groq.com](https://console.groq.com/).

### 1. Clone the repository

```bash
git clone https://github.com/akshat-gitacc/FraudSearch.git
cd FraudSearch
```

### 2. Create a Python virtual environment

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements-local.txt
```

On Windows PowerShell, activate with:

```powershell
.\.venv\Scripts\Activate.ps1
```

### 3. Start GROBID

From the project root:

```bash
docker compose -f docker/grobid/docker-compose.yml up -d
```

Check that GROBID is alive:

```bash
curl http://localhost:8070/api/isalive
```

Useful commands:

```bash
docker ps
docker logs fraudsearch-grobid
docker compose -f docker/grobid/docker-compose.yml down
```

GROBID is memory intensive. If Docker has a low memory limit, increase Docker Desktop memory. Docling runs locally in Python, so the parser can still produce output from Docling if GROBID is unavailable, but the run may be marked `PARTIAL`.

### 4. Configure environment variables

Create a `.env` file in the project root:

```bash
GROQ_API_KEY=your_groq_api_key_here
GROQ_MODEL=openai/gpt-oss-120b
```

`GROQ_API_KEY` is required for LLM extraction. `GROQ_MODEL` is optional. The default model is `openai/gpt-oss-120b`, and you can override it per run with `--model` or the web server environment.

Do not commit `.env`. It is ignored by `.gitignore`.

### 5. Build the frontend

```bash
cd frontend
npm install
npm run build
cd ..
```

The build writes static files to `frontend/dist/`. FastAPI serves this folder at `/` when it exists.

For frontend development with hot reload:

```bash
cd frontend
npm run dev
```

Vite runs at `http://127.0.0.1:5173` and proxies `/api` requests to `http://127.0.0.1:8000`. Run the backend in a second terminal:

```bash
source .venv/bin/activate
python -m uvicorn backend.server:app --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:5173` during development, or open `http://127.0.0.1:8000` when using the built frontend.

---

## Running FraudSearch

### Option A: Web application

1. Activate the environment and ensure GROBID is running.
2. Build the frontend if you have not done so.
3. Start the server:

```bash
source .venv/bin/activate
python -m uvicorn backend.server:app --host 127.0.0.1 --port 8000
```

4. Open `http://127.0.0.1:8000`.
5. Upload one research paper PDF (up to 60 MB).
6. Paste a versioned GitHub URL:

```text
https://github.com/<owner>/<repo>/tree/<commit>
```

7. Click **Start discrepancy check**. The page shows live stage progress and then the results table.

Interactive API documentation is available at `http://127.0.0.1:8000/docs`.

### Option B: End-to-end CLI

```bash
python -m backend.main run \
  --pdf path/to/paper.pdf \
  --repo "https://github.com/<owner>/<repo>/tree/<commit>" \
  --source-id PAPER_001 \
  --output-dir backend/data/runs/my_run
```

The command prints a JSON result object with the run ID, final status, output paths, summary, coverage, warnings, and error details when a failure occurs.

Useful flags:

| Flag | Purpose |
|---|---|
| `--source-id` | Document ID for the paper. |
| `--repo-source-id` | Document ID for the repository. |
| `--output-dir` | Directory for all run artifacts. |
| `--model` | Groq model override. |
| `--max-tokens` | Maximum tokens per model response. Default is `4096`. |
| `--max-concurrency` | Number of chunks processed in parallel. Default is `3`. |
| `--max-chunk-chars` | Maximum characters per extraction chunk. Default is `6000`. |
| `--no-resume` | Ignore existing extraction checkpoints. |
| `--include-hedged` | Include hedged paper claims such as future work. |
| `--rel-tol` / `--abs-tol` | Numeric comparison tolerances. |
| `--parsed-paper-dir` | Reuse an existing parsed paper directory. |
| `--repo-json` | Reuse an existing parsed repository JSON. |
| `--paper-checkpoint` / `--code-checkpoint` | Seed extraction checkpoints. |
| `--force-parse-pdf` / `--force-parse-repo` | Ignore parsed caches and parse again. |
| `--no-parsed-cache` | Do not reuse parsed caches. |
| `--grobid-url` | GROBID API URL. Default is `http://localhost:8070`. |

### Option C: Run stages separately

Extract from existing parsed XML files:

```bash
python -m backend.main extract \
  --source-type paper \
  --docling-xml data/parsed_papers/PAPER_001/docling/PAPER_001.doclang.xml \
  --grobid-xml data/parsed_papers/PAPER_001/grobid/PAPER_001.tei.xml \
  --output output1.json
```

Compare two canonical documents:

```bash
python -m backend.main compare output1.json output2.json -o comparison_report.json
```

Compare directly with the comparison module:

```bash
python -m backend.comparison.comparator output1.json output2.json -o comparison_report.json
```

Parse a PDF with the manual runner:

```bash
python test_pdf_parser.py path/to/paper.pdf --document-id PAPER_001
```

---

## Web API

The FastAPI server exposes these endpoints:

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/health` | Liveness check. Returns `{"ok": true, "service": "fraudsearch"}`. |
| `POST` | `/api/analyze` | Multipart upload with fields `pdf` and `repo_url`. Validates the PDF and URL, starts a background run, and returns `run_id`, `state`, and `stage`. |
| `GET` | `/api/runs/{run_id}` | Returns current state and stage while running. When finished, returns the report, warnings, partial reasons, summaries, and error. |
| `GET` | `/api/runs/{run_id}/report` | Returns the raw comparison report when it is ready. |
| `GET` | `/` | Serves the built frontend from `frontend/dist/`. |

Upload limits and validation:

- Only `.pdf` filenames are accepted.
- Maximum PDF size is 60 MB.
- The file must start with `%PDF`.
- Repository URLs must match `https://github.com/<owner>/<repo>/tree/<commit>`.

Web runs are stored under `backend/data/web_runs/<run_id>/`.

---

## Output Format

A CLI run writes:

```text
<output-dir>/
├── status.json
├── manifest.json
├── traceability.json
├── paper/
│   ├── parsed/
│   │   ├── extraction_metadata.json
│   │   ├── docling/<document_id>.doclang.xml
│   │   └── grobid/<document_id>.tei.xml
│   ├── extraction_checkpoint.json
│   └── output1.json
├── code/
│   ├── parsed/
│   │   ├── repository_intermediate.json
│   │   └── repository_parsed.json
│   ├── extraction_checkpoint.json
│   └── output2.json
└── report/
    └── comparison_report.json
```

| File | Contents |
|---|---|
| `status.json` | Run state, current stage, stage timestamps, stage details, progress, history, warnings, and error. |
| `manifest.json` | Run ID, status, timestamps, input hashes and URL/commit, output paths, paper/code coverage summaries, parse metadata, comparison summary, warnings, partial reasons, and error. |
| `traceability.json` | Per-finding paper and code evidence, entity IDs, source references, locations, excerpts, commit hash, repository URL, and extraction document/checkpoint paths. |
| `paper/output1.json` | Paper document in Common Structured Format v1.2.0. |
| `code/output2.json` | Code document in Common Structured Format v1.2.0. |
| `paper/extraction_checkpoint.json` | Cached paper extraction results by chunk. Used for resume. |
| `code/extraction_checkpoint.json` | Cached code extraction results by chunk. Used for resume. |
| `report/comparison_report.json` | Final report with findings, summary counts, paper/code metadata, schema version, and engine version. |

The pipeline removes stale report, document, manifest, and traceability outputs at the start of a new run in the same output directory. Parsed inputs and checkpoints are kept so resume still works.

---

## Testing

Activate the virtual environment and run the unit test suite:

```bash
source .venv/bin/activate
python -m unittest discover -s tests -v
```

The suite covers:

- Canonical names, aliases, metric keys, unit conversion, scope alignment, and metric context.
- Evidence verification and deterministic code extraction.
- End-to-end orchestration with fake LLM clients.
- Failure paths: invalid PDF, invalid repository URL, clone failure, parsing failure, rate limits, incomplete extraction, schema validation, and comparison failure.
- Status tracking, traceability, partial reasons, stale output cleanup, and failure manifests.

The live pipeline tests in the demo require a valid `GROQ_API_KEY` and network access for the Groq API and GitHub cloning.

---

## Deployment

### 1. Current deployment architecture

FraudSearch uses a **hybrid deployment** for its free demo.

| Component | Hosting | Responsibility |
|---|---|---|
| Frontend | Vercel | Public React + Vite interface |
| Backend | Local machine | FastAPI, orchestration and comparison |
| PDF parsing | Local machine | Docling |
| Scholarly parsing | Local Docker | GROBID |
| LLM extraction | Groq API | Structured fact extraction |
| Public connectivity | Cloudflare Tunnel | HTTPS access to local FastAPI |

**Live frontend:** https://fraudsearch-research.vercel.app/

The frontend is publicly accessible, but the processing pipeline runs on the developer's computer. Cloudflare Tunnel provides a temporary public HTTPS endpoint through which the frontend communicates with the local backend.

This allows us to retain the complete Docling + GROBID pipeline without paying for cloud compute.

### 2. Why we cannot fully deploy for free

A complete deployment is possible, but running the entire pipeline reliably on free hosting is impractical.

- **Docling:** Requires substantial Python dependencies, native libraries and memory for document conversion and layout analysis.
- **GROBID:** Runs as a separate Java service and has significant memory requirements.
- **Combined resource requirements:** Running FastAPI, Docling and GROBID together exceeds what typical free-tier instances can reliably support.
- **Serverless limitations:** Vercel is not suitable for this long-running, resource-intensive processing workflow. Function execution limits, temporary storage and memory constraints can interrupt analysis.
- **Render:** The existing `render.yaml` provisions Standard instances for both the FastAPI backend and GROBID. This requires paid resources.

Consequently, we use Vercel for the frontend and retain the complete processing stack locally.

### 3. Request flow

```text
User's Browser
      |
      v
Public Vercel Frontend
fraudsearch-research.vercel.app
      |
      | HTTPS API requests
      v
Cloudflare Tunnel
      |
      v
Local FastAPI Backend
localhost:8000
      |
      +------> Docling (local Python)
      |
      +------> GROBID (Docker :8070)
      |
      +------> GitHub Repository Parser
      |
      +------> Groq API
      |
      v
Comparison Engine
      |
      v
Generated Report
      |
      v
Frontend displays results
```

### 4. Local backend setup

The following steps must be completed on the machine hosting the backend.

#### Prerequisites

- Python 3.11+
- Docker Desktop
- Git
- Cloudflare Tunnel (`cloudflared`)
- A valid Groq API key

#### Step 1: Install backend dependencies

From the project root:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
```

#### Step 2: Configure environment variables

Create a `.env` file in the project root:

```env
GROQ_API_KEY=your_groq_api_key
GROQ_MODEL=openai/gpt-oss-120b
GROBID_URL=http://localhost:8070
FRONTEND_ORIGINS=https://fraudsearch-research.vercel.app
```

Replace the API key with your actual Groq key.

Never commit `.env` or expose the API key in frontend code.

#### Step 3: Start GROBID

Run from the project root:

```bash
docker compose -f docker/grobid/docker-compose.yml up -d
```

Verify that GROBID is running:

```bash
curl http://localhost:8070/api/isalive
```

Expected response:

```text
true
```

Check the container if necessary:

```bash
docker ps
docker logs fraudsearch-grobid
```

#### Step 4: Start FastAPI

Activate the virtual environment and run:

```bash
set -a
source .env
set +a

python -m uvicorn backend.server:app --host 0.0.0.0 --port 8000
```

For Windows PowerShell, set the environment variables from `.env` before starting Uvicorn.

Verify the backend:

```bash
curl http://localhost:8000/api/health
```

Expected response:

```json
{"ok":true,"service":"fraudsearch"}
```

The backend is now accessible locally at:

```text
http://localhost:8000
```

#### Step 5: Expose FastAPI using Cloudflare Tunnel

Open a separate terminal and execute:

```bash
cloudflared tunnel --url http://localhost:8000
```

Cloudflare generates a temporary public HTTPS URL, for example:

```text
https://example-name.trycloudflare.com
```

Copy the generated URL.

Keep the tunnel terminal running throughout the demo.

#### Step 6: Connect the Vercel frontend

Open the Vercel dashboard:

1. Select the FraudSearch frontend project.
2. Navigate to Settings → Environment Variables.
3. Add the following variable:

| Variable | Value |
|---|---|
| `VITE_API_BASE_URL` | Your Cloudflare HTTPS tunnel URL |

Example:

```env
VITE_API_BASE_URL=https://example-name.trycloudflare.com
```

Select the **Production** environment and save.

Redeploy the frontend so Vite incorporates the new environment variable into the production build.

The frontend's API client (`frontend/src/api.ts`) automatically uses this variable for analysis requests, status polling and report retrieval.

### 5. Testing the deployment

Once all services are running:

**Backend health check**

Open:

```text
https://your-tunnel-url.trycloudflare.com/api/health
```

Expected response:

```json
{"ok":true,"service":"fraudsearch"}
```

**GROBID health check**

On the developer machine:

```bash
curl http://localhost:8070/api/isalive
```

Expected response: `true`.

**End-to-end test**

1. Open https://fraudsearch-research.vercel.app/.
2. Upload a research paper PDF.
3. Enter a versioned GitHub repository URL pointing to a specific commit.
4. Click **Start discrepancy check**.
5. Verify that the processing stages advance.
6. Wait for the comparison report.
7. Check that findings, evidence and report details are displayed.

### 6. Requirements while using

The following processes must remain active:

| Process | Requirement |
|---|---|
| Docker Desktop | Running |
| GROBID container | Running |
| FastAPI/Uvicorn | Running on port 8000 |
| Cloudflare Tunnel | Running |
| Internet connection | Available |
| Groq API | Accessible with a valid API key |

If the local machine shuts down, FastAPI stops, GROBID becomes unavailable or the tunnel disconnects, the public frontend will no longer be able to complete analysis.

**Important:** Quick Tunnels generate temporary URLs. If the tunnel URL changes, update `VITE_API_BASE_URL` in Vercel and redeploy the frontend.

### 7. Render deployment configuration

The repository also contains:

- `Dockerfile`: Builds the Dockerized FastAPI backend with Docling.
- `render.yaml`: Defines the FastAPI web service and private GROBID service.

These files provide the configuration for a full cloud deployment. Both services currently use paid Standard plans because of their resource requirements.

The Render configuration is retained for future deployment when sufficient hosting resources are available.

## Limitations and Notes

- **FraudSearch is not a verdict.** A mismatch can come from a typo, a rounded paper value, a later code change, a different experiment run, or a missing detail in the paper. Each finding should be read with its evidence.
- **Pinned commits are required.** The repository must be addressed by `/tree/<commit>`, not by a branch name. This keeps the comparison reproducible.
- **Scanned PDFs may extract poorly.** A PDF with no usable text layer gives weaker parsing. Use a digital PDF when possible.
- **GROBID is optional for continued processing but recommended.** If GROBID is down, Docling can still provide input, but the run may be partial.
- **LLM rate limits can stop a run.** Groq rate-limit errors are detected and reported with a dedicated error code. Checkpoint files let a run resume without redoing completed chunks.
- **Coverage matters.** The engine will not report an item as missing when the relevant side has incomplete coverage. It reports `UNVERIFIABLE` with a coverage note instead.
- **Web state is in memory for active runs.** Run files are written to disk, but the FastAPI server keeps live run state in a process-local dictionary. Restarting the server clears polling state for active runs.
- **CORS is configured for local frontend development.** The server allows `http://127.0.0.1:5173` and `http://localhost:5173`. If you deploy a separate frontend origin, update the allowed origins in `backend/server.py`.
- **Hybrid deployment.** The public frontend is at `https://fraudsearch-research.vercel.app/`. The backend runs locally with Docling and GROBID and is exposed through a tunnel. See [Deployment](#deployment).
- **Vercel serverless mode.** On Vercel, the app serves the static frontend and runs the API through `api/index.py`. The serverless mode uses only lightweight dependencies, stores temporary files under `/tmp/fraudsearch`, runs the pipeline synchronously, and falls back to pypdf text extraction plus GitHub archive download when Docling, GROBID, or the git binary are unavailable. The default Vercel function limit is 60 seconds, so large papers and repositories may time out on the free plan.
