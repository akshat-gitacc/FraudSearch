import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend.common_format import common_format as cf
from backend.llm_extraction.groq_client import GroqClientError
from backend.orchestrator import (
    GroqRateLimitError,
    ParsingError,
    PipelineStage,
    RepositoryCloneError,
    run_pipeline,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
SYNTHETIC_PDF = REPO_ROOT / "demo" / "synthetic" / "paper" / "SYNTHETIC_PAPER.pdf"
SYNTHETIC_PARSED = REPO_ROOT / "data" / "parsed_papers" / "SYNTHETIC_PAPER"
SYNTHETIC_REPO_JSON = REPO_ROOT / "demo" / "synthetic" / "TinyNet_parsed.json"
VALID_REPO_URL = "https://github.com/thuml/Koopa/tree/a2e0bb77ec7c1a25e8e0579ba517ffb41358b844"


class FakeGroqClient:
    model = "fake-model"

    def __init__(self, fail_all: bool = False):
        self.fail_all = fail_all

    def complete_json(self, messages):
        if self.fail_all:
            raise GroqClientError("Error code: 429 - rate limit reached")
        system = next((m["content"] for m in messages if m["role"] == "system"), "")
        user = next((m["content"] for m in messages if m["role"] == "user"), "")
        lowered = user.lower()
        candidates = []

        if "ONE research paper chunk" in system:
            cases = [
                ("hyperparameter", "learning_rate", "learning rate of 0.01", {
                    "value": 0.01, "value_type": "number", "unit": None,
                    "comparator": "eq", "value_upper": None, "scope": "training",
                    "symbol": None, "source_context": "training",
                }),
                ("hyperparameter", "batch_size", "batch size of 29", {
                    "value": 29, "value_type": "integer", "unit": None,
                    "comparator": "eq", "value_upper": None, "scope": "training",
                    "symbol": None, "source_context": "training",
                }),
                ("component", "TinyNet", "TinyNet has 3 layers", {
                    "role": "model", "parent": None, "attributes": [],
                }),
                ("dependency", "NumPy", "uses NumPy", {
                    "package": "NumPy", "version": None,
                    "ecosystem": "python", "requirement_type": "runtime",
                }),
                ("metric_result", "accuracy", "91.5 percent accuracy", {
                    "metric": "accuracy", "dataset": "TinyDigits", "model": "TinyNet",
                    "value": 91.5, "unit": "%", "split": "test",
                    "direction": "higher_is_better",
                }),
            ]
        else:
            cases = [
                ("hyperparameter", "learning_rate", "learning_rate: float = 0.01", {
                    "value": 0.01, "value_type": "number", "unit": None,
                    "comparator": "eq", "value_upper": None, "scope": "model",
                    "symbol": None, "source_context": "trainer.py",
                }),
                ("component", "TinyNet", "class TinyNet", {
                    "role": "model", "parent": None, "attributes": [],
                }),
                ("metric_result", "accuracy", "accuracy = 91.5", {
                    "metric": "accuracy", "dataset": "TinyDigits", "model": "TinyNet",
                    "value": 91.5, "unit": "%", "split": "test",
                    "direction": "higher_is_better",
                }),
            ]

        for kind, name, excerpt, details in cases:
            if excerpt.lower() in lowered:
                candidates.append({
                    "kind": kind,
                    "name": name,
                    "aliases": [],
                    "description": None,
                    "confidence": 0.95,
                    "extraction_mode": "direct",
                    "modality": "asserted" if "ONE research paper chunk" in system else None,
                    "evidence_kind": "section" if "ONE research paper chunk" in system else "file",
                    "evidence_excerpt": excerpt,
                    "details": details,
                })
        return {"candidates": candidates}


class TestPipelineOrchestrator(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="fraudsearch_test_"))
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))

    def run_success(self, output_name="run", client=None):
        return run_pipeline(
            SYNTHETIC_PDF,
            VALID_REPO_URL,
            output_dir=self.tmp / output_name,
            source_id="SYNTHETIC_PAPER",
            repo_source_id="SYNTHETIC_TINYNET",
            parsed_paper_dir=SYNTHETIC_PARSED,
            repo_json_path=SYNTHETIC_REPO_JSON,
            groq_client=client or FakeGroqClient(),
            resume=False,
            max_concurrency=1,
        )

    def test_full_pipeline_end_to_end(self):
        result = self.run_success()
        self.assertEqual(result["status"], "COMPLETED", result.get("error"))
        self.assertEqual(cf.validate_report(json.loads(Path(result["paths"]["report"]).read_text())), [])

        # Status tracking records every required stage and persists status.json.
        status = json.loads(Path(result["status_path"]).read_text())
        expected = [
            "QUEUED", "PARSING", "EXTRACTING", "NORMALIZING",
            "COMPARING", "GENERATING_REPORT", "COMPLETED",
        ]
        for stage in expected:
            self.assertIn(stage, status["stages"])
            self.assertEqual(status["stages"][stage]["state"] in {"succeeded", "completed"}, True, stage)
        history_stages = [event["stage"] for event in status["history"]]
        for stage in ["PARSING", "EXTRACTING", "NORMALIZING", "COMPARING", "GENERATING_REPORT"]:
            self.assertIn(stage, history_stages)
        self.assertEqual(status["final_status"], "COMPLETED")

        # Consistent output structure.
        for key in ("status", "manifest", "traceability", "paper_document", "code_document", "report"):
            self.assertTrue(Path(result["paths"][key]).is_file(), key)

        report = json.loads(Path(result["paths"]["report"]).read_text())
        by_kind = {}
        for finding in report["findings"]:
            by_kind.setdefault(finding["key"]["kind"], []).append(finding)
        dep_findings = by_kind.get("dependency", [])
        self.assertEqual(len(dep_findings), 1)
        self.assertEqual(dep_findings[0]["status"], "MATCH")
        self.assertEqual(dep_findings[0]["key"]["canonical_key"], "numpy")
        lr = next(
            f for f in report["findings"]
            if f["key"]["canonical_key"] == "learning_rate"
        )
        self.assertEqual(lr["status"], "MATCH")

        # Traceability carries paper evidence, repo evidence, source file, commit hash and extraction records.
        trace = json.loads(Path(result["paths"]["traceability"]).read_text())
        self.assertEqual(trace["code"]["commit_hash"], "b514733e54b12e76b2ae10594794dfff7dec8cf5")
        self.assertTrue(trace["findings"])
        for entry in trace["findings"]:
            self.assertIn("extraction_records", entry)
            if entry["code"]:
                self.assertEqual(entry["code"]["commit_hash"], "b514733e54b12e76b2ae10594794dfff7dec8cf5")
                self.assertTrue(entry["code"]["evidence"])
                self.assertTrue(all("location" in ev and "excerpt" in ev for ev in entry["code"]["evidence"]))
            if entry["paper"]:
                self.assertTrue(entry["paper"]["evidence"])
                self.assertTrue(all("location" in ev and "excerpt" in ev for ev in entry["paper"]["evidence"]))

        manifest = json.loads(Path(result["paths"]["manifest"]).read_text())
        self.assertEqual(manifest["status"], "COMPLETED")
        self.assertEqual(manifest["inputs"]["repository"]["commit_hash"], "b514733e54b12e76b2ae10594794dfff7dec8cf5")
        self.assertEqual(manifest["paper"]["document_id"], "SYNTHETIC_PAPER")

    def test_invalid_pdf_fails_cleanly(self):
        bad_pdf = self.tmp / "bad.pdf"
        bad_pdf.write_text("not a pdf", encoding="utf-8")
        result = run_pipeline(
            bad_pdf,
            VALID_REPO_URL,
            output_dir=self.tmp / "bad_pdf",
            parsed_paper_dir=SYNTHETIC_PARSED,
            repo_json_path=SYNTHETIC_REPO_JSON,
            groq_client=FakeGroqClient(),
        )
        self.assertEqual(result["status"], "FAILED")
        self.assertEqual(result["error"]["code"], "INVALID_PDF")
        status = json.loads(Path(result["status_path"]).read_text())
        self.assertEqual(status["final_status"], "FAILED")
        self.assertEqual(status["error"]["code"], "INVALID_PDF")
        manifest = json.loads(Path(result["paths"]["manifest"]).read_text())
        self.assertEqual(manifest["status"], "FAILED")
        self.assertIsInstance(manifest["inputs"]["pdf"], dict)
        self.assertIsInstance(manifest["inputs"]["repository"], dict)

    def test_invalid_github_url_fails_cleanly(self):
        result = run_pipeline(
            SYNTHETIC_PDF,
            "https://example.com/not-github/repo",
            output_dir=self.tmp / "bad_url",
            parsed_paper_dir=SYNTHETIC_PARSED,
            repo_json_path=SYNTHETIC_REPO_JSON,
            groq_client=FakeGroqClient(),
        )
        self.assertEqual(result["status"], "FAILED")
        self.assertEqual(result["error"]["code"], "INVALID_GITHUB_URL")

    def test_repository_clone_failure(self):
        with patch(
            "backend.orchestrator.orchestrator._clone_and_parse_repository",
            side_effect=RepositoryCloneError("clone failed", stage="PARSING"),
        ):
            result = run_pipeline(
                SYNTHETIC_PDF,
                VALID_REPO_URL,
                output_dir=self.tmp / "clone_fail",
                parsed_paper_dir=SYNTHETIC_PARSED,
                reuse_parsed_cache=False,
                groq_client=FakeGroqClient(),
            )
        self.assertEqual(result["status"], "FAILED")
        self.assertEqual(result["error"]["code"], "REPOSITORY_CLONE_FAILED")

    def test_repository_parsing_failure(self):
        with patch(
            "backend.orchestrator.orchestrator._clone_and_parse_repository",
            side_effect=ParsingError("repository AST parse failed", stage="PARSING"),
        ):
            result = run_pipeline(
                SYNTHETIC_PDF,
                VALID_REPO_URL,
                output_dir=self.tmp / "parse_fail",
                parsed_paper_dir=SYNTHETIC_PARSED,
                reuse_parsed_cache=False,
                groq_client=FakeGroqClient(),
            )
        self.assertEqual(result["status"], "FAILED")
        self.assertEqual(result["error"]["code"], "PARSING_FAILED")

    def test_groq_rate_limit_failure(self):
        result = self.run_success("rate_limit", client=FakeGroqClient(fail_all=True))
        self.assertEqual(result["status"], "FAILED")
        self.assertEqual(result["error"]["code"], "GROQ_RATE_LIMIT")
        status = json.loads(Path(result["status_path"]).read_text())
        self.assertEqual(status["error"]["code"], "GROQ_RATE_LIMIT")

    def test_incomplete_extraction_marks_partial(self):
        class PartialClient(FakeGroqClient):
            def complete_json(self, messages):
                system = next((m["content"] for m in messages if m["role"] == "system"), "")
                if "ONE Git repository chunk" in system:
                    raise GroqClientError("temporary model timeout")
                return super().complete_json(messages)

        result = self.run_success("partial", client=PartialClient())
        self.assertEqual(result["status"], "PARTIAL", result.get("error"))
        self.assertTrue(result["partial_reasons"])
        self.assertEqual(len(result["partial_reasons"]), len(set(result["partial_reasons"])))
        status = json.loads(Path(result["status_path"]).read_text())
        self.assertEqual(status["final_status"], "PARTIAL")
        self.assertTrue(Path(result["paths"]["report"]).is_file())

    def test_failed_rerun_removes_stale_report_artifacts(self):
        first = self.run_success("rerun")
        self.assertEqual(first["status"], "COMPLETED")
        report_path = Path(first["paths"]["report"])
        trace_path = Path(first["paths"]["traceability"])
        self.assertTrue(report_path.is_file())
        self.assertTrue(trace_path.is_file())

        second = run_pipeline(
            SYNTHETIC_PDF,
            VALID_REPO_URL,
            output_dir=self.tmp / "rerun",
            source_id="SYNTHETIC_PAPER",
            repo_source_id="SYNTHETIC_TINYNET",
            parsed_paper_dir=SYNTHETIC_PARSED,
            repo_json_path=SYNTHETIC_REPO_JSON,
            groq_client=FakeGroqClient(fail_all=True),
            resume=False,
            max_concurrency=1,
        )
        self.assertEqual(second["status"], "FAILED")
        self.assertFalse(report_path.is_file())
        self.assertFalse(trace_path.is_file())
        self.assertFalse(Path(second["paths"]["paper_document"]).is_file())

    def test_schema_validation_failure(self):
        with patch(
            "backend.orchestrator.orchestrator.normalize_extraction",
            return_value={
                "document": {"schema_version": "wrong"},
                "validation_errors": ["schema_version: must be '1.2.0'"],
                "coverage_complete": True,
            },
        ):
            result = self.run_success("schema_fail")
        self.assertEqual(result["status"], "FAILED")
        self.assertEqual(result["error"]["code"], "SCHEMA_VALIDATION_FAILED")

    def test_comparison_failure(self):
        with patch(
            "backend.orchestrator.orchestrator.compare_documents",
            side_effect=RuntimeError("comparison engine exploded"),
        ):
            result = self.run_success("compare_fail")
        self.assertEqual(result["status"], "FAILED")
        self.assertEqual(result["error"]["code"], "COMPARISON_FAILED")

    def test_cli_run_command_help_and_invalid_input(self):
        import contextlib
        import io

        from backend.main import main

        bad_pdf = self.tmp / "missing.pdf"
        with contextlib.redirect_stdout(io.StringIO()):
            code = main([
                "run",
                "--pdf", str(bad_pdf),
                "--repo", VALID_REPO_URL,
                "-o", str(self.tmp / "cli_fail"),
                "--parsed-paper-dir", str(SYNTHETIC_PARSED),
                "--repo-json", str(SYNTHETIC_REPO_JSON),
            ])
        self.assertEqual(code, 1)


if __name__ == "__main__":
    unittest.main()
