# PDF Parser

## Overview

The PDF Parser is a document ingestion component of FraudSearch. It extracts structured content from research paper PDFs using two independent extraction engines:

- **GROBID** – extracts scholarly document structure and metadata into native TEI XML.
- **Docling** – extracts document content and layout into native DocLang XML.

Both extraction pipelines run independently. A failure in one extractor does not prevent the other from running.

The component validates the generated XML, stores the outputs separately, and maintains an operational extraction manifest for each document.

### Key Features

- PDF file validation and loading.
- SHA-256 source-file hashing.
- Classification of PDFs as digital, scanned, or mixed.
- Independent GROBID and Docling extraction.
- XML well-formedness and root-element validation.
- Separate storage of native extraction outputs.
- Per-document extraction metadata and error tracking.
- Partial-success handling when only one extractor succeeds.

## Architecture

```text
                 Research Paper PDF
                         |
                         v
                    PDF Parser
                    (Orchestrator)
                         |
              +----------+----------+
              |                     |
              v                     v
          PDF Loader         Document Classifier
              |                     |
              +----------+----------+
                         |
              +----------+----------+
              |                     |
              v                     v
        GROBID Extractor       Docling Extractor
              |                     |
              v                     v
           TEI XML              DocLang XML
              |                     |
              +----------+----------+
                         |
                         v
                Extraction Validator
                         |
                         v
                  Storage Manager
                         |
                         v
              Parsed Document Storage
```

### Module Responsibilities

| Module | Responsibility |
|---|---|
| `pdf_parser.py` | Main orchestrator. Coordinates loading, classification, extraction, validation, storage, and overall status calculation. |
| `pdf_loader.py` | Validates PDF existence, extension, size, signature, encryption, and page count. Computes the SHA-256 hash and returns loaded PDF metadata. |
| `document_classifier.py` | Classifies documents as digital, scanned, or mixed using selectable text extracted from individual pages. |
| `grobid_extractor.py` | Communicates with the GROBID REST API and retrieves native TEI XML. |
| `docling_extractor.py` | Uses Docling's document conversion pipeline to produce native DocLang XML. |
| `extraction_validator.py` | Checks XML well-formedness, expected root elements, and basic output validity. |
| `storage_manager.py` | Creates document-specific output directories and saves XML files and extraction manifests. |

## Technology Stack

- Python
- Docling
- GROBID
- Docker and Docker Compose
- pypdf
- lxml
- requests

## Setup

### 1. Create and activate a virtual environment

Run the following commands from the FraudSearch project root:

```bash
python3 -m venv .venv
source .venv/bin/activate
```

### 2. Install Python dependencies

```bash
pip install --upgrade pip
pip install -r requirements.txt
```

The PDF parser uses the following direct dependencies:

| Dependency | Purpose |
|---|---|
| `docling` | Document conversion, layout analysis, and OCR. |
| `requests` | Communication with the GROBID REST API. |
| `lxml` | XML parsing and validation. |
| `pypdf` | PDF loading and page-level text extraction. |

Use the versions pinned in the project's `requirements.txt` to maintain a consistent environment.

## GROBID Setup

GROBID runs as a Docker container and exposes its REST API on port `8070`.

### 1. Start GROBID

From the FraudSearch project root:

```bash
docker compose -f docker/grobid/docker-compose.yml up -d
```

### 2. Verify the container

```bash
docker ps
```

### 3. Check the GROBID health endpoint

```bash
curl http://localhost:8070/api/isalive
```

A successful response indicates that the GROBID service is available.

### 4. Stop GROBID

```bash
docker compose -f docker/grobid/docker-compose.yml down
```

### Docker Desktop Memory Considerations

Docling and GROBID are resource-intensive document-processing tools. On systems with limited RAM, Docker Desktop may need an increased memory allocation to run GROBID reliably alongside the Python environment.

During local testing on an 8 GB RAM Mac, allocating approximately 5 GB to Docker Desktop allowed the GROBID container to run successfully.

This is an observed working configuration, not a guaranteed minimum requirement. Actual resource requirements depend on the system and document-processing workload.

## Running the PDF Parser

The manual integration runner is located at the FraudSearch project root:

```text
test_pdf_parser.py
```

### Basic usage

Supply the input PDF path:

```bash
python3 test_pdf_parser.py data/raw_papers/sample.pdf
```

If no document ID is provided, one is generated automatically.

### Specify a document ID

```bash
python3 test_pdf_parser.py data/raw_papers/sample.pdf \
    --document-id PAPER_001
```

### Specify a custom GROBID URL

```bash
python3 test_pdf_parser.py data/raw_papers/sample.pdf \
    --document-id PAPER_001 \
    --grobid-url http://127.0.0.1:8070
```

### Available command-line arguments

