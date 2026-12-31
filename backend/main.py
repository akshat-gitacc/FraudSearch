from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import List, Optional

from backend.comparison.comparator import compare_files


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="FraudSearch Backend Orchestrator")
    subparsers = parser.add_subparsers(dest="command", required=True)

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
