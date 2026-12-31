from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from backend.common_format import common_format as cf
from backend.ingestion.git_parser.config_parser import parse_config_file
from backend.llm_extraction import (
    GroqClient,
    GroqClientError,
    chunk_git_json,
    chunk_paper_inputs,
    extract_json_object,
    normalize_extraction,
    run_extraction_pipeline,
    verify_evidence_excerpt,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
SAMPLE_DOCLING = REPO_ROOT / "data" / "parsed_papers" / "PAPER_001" / "docling" / "PAPER_001.doclang.xml"
SAMPLE_GROBID = REPO_ROOT / "data" / "parsed_papers" / "PAPER_001" / "grobid" / "PAPER_001.tei.xml"
SAMPLE_GIT = REPO_ROOT / "backend" / "ingestion" / "data" / "git_parsed" / "bp-benchmark_813e1a6a938e.json"


class FakeCompletions:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def make_response(content: str, finish_reason: str = "stop"):
    return SimpleNamespace(
        choices=[
            SimpleNamespace(
                finish_reason=finish_reason,
                message=SimpleNamespace(content=content),
            )
        ]
    )


class FakeGroqSDK:
    def __init__(self, responses):
        self.chat = SimpleNamespace(completions=FakeCompletions(responses))


class TestGroqClient(unittest.TestCase):
    def test_extract_json_object_strips_fences(self):
        raw = '```json\n{"candidates": [{"name": "lr"}]}\n```'
        parsed = extract_json_object(raw)
        self.assertEqual(parsed, {"candidates": [{"name": "lr"}]})

    def test_missing_api_key_raises(self):
        import os
        old = os.environ.pop("GROQ_API_KEY", None)
        try:
            with self.assertRaises(GroqClientError):
                GroqClient(api_key="", client=None)
        finally:
            if old is not None:
                os.environ["GROQ_API_KEY"] = old

    def test_retries_on_malformed_json_then_succeeds(self):
        sdk = FakeGroqSDK([
            make_response("not valid json {{{"),
            make_response('{"candidates": []}'),
        ])
        client = GroqClient(api_key="test-key", model="test-model", max_retries=2, retry_backoff_seconds=0.0, client=sdk)
        result = client.complete_json([{"role": "user", "content": "hi"}])
        self.assertEqual(result, {"candidates": []})
        self.assertEqual(len(sdk.chat.completions.calls), 2)

    def test_retries_on_truncated_response(self):
        from backend.llm_extraction.groq_client import GroqTruncationError

        sdk = FakeGroqSDK([
            make_response('{"candidates": [', finish_reason="length"),
        ])
        client = GroqClient(api_key="test-key", model="test-model", max_retries=2, retry_backoff_seconds=0.0, client=sdk)
        with self.assertRaises(GroqTruncationError):
            client.complete_json([{"role": "user", "content": "hi"}])
        self.assertEqual(len(sdk.chat.completions.calls), 1)

    def test_falls_back_when_json_mode_unsupported(self):
        sdk = FakeGroqSDK([
            RuntimeError("response_format json_object is not supported for this model"),
            make_response('{"candidates": []}'),
        ])
        client = GroqClient(api_key="test-key", model="test-model", max_retries=2, retry_backoff_seconds=0.0, client=sdk)
        result = client.complete_json([{"role": "user", "content": "hi"}])
        self.assertEqual(result, {"candidates": []})
        self.assertIn("response_format", sdk.chat.completions.calls[0])
        self.assertNotIn("response_format", sdk.chat.completions.calls[1])

    def test_retries_on_rate_limit_with_retry_after_hint(self):
        class RateLimitError(Exception):
            status_code = 429

        sdk = FakeGroqSDK([
            RateLimitError("Rate limit reached. Please try again in 10ms."),
            make_response('{"candidates": []}'),
        ])
        client = GroqClient(api_key="test-key", model="test-model", max_retries=2, retry_backoff_seconds=0.0, client=sdk)
        result = client.complete_json([{"role": "user", "content": "hi"}])
        self.assertEqual(result, {"candidates": []})
        self.assertEqual(len(sdk.chat.completions.calls), 2)


class TestChunker(unittest.TestCase):
    def test_chunk_real_docling_and_grobid_xml(self):
        if not (SAMPLE_DOCLING.exists() and SAMPLE_GROBID.exists()):
            self.skipTest("Sample paper XML files not present")
        chunks = chunk_paper_inputs(
            docling_xml=SAMPLE_DOCLING.read_text(encoding="utf-8"),
            grobid_xml=SAMPLE_GROBID.read_text(encoding="utf-8"),
            docling_source_file=SAMPLE_DOCLING.name,
            grobid_source_file=SAMPLE_GROBID.name,
        )
        self.assertGreater(len(chunks), 1)
        unit_kinds = {c.unit_kind for c in chunks}
        self.assertIn("abstract", unit_kinds)
        self.assertIn("section", unit_kinds)
        self.assertIn("table", unit_kinds)
        self.assertTrue(all(c.chunk_id and c.source_ref for c in chunks))
        docling_pages = [c.location["page"] for c in chunks if c.metadata.get("origin_parser") == "docling"]
        self.assertGreater(max(p for p in docling_pages if p is not None), 1)
        self.assertFalse(any("arXiv:2305.18803v2" in c.raw_text for c in chunks if c.metadata.get("origin_parser") == "docling"))
        unduped = chunk_paper_inputs(
            docling_xml=SAMPLE_DOCLING.read_text(encoding="utf-8"),
            grobid_xml=SAMPLE_GROBID.read_text(encoding="utf-8"),
            deduplicate_sources=False,
        )
        self.assertLess(len(chunks), len(unduped))
        self.assertIn("formula", unit_kinds)

    def test_chunk_real_git_json(self):
        if not SAMPLE_GIT.exists():
            self.skipTest("Sample Git JSON not present")
        git_data = json.loads(SAMPLE_GIT.read_text(encoding="utf-8"))
        chunks = chunk_git_json(git_data)
        unpacked = chunk_git_json(git_data, pack_small_scopes=False)
        self.assertLess(len(chunks), len(unpacked))
        self.assertGreater(len(chunks), 20)
        unit_kinds = {c.unit_kind for c in chunks}
        self.assertIn("class", unit_kinds)
        self.assertIn("function", unit_kinds)
        self.assertIn("config", unit_kinds)
        self.assertIn("readme", unit_kinds)
        self.assertIn("dependency_file", unit_kinds)
        self.assertTrue(all(c.location.get("file") for c in chunks))
        self.assertTrue(all(c.chunk_id and c.source_ref for c in chunks))


class TestPipelines(unittest.TestCase):
    def test_results_json_config_is_preserved_when_it_is_json_lines_or_nonstandard(self):
        valid = parse_config_file({
            "relative_path": "results.json",
            "file_type": "json",
            "read_successfully": True,
            "content": '{"accuracy": 91.5, "loss": 0.42}',
        })
        self.assertTrue(valid["extraction_successfully"])
        self.assertEqual(valid["extracted_data"]["parsed"]["accuracy"], 91.5)

        json_lines = parse_config_file({
            "relative_path": "results.json",
            "file_type": "json",
            "read_successfully": True,
            "content": '{"step": 1, "loss": 0.42}\n{"step": 2, "loss": 0.38}',
        })
        self.assertTrue(json_lines["extraction_successfully"])
        self.assertEqual(len(json_lines["extracted_data"]["parsed"]), 2)

        text_fallback = parse_config_file({
            "relative_path": "results.json",
            "file_type": "json",
            "read_successfully": True,
            "content": "epoch=1 accuracy=91.5",
        })
        self.assertTrue(text_fallback["extraction_successfully"])
        self.assertEqual(text_fallback["extracted_data"]["parsed"], ["epoch=1 accuracy=91.5"])

        empty = parse_config_file({
            "relative_path": "results.json",
            "file_type": "json",
            "read_successfully": True,
            "content": "",
        })
        self.assertTrue(empty["extraction_successfully"])
        self.assertEqual(empty["extracted_data"]["parsed"], [])

    def test_empty_verified_evidence_normalizes_as_valid_partial_document(self):
        extraction = {
            "source": {
                "source_type": "paper",
                "id": "EMPTY_PAPER",
                "title": None,
                "url": None,
                "parser": {"name": "docling+grobid", "version": None},
                "source_files": ["EMPTY_PAPER.doclang.xml"],
                "commit_hash": None,
                "extraction_date": None,
            },
            "coverage": {
                "unit": "sections",
                "items_discovered": 1,
                "items_processed": 1,
                "items_failed": 0,
                "uninspected_scope": [],
                "warnings": [],
            },
            "chunk_texts": {},
            "full_corpus_texts": [],
            "candidates": [],
        }
        normalized = normalize_extraction(extraction)
        document = normalized["document"]
        self.assertEqual(document["evidence"], [])
        self.assertEqual(document["entities"], [])
        self.assertEqual(document["normalization"]["validation_status"], "valid")
        self.assertIn("No verified evidence items", document["normalization"]["warnings"][0])
        self.assertEqual(cf.validate_document(document), [])

    def test_verify_evidence_excerpt(self):
        ok, src = verify_evidence_excerpt("learning rate is 0.001", "The learning   rate is 0.001 in Adam.")
        self.assertTrue(ok)
        self.assertEqual(src, "chunk")
        ok_lig, src_lig = verify_evidence_excerpt("filter -0.5", "Fourier \ufb01lter \u22120.5")
        self.assertTrue(ok_lig)
        self.assertEqual(src_lig, "chunk")
        ok_tbl, src_tbl = verify_evidence_excerpt("Koopa 0.148 0.249", "Model | MSE | MAE\nKoopa | 0.148 | 0.249")
        self.assertTrue(ok_tbl)
        self.assertEqual(src_tbl, "chunk_table")
        bad, reason = verify_evidence_excerpt("completely fabricated text", "The learning rate is 0.001.")
        self.assertFalse(bad)
        self.assertEqual(reason, "not_found")

    def test_paper_pipeline_normalizes_verifies_and_validates(self):
        docling_xml = """
        <doclang version="0.11">
          <heading level="1">Abstract</heading>
          <text>We train Koopa with learning rate 0.001 and achieve 77.3 percent time savings.</text>
          <page_break/>
          <heading level="1">Future Work</heading>
          <text>We may explore larger horizons in future work.</text>
        </doclang>
        """
        grobid_xml = """
        <TEI xmlns="http://www.tei-c.org/ns/1.0">
          <teiHeader><fileDesc><titleStmt><title type="main">Koopa Test</title></titleStmt></fileDesc></teiHeader>
          <text><abstract><p>Code is at https://github.com/thuml/Koopa.</p></abstract></text>
        </TEI>
        """

        class ScriptedPaperClient:
            model = "fake-paper-model"

            def complete_json(self, messages):
                content = messages[-1]["content"]
                if "We train Koopa" in content:
                    return {
                        "candidates": [
                            {
                                "kind": "hyperparameter",
                                "name": "Learning Rate",
                                "aliases": ["lr"],
                                "description": "Optimizer learning rate.",
                                "confidence": 0.95,
                                "extraction_mode": "direct",
                                "modality": "asserted",
                                "evidence_kind": "abstract",
                                "evidence_excerpt": "learning rate 0.001",
                                "canonical_key": "WRONG_KEY_FROM_LLM",
                                "details": {
                                    "value": 0.001,
                                    "value_type": "number",
                                    "unit": None,
                                    "comparator": "eq",
                                    "value_upper": None,
                                    "scope": "training",
                                    "symbol": None,
                                    "source_context": "Abstract",
                                },
                            },
                            {
                                "kind": "metric_result",
                                "name": "Time Savings",
                                "confidence": 0.9,
                                "extraction_mode": "direct",
                                "modality": "asserted",
                                "evidence_kind": "abstract",
                                "evidence_excerpt": "77.3 percent time savings",
                                "details": {
                                    "metric": "Training Time Saving",
                                    "dataset": None,
                                    "model": "Koopa",
                                    "value": 77.3,
                                    "unit": "percent",
                                    "split": None,
                                    "direction": "higher_is_better",
                                },
                            },
                            {
                                "kind": "hyperparameter",
                                "name": "batch_size",
                                "confidence": 0.9,
                                "extraction_mode": "direct",
                                "modality": "asserted",
                                "evidence_kind": "abstract",
                                "evidence_excerpt": "FABRICATED EXCERPT NOT IN PAPER",
                                "details": {
                                    "value": 32,
                                    "value_type": "integer",
                                    "unit": None,
                                    "comparator": "eq",
                                    "value_upper": None,
                                    "scope": "training",
                                },
                            },
                            {
                                "kind": "method",
                                "name": "Larger Horizons",
                                "extraction_mode": "direct",
                                "modality": "hedged",
                                "evidence_kind": "section",
                                "evidence_excerpt": "explore larger horizons in future work",
                                "details": {
                                    "category": "technique",
                                    "formula": None,
                                },
                            },
                        ]
                    }
                if "https://github.com/thuml/Koopa" in content:
                    return {
                        "candidates": [
                            {
                                "kind": "link",
                                "name": "Code Repository",
                                "extraction_mode": "direct",
                                "modality": "asserted",
                                "evidence_kind": "abstract",
                                "evidence_excerpt": "https://github.com/thuml/Koopa",
                                "details": {
                                    "url": "https://www.github.com/thuml/Koopa.git",
                                    "link_type": "code_repository",
                                },
                            }
                        ]
                    }
                if "explore larger horizons" in content:
                    return {
                        "candidates": [
                            {
                                "kind": "method",
                                "name": "Larger Horizons",
                                "extraction_mode": "direct",
                                "modality": "hedged",
                                "evidence_kind": "section",
                                "evidence_excerpt": "explore larger horizons in future work",
                                "details": {
                                    "category": "technique",
                                    "formula": None,
                                },
                            }
                        ]
                    }
                return {"candidates": []}

        with tempfile.TemporaryDirectory() as td:
            docling_path = Path(td) / "paper.doclang.xml"
            grobid_path = Path(td) / "paper.tei.xml"
            out_path = Path(td) / "output1.json"
            ckpt_path = Path(td) / "paper.ckpt.json"
            docling_path.write_text(docling_xml, encoding="utf-8")
            grobid_path.write_text(grobid_xml, encoding="utf-8")

            res = run_extraction_pipeline(
                docling_xml=docling_path,
                grobid_xml=grobid_path,
                output_path=out_path,
                checkpoint_path=ckpt_path,
                source_id="PAPER_TEST",
                title="Koopa Test",
                groq_client=ScriptedPaperClient(),
            )
            self.assertEqual(res["validation_status"], "valid", res["validation_errors"])
            self.assertEqual(res["rejected_unverified"], 1)
            self.assertTrue(res["coverage_complete"])

            doc = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(cf.validate_document(doc), [])
            keys = {e["canonical_key"]: e for e in doc["entities"]}
            self.assertIn("learning_rate", keys)
            self.assertNotIn("WRONG_KEY_FROM_LLM", keys)
            metric = next(e for e in doc["entities"] if e["kind"] == "metric_result")
            self.assertEqual(metric["details"]["unit"], "%")
            link = next(e for e in doc["entities"] if e["kind"] == "link")
            self.assertEqual(link["canonical_key"], "https://github.com/thuml/Koopa")
            hedged = next(e for e in doc["entities"] if e["name"] == "Larger Horizons")
            self.assertEqual(hedged["modality"], "hedged")

    def test_code_pipeline_resumable_and_valid(self):
        git_data = {
            "parser_version": "1.5",
            "repository_metadata": {
                "repository_name": "DemoRepo",
                "repository_url": "https://github.com/example/DemoRepo.git",
                "commit_hash": "abc123def456",
                "extraction_date": "2026-12-30T10:00:00+00:00",
            },
            "files": [
                {
                    "relative_path": "models/net.py",
                    "module_name": "models.net",
                    "is_package": False,
                    "read_successfully": True,
                    "extraction_successfully": True,
                    "docstring": None,
                    "error": None,
                    "extracted_data": {
                        "classes": [
                            {
                                "node_type": "ClassDef",
                                "scope": [],
                                "location": {"start_line": 1, "start_column": 0, "end_line": 10, "end_column": 0},
                                "name": "KoopaNet",
                                "docstring": "Main model.",
                                "bases": ["nn.Module"],
                                "keywords": [],
                                "decorators": [],
                            }
                        ],
                        "functions": [],
                        "imports": [],
                        "assignments": [],
                        "function_calls": [],
                        "numerical_literals": [],
                        "assertions": [],
                        "control_structures": [],
                    },
                },
                {
                    "relative_path": "models/helper.py",
                    "module_name": "models.helper",
                    "is_package": False,
                    "read_successfully": True,
                    "extraction_successfully": True,
                    "docstring": None,
                    "error": None,
                    "extracted_data": {
                        "classes": [],
                        "functions": [
                            {
                                "node_type": "FunctionDef",
                                "scope": [],
                                "location": {"start_line": 1, "start_column": 0, "end_line": 5, "end_column": 0},
                                "name": "build_model",
                                "is_async": False,
                                "docstring": "Build helper.",
                                "parameters": [],
                                "return_annotation": None,
                                "decorators": [],
                            }
                        ],
                        "imports": [],
                        "assignments": [],
                        "function_calls": [],
                        "numerical_literals": [],
                        "assertions": [],
                        "control_structures": [],
                    },
                },
            ],
            "config_files": [
                {
                    "relative_path": "config.yaml",
                    "file_type": "yaml",
                    "read_successfully": True,
                    "extraction_successfully": True,
                    "error": None,
                    "extracted_data": {"parsed": {"learning_rate": 0.001}},
                }
            ],
        }

        class FlakyCodeClient:
            def __init__(self, fail_config: bool):
                self.model = "fake-code-model"
                self.fail_config = fail_config
                self.calls = 0

            def complete_json(self, messages):
                self.calls += 1
                content = messages[-1]["content"]
                if "KoopaNet" in content:
                    return {
                        "candidates": [
                            {
                                "kind": "component",
                                "name": "KoopaNet",
                                "extraction_mode": "direct",
                                "modality": "asserted",
                                "evidence_kind": "class",
                                "evidence_excerpt": "class KoopaNet(nn.Module)",
                                "details": {"role": "model", "parent": None, "attributes": []},
                            }
                        ]
                    }
                if "build_model" in content:
                    if self.fail_config:
                        raise GroqClientError("simulated transient error")
                    return {
                        "candidates": [
                            {
                                "kind": "component",
                                "name": "build_model",
                                "extraction_mode": "direct",
                                "modality": None,
                                "evidence_kind": "function",
                                "evidence_excerpt": "def build_model()",
                                "details": {"role": "module", "parent": None, "attributes": []},
                            }
                        ]
                    }
                return {"candidates": []}

        with tempfile.TemporaryDirectory() as td:
            git_path = Path(td) / "demo.json"
            out_path = Path(td) / "output2.json"
            ckpt_path = Path(td) / "code.ckpt.json"
            git_path.write_text(json.dumps(git_data), encoding="utf-8")

            first_client = FlakyCodeClient(fail_config=True)
            res1 = run_extraction_pipeline(
                input_path=git_path,
                output_path=out_path,
                checkpoint_path=ckpt_path,
                groq_client=first_client,
                resume=True,
            )
            self.assertEqual(first_client.calls, 3)
            self.assertEqual(res1["coverage"]["items_processed"], 2)
            self.assertEqual(res1["coverage"]["items_failed"], 1)
            self.assertFalse(res1["coverage_complete"])

            second_client = FlakyCodeClient(fail_config=False)
            res2 = run_extraction_pipeline(
                input_path=git_path,
                output_path=out_path,
                checkpoint_path=ckpt_path,
                groq_client=second_client,
                resume=True,
            )
            self.assertEqual(second_client.calls, 1)
            self.assertEqual(res2["validation_status"], "valid", res2["validation_errors"])
            self.assertEqual(res2["coverage"]["items_processed"], 3)
            self.assertEqual(res2["coverage"]["items_failed"], 0)
            self.assertTrue(res2["coverage_complete"])

            doc = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(cf.validate_document(doc), [])
            self.assertTrue(all(e["modality"] is None for e in doc["entities"]))
            ev_map = cf.evidence_by_id(doc)
            self.assertTrue(all(cf.has_existence_evidence(e, ev_map) for e in doc["entities"]))


if __name__ == "__main__":
    unittest.main()
