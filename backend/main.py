from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import List, Optional

from backend.comparison.comparator import compare_files
from dotenv import load_dotenv

load_dotenv()


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="FraudSearch Backend Orchestrator")
    subparsers = parser.add_subparsers(dest="command", required=True)

    run_parser = subparsers.add_parser(
        "run",
        help="Run the complete FraudSearch workflow on a PDF and a versioned GitHub repository.",
    )
    run_parser.add_argument("--pdf", required=True, help="Path to the research paper PDF.")
    run_parser.add_argument(
        "--repo",
        required=True,
        help="Versioned GitHub URL: https://github.com/<owner>/<repo>/tree/<commit>",
    )
    run_parser.add_argument("-o", "--output-dir", default=None, help="Directory for all pipeline outputs.")
    run_parser.add_argument("--source-id", default=None, help="Paper document id (for example PAPER_001).")
    run_parser.add_argument("--repo-source-id", default=None, help="Repository document id.")
    run_parser.add_argument("--model", default=None, help="Groq model override.")
    run_parser.add_argument("--max-tokens", type=int, default=4096, help="Max tokens per Groq response.")
    run_parser.add_argument("--max-concurrency", type=int, default=3)
    run_parser.add_argument("--max-chunk-chars", type=int, default=6000)
    run_parser.add_argument("--no-resume", action="store_true", help="Ignore extraction checkpoints.")
    run_parser.add_argument("--include-hedged", action="store_true", help="Include hedged paper claims.")
    run_parser.add_argument("--rel-tol", type=float, default=1e-4)
    run_parser.add_argument("--abs-tol", type=float, default=1e-6)
    run_parser.add_argument("--parsed-paper-dir", default=None, help="Reuse an existing parsed paper directory.")
    run_parser.add_argument("--repo-json", default=None, help="Reuse an existing parsed repository JSON.")
    run_parser.add_argument("--paper-checkpoint", default=None, help="Seed checkpoint for paper extraction.")
    run_parser.add_argument("--code-checkpoint", default=None, help="Seed checkpoint for code extraction.")
    run_parser.add_argument("--force-parse-pdf", action="store_true", help="Ignore parsed PDF cache.")
    run_parser.add_argument("--force-parse-repo", action="store_true", help="Ignore parsed repository cache.")
    run_parser.add_argument("--no-parsed-cache", action="store_true", help="Do not reuse parsed caches.")
    run_parser.add_argument("--grobid-url", default="http://localhost:8070")

    cmp_parser = subparsers.add_parser(
        "compare",
        help="Compare canonical paper JSON (output1.json) and code JSON (output2.json).",
    )
    cmp_parser.add_argument("paper_json", help="Path to canonical paper JSON.")
    cmp_parser.add_argument("code_json", help="Path to canonical code JSON.")
    cmp_parser.add_argument("-o", "--output", default=None, help="Output path for comparison_report.json.")
    cmp_parser.add_argument("--include-hedged", action="store_true", help="Include hedged paper claims.")
    cmp_parser.add_argument("--rel-tol", type=float, default=1e-4, help="Relative tolerance for numeric comparison.")
    cmp_parser.add_argument("--abs-tol", type=float, default=1e-6, help="Absolute tolerance for numeric comparison.")

    ext_parser = subparsers.add_parser(
        "extract",
        help="Run LLM extraction and normalization into Common Structured Format v1.2.0.",
    )
    ext_parser.add_argument("--source-type", choices=("paper", "code"), default=None)
    ext_parser.add_argument("--input", dest="input_path", default=None)
    ext_parser.add_argument("--docling-xml", default=None)
    ext_parser.add_argument("--grobid-xml", default=None)
    ext_parser.add_argument("--output", dest="output_path", default=None)
    ext_parser.add_argument("--checkpoint", dest="checkpoint_path", default=None)
    ext_parser.add_argument("--source-id", default=None)
    ext_parser.add_argument("--model", default=None)
    ext_parser.add_argument("--max-concurrency", type=int, default=3)
    ext_parser.add_argument("--no-resume", action="store_true")

    args = parser.parse_args(argv)

    if args.command == "run":
        from backend.orchestrator.orchestrator import run_pipeline

        result = run_pipeline(
            pdf_path=args.pdf,
            repo_url=args.repo,
            output_dir=args.output_dir,
            source_id=args.source_id,
            repo_source_id=args.repo_source_id,
            model=args.model,
            max_tokens=args.max_tokens,
            resume=not args.no_resume,
            max_concurrency=args.max_concurrency,
            max_chunk_chars=args.max_chunk_chars,
            include_hedged=args.include_hedged,
            rel_tol=args.rel_tol,
            abs_tol=args.abs_tol,
            parsed_paper_dir=args.parsed_paper_dir,
            repo_json_path=args.repo_json,
            paper_checkpoint=args.paper_checkpoint,
            code_checkpoint=args.code_checkpoint,
            force_parse_pdf=args.force_parse_pdf,
            force_parse_repo=args.force_parse_repo,
            reuse_parsed_cache=not args.no_parsed_cache,
            grobid_url=args.grobid_url,
        )
        print(json.dumps(result, indent=2))
        return 0 if result["status"] in {"COMPLETED", "PARTIAL"} else 1

    if args.command == "compare":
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

    if args.command == "extract":
        from backend.llm_extraction.extraction_pipeline import run_extraction_pipeline

        result = run_extraction_pipeline(
            input_path=args.input_path,
            source_type=args.source_type,
            docling_xml=args.docling_xml,
            grobid_xml=args.grobid_xml,
            output_path=args.output_path,
            checkpoint_path=args.checkpoint_path,
            source_id=args.source_id,
            model=args.model,
            max_concurrency=args.max_concurrency,
            resume=not args.no_resume,
        )
        print(json.dumps(result, indent=2))
        return 0 if result["validation_status"] == "valid" else 1

    return 1


if __name__ == "__main__":
    sys.exit(main())