| Argument | Required | Default | Description |
|---|---|---|---|
| `pdf_path` | Yes | None | Path to the input PDF. |
| `--document-id` | No | Automatically generated | Custom document identifier. |
| `--grobid-url` | No | `http://127.0.0.1:8070` | GROBID service URL. |

The runner prints the extraction result as formatted JSON, including:

- Document ID.
- Overall processing status.
- Source PDF path.
- Output directory.
- Manifest location.
- Individual extractor statuses.
- XML validation results.
- Extraction errors, if any.

**Note:** GROBID must be running before executing the parser if GROBID extraction is expected to succeed. Docling runs independently of GROBID availability.

## Output Structure

Each processed document receives its own output directory under:

```text
data/parsed_papers/
```

Example:

```text
data/
└── parsed_papers/
    └── PAPER_001/
        ├── extraction_metadata.json
        ├── grobid/
        │   └── PAPER_001.tei.xml
        └── docling/
            └── PAPER_001.doclang.xml
```

### Output Files

| File | Description |
|---|---|
| `extraction_metadata.json` | Operational manifest containing source information, classification results, extraction statuses, validation results, timestamps, tool versions, and errors. |
| `grobid/*.tei.xml` | Native TEI XML output generated by GROBID. |
| `docling/*.doclang.xml` | Native DocLang XML output generated by Docling. |

The original PDF is not duplicated in the parsed output directory. It remains in the raw paper storage location.

### Extraction Manifest

The `extraction_metadata.json` file tracks the processing lifecycle of each document.

It includes the following information:

**Document Information**

- Document ID.
- Original PDF filename and source path.
- File size.
- Page count.
- SHA-256 hash.

**Document Classification**

- Classification status.
- Classification result: `digital`, `scanned`, or `mixed`.
- Number of pages containing selectable text.
- Number of pages without sufficient selectable text.
- Per-page character counts.
- Minimum character threshold used.
- Classification error, if applicable.

**Extraction Information**

- Overall processing status.
- GROBID and Docling extraction statuses.
- Relative output paths.
- XML validation results.
- Extracted character counts.
- Warnings and errors.
- Extraction start and completion timestamps.
- Relevant tool and service versions.

The manifest is an operational record. Academic content and metadata remain in the native XML files.

## Processing Statuses

The parser supports three overall processing statuses:

| Status | Meaning |
|---|---|
| `success` | Both GROBID and Docling extraction completed successfully and passed validation. |
| `partial_success` | At least one extractor succeeded, while the other failed or produced invalid output. |
| `failed` | Neither extraction pipeline completed successfully. |

The two extraction engines are handled independently.

For example, GROBID may fail on an image-only scanned PDF while Docling successfully extracts its content through OCR. Such a document can still receive `partial_success`.

PDF loading failures occur before extraction and are raised as loading errors.

## Document Classification

The classifier uses selectable text obtained from each PDF page through pypdf.

The current default threshold is **20 characters per page**.

| Classification | Condition |
|---|---|
| `digital` | Every page meets the selectable-text threshold. |
| `scanned` | No page meets the selectable-text threshold. |
| `mixed` | Some pages meet the threshold and others do not. |

Classification is used for document diagnostics and manifest reporting. It does not reject scanned PDFs or determine whether either extraction engine should run.

The classification is heuristic: a page with insufficient selectable text may be blank or image-based, and the result alone does not prove that a document is scanned.

## Testing

### 1. Run automated tests

From the FraudSearch project root:

```bash
python3 -m unittest discover \
    -s tests/pdf_parser \
    -p "test_*.py" \
    -v
```

The current automated test suite covers:

- Digital PDF classification.
- Scanned PDF classification.
- Mixed PDF classification.
- Mixed-document page coverage checks.
- Scanned-document page coverage checks.

### 2. Run the manual integration test

Start GROBID first, then run:

```bash
python3 test_pdf_parser.py data/raw_papers/sample.pdf
```

The integration test exercises the actual:

- PDF loading.
- Document classification.
- GROBID extraction.
- Docling extraction.
- XML validation.
- Output storage and manifest generation.

The automated unit tests use isolated test inputs and mocks where appropriate. They do not replace end-to-end integration testing against the actual extraction engines.

## Storage and Version Control

Generated PDFs and extraction outputs are local runtime data and should not be committed to Git.

The following directories are retained in the repository using `.gitkeep` files:

```text
data/raw_papers/
data/parsed_papers/
```

The actual PDF files, generated XML files, manifests, and other extraction artifacts are excluded through `.gitignore`.

## Current Scope and Design Decisions

- GROBID and Docling outputs are stored in their respective native XML formats.
- The two extraction outputs are not merged into a common schema.
- No reconciliation or comparison engine is included.
- No LLM-based extraction or post-processing is performed.
- Document classification is diagnostic and does not reject scanned documents.
- Academic metadata is retained in the native extraction outputs.
- The manifest is reserved for operational processing metadata.
