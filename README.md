# FraudSearch

FraudSearch compares a research paper PDF with a versioned GitHub repository. It flags numeric discrepancies (different values) and structural discrepancies (items claimed in the paper but missing from the code, or the reverse).

## End-to-end CLI

```bash
python -m backend.main run \
  --pdf data/raw_papers/sample.pdf \
  --repo "https://github.com/thuml/Koopa/tree/a2e0bb77ec7c1a25e8e0579ba517ffb41358b844" \
  --source-id PAPER_001 \
  --output-dir backend/data/runs/demo_koopa
```

Optional flags:

- `--model` and `--max-tokens` select the Groq model and response limit.
- `--parsed-paper-dir` and `--repo-json` reuse existing parsed inputs.
- `--paper-checkpoint` and `--code-checkpoint` seed extraction checkpoints.
- `--no-parsed-cache`, `--force-parse-pdf`, `--force-parse-repo` control cache reuse.

## Output structure

```
<output-dir>/
  status.json                 # stage history and final state (COMPLETED, PARTIAL, FAILED)
  manifest.json               # inputs, outputs, coverage, warnings, error
  traceability.json           # per-finding paper/code evidence, source refs, commit hash, extraction records
  paper/
    parsed/                   # parsed Docling/GROBID XML and metadata
    extraction_checkpoint.json
    output1.json              # Common Format paper document
  code/
    parsed/                   # parsed repository JSON
    extraction_checkpoint.json
    output2.json              # Common Format code document
  report/
    comparison_report.json    # final comparison report
```

## Existing commands

```bash
python -m backend.main extract --source-type paper --docling-xml ... --grobid-xml ... --output output1.json
python -m backend.main compare output1.json output2.json -o comparison_report.json
```

## Tests

```bash
python -m unittest discover -s tests -v
```
