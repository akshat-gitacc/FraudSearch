import unittest

from backend.common_format import common_format as cf
from backend.comparison import (
    compare_documents,
    convert_to_compatible_units,
    normalize_ml_string,
)


def _doc(source_type, doc_id, evidence, entities, items_failed=0):
    return {
        "schema_version": "1.2.0",
        "source": {
            "source_type": source_type,
            "id": doc_id,
            "title": doc_id,
            "url": None,
            "parser": {"name": "test", "version": "1.0"},
            "source_files": [f"{doc_id}.json"],
            "commit_hash": "abc123" if source_type == "code" else None,
            "extraction_date": None,
        },
        "coverage": {
            "unit": "sections" if source_type == "paper" else "files",
            "items_discovered": 1,
            "items_processed": 1 - items_failed,
            "items_failed": items_failed,
            "uninspected_scope": ["unparsed"] if items_failed else [],
            "warnings": [],
        },
        "normalization": {
            "llm_model": "test-model",
            "normalized_at": "2026-12-31T00:00:00+00:00",
            "validation_status": "valid",
            "warnings": [],
        },
        "evidence": evidence,
        "entities": entities,
        "notes": None,
    }


def _hp(eid, name, val, val_type, scope="training", unit=None, comp="eq", upper=None, ev_id="ev1", ctx=None, aliases=None, modality="asserted", mode="direct"):
    return {
        "id": eid,
        "kind": "hyperparameter",
        "name": name,
        "canonical_key": cf.normalize_name(name),
        "aliases": aliases or [],
        "evidence_ids": [ev_id],
        "confidence": 0.9,
        "extraction_mode": mode,
        "modality": modality,
        "details": {
            "value": val,
            "value_type": val_type,
            "unit": unit,
            "comparator": comp,
            "value_upper": upper,
            "scope": scope,
            "symbol": None,
            "source_context": ctx,
        },
    }


def _dep(eid, package, version=None, ev_id="ev1", modality="asserted"):
    return {
        "id": eid,
        "kind": "dependency",
        "name": package,
        "canonical_key": cf.canonical_key_for_entity(
            {"kind": "dependency", "details": {"package": package}}
        ),
        "aliases": [],
        "evidence_ids": [ev_id],
        "confidence": 0.9,
        "extraction_mode": "direct",
        "modality": modality,
        "details": {
            "package": package,
            "version": version,
            "ecosystem": "python",
            "requirement_type": "runtime",
        },
    }


def _metric(eid, metric, value, dataset="TinyDigits", model="TinyNet", unit="%", split="test", ev_id="ev1", modality="asserted"):
    return {
        "id": eid,
        "kind": "metric_result",
        "name": metric,
        "canonical_key": cf.canonical_key_for_entity(
            {
                "kind": "metric_result",
                "details": {"metric": metric, "dataset": dataset, "model": model},
            }
        ),
        "aliases": [],
        "evidence_ids": [ev_id],
        "confidence": 0.9,
        "extraction_mode": "direct",
        "modality": modality,
        "details": {
            "metric": metric,
            "dataset": dataset,
            "model": model,
            "value": value,
            "unit": unit,
            "split": split,
            "direction": "higher_is_better",
        },
    }


class TestComparisonEngine(unittest.TestCase):
    def test_unit_conversion_and_ml_string_normalization(self):
        ok, p, c, _ = convert_to_compatible_units(500, "ms", 0.5, "s")
        self.assertTrue(ok)
        self.assertAlmostEqual(p, c)

        ok, p, c, _ = convert_to_compatible_units(10, "%", 0.1, None)
        self.assertTrue(ok)
        self.assertAlmostEqual(p, c)

        ok, _, _, _ = convert_to_compatible_units(10, "s", 10, "GB")
        self.assertFalse(ok)

        self.assertEqual(normalize_ml_string("torch.optim.Adam"), "adam")
        self.assertNotEqual(normalize_ml_string("Adam"), normalize_ml_string("AdamW"))

    def test_context_scoping_and_runtime_precedence(self):
        paper = _doc(
            "paper",
            "P1",
            [{"id": "ev1", "kind": "section", "location": {"section": "Exp", "page": 5}, "excerpt": "On ECL, lr=0.001, dropout=10%"}],
            [
                _hp("ep1", "learning_rate", 0.001, "number", ctx="ECL dataset", ev_id="ev1"),
                _hp("ep2", "dropout", 10, "integer", unit="%", scope="model", ev_id="ev1"),
                _hp("ep3", "optimizer", "Adam", "string", ev_id="ev1"),
            ],
        )
        code = _doc(
            "code",
            "C1",
            [
                {"id": "ev1", "kind": "file", "location": {"file": "run.py", "line_start": 10}, "excerpt": "default=0.0001"},
                {"id": "ev2", "kind": "script", "location": {"file": "scripts/ECL.sh", "line_start": 1}, "excerpt": "--learning_rate 0.001"},
                {"id": "ev3", "kind": "script", "location": {"file": "scripts/Weather.sh", "line_start": 1}, "excerpt": "--learning_rate 0.0005"},
                {"id": "ev4", "kind": "class", "location": {"file": "model.py", "line_start": 5}, "excerpt": "dropout=0.1"},
                {"id": "ev5", "kind": "file", "location": {"file": "train.py", "line_start": 20}, "excerpt": "torch.optim.AdamW"},
            ],
            [
                _hp("ec1", "learning_rate", 0.0001, "number", ctx="argparse default in run.py", ev_id="ev1", modality=None),
                _hp("ec2", "learning_rate", 0.001, "number", ctx="script=scripts/ECL.sh, data=ECL", ev_id="ev2", modality=None),
                _hp("ec3", "learning_rate", 0.0005, "number", ctx="script=scripts/Weather.sh, data=Weather", ev_id="ev3", modality=None),
                _hp("ec4", "dropout", 0.1, "number", scope="model", ev_id="ev4", modality=None),
                _hp("ec5", "optimizer", "torch.optim.AdamW", "string", ev_id="ev5", modality=None),
            ],
        )
        report = compare_documents(paper, code)
        self.assertEqual(cf.validate_report(report), [])
        by_key = {f["key"]["canonical_key"]: f for f in report["findings"]}
        self.assertEqual(by_key["learning_rate"]["status"], "MATCH")
        self.assertEqual(by_key["dropout"]["status"], "MATCH")
        self.assertEqual(by_key["optimizer"]["status"], "POTENTIAL_MISMATCH")

    def test_scope_conflict_hedged_and_incomplete_coverage(self):
        paper = _doc(
            "paper",
            "P2",
            [{"id": "ev1", "kind": "section", "location": {"section": "S", "page": 1}, "excerpt": "batch_size=32, future_lr=0.1, missing_param=5"}],
            [
                _hp("ep1", "batch_size", 32, "integer", scope="training", ev_id="ev1"),
                _hp("ep2", "future_lr", 0.1, "number", scope="training", ev_id="ev1", modality="hedged"),
                _hp("ep3", "missing_param", 5, "integer", scope="training", ev_id="ev1"),
            ],
        )
        code = _doc(
            "code",
            "C2",
            [{"id": "ev1", "kind": "file", "location": {"file": "data.py", "line_start": 1}, "excerpt": "batch_size=32"}],
            [_hp("ec1", "batch_size", 32, "integer", scope="data", ev_id="ev1", modality=None)],
            items_failed=1,
        )
        report = compare_documents(paper, code)
        self.assertEqual(cf.validate_report(report), [])
        by_key = {f["key"]["canonical_key"]: f for f in report["findings"]}
        self.assertEqual(by_key["batch_size"]["status"], "UNVERIFIABLE")
        self.assertNotIn("future_lr", by_key)
        self.assertEqual(by_key["missing_param"]["status"], "UNVERIFIABLE")

    def test_numpy_alias_normalization(self):
        paper = _doc(
            "paper",
            "P_NUMPY",
            [{"id": "ev1", "kind": "section", "location": {"section": "Methods", "page": 2}, "excerpt": "The model uses NumPy for tensor operations."}],
            [_dep("ep1", "NumPy")],
        )
        code = _doc(
            "code",
            "C_NUMPY",
            [{"id": "ev1", "kind": "dependency_file", "location": {"file": "requirements.txt", "line_start": 1}, "excerpt": "numpy==2.1.2"}],
            [_dep("ec1", "numpy", version="==2.1.2", ev_id="ev1", modality=None)],
        )
        self.assertEqual(paper["entities"][0]["canonical_key"], "numpy")
        self.assertEqual(code["entities"][0]["canonical_key"], "numpy")
        report = compare_documents(paper, code)
        self.assertEqual(cf.validate_report(report), [])
        dependency_findings = [f for f in report["findings"] if f["key"]["kind"] == "dependency"]
        self.assertEqual(len(dependency_findings), 1)
        self.assertEqual(dependency_findings[0]["status"], "MATCH")
        statuses = {f["status"] for f in report["findings"]}
        self.assertNotIn("MISSING_IN_CODE", statuses)
        self.assertNotIn("MISSING_IN_PAPER", statuses)

    def test_learning_rate_scope_alignment(self):
        paper = _doc(
            "paper",
            "P_LR",
            [{"id": "ev1", "kind": "section", "location": {"section": "Training", "page": 3}, "excerpt": "We use a learning rate of 0.01."}],
            [_hp("ep1", "learning_rate", 0.01, "number", scope="training", ev_id="ev1")],
        )
        code = _doc(
            "code",
            "C_LR",
            [{"id": "ev1", "kind": "file", "location": {"file": "trainer.py", "line_start": 9}, "excerpt": "learning_rate: float = 0.01"}],
            [_hp("ec1", "learning_rate", 0.01, "number", scope="model", ev_id="ev1", modality=None)],
        )
        report = compare_documents(paper, code)
        self.assertEqual(cf.validate_report(report), [])
        lr = next(f for f in report["findings"] if f["key"]["canonical_key"] == "learning_rate")
        self.assertEqual(lr["status"], "MATCH")
        self.assertEqual(lr["category"], "NUMERICAL")

    def test_metric_context_comparability(self):
        base_evidence = [{"id": "ev1", "kind": "section", "location": {"section": "Results", "page": 5}, "excerpt": "accuracy 91.5"}]
        code_evidence = [{"id": "ev1", "kind": "file", "location": {"file": "eval.py", "line_start": 4}, "excerpt": "accuracy = 91.5"}]

        # Exact value, unit, split, dataset and model -> MATCH.
        paper = _doc("paper", "P_M1", base_evidence, [_metric("ep1", "accuracy", 91.5)])
        code = _doc("code", "C_M1", code_evidence, [_metric("ec1", "accuracy", 91.5, ev_id="ev1", modality=None)])
        report = compare_documents(paper, code)
        self.assertEqual(cf.validate_report(report), [])
        self.assertEqual(report["findings"][0]["status"], "MATCH")

        # Equal numbers on a different evaluation split -> PARTIAL_MATCH, never MATCH.
        paper = _doc("paper", "P_M2", base_evidence, [_metric("ep1", "accuracy", 91.5, split="test")])
        code = _doc("code", "C_M2", code_evidence, [_metric("ec1", "accuracy", 91.5, split="validation", ev_id="ev1", modality=None)])
        report = compare_documents(paper, code)
        self.assertEqual(cf.validate_report(report), [])
        self.assertEqual(report["findings"][0]["status"], "PARTIAL_MATCH")
        self.assertIn("split", report["findings"][0]["explanation"].lower())

        # Equal numbers but code omits unit -> PARTIAL_MATCH, not UNVERIFIABLE.
        paper = _doc("paper", "P_M3", base_evidence, [_metric("ep1", "accuracy", 91.5, unit="%")])
        code = _doc("code", "C_M3", code_evidence, [_metric("ec1", "accuracy", 91.5, unit=None, ev_id="ev1", modality=None)])
        report = compare_documents(paper, code)
        self.assertEqual(cf.validate_report(report), [])
        self.assertEqual(report["findings"][0]["status"], "PARTIAL_MATCH")
        self.assertIn("unit", report["findings"][0]["explanation"].lower())

        # Different values with matching context -> POTENTIAL_MISMATCH.
        paper = _doc("paper", "P_M4", base_evidence, [_metric("ep1", "accuracy", 91.5)])
        code = _doc("code", "C_M4", code_evidence, [_metric("ec1", "accuracy", 88.0, ev_id="ev1", modality=None)])
        report = compare_documents(paper, code)
        self.assertEqual(cf.validate_report(report), [])
        self.assertEqual(report["findings"][0]["status"], "POTENTIAL_MISMATCH")

        # Metric alias (acc vs accuracy) aligns to one canonical metric key.
        paper = _doc("paper", "P_M5", base_evidence, [_metric("ep1", "acc", 91.5)])
        code = _doc("code", "C_M5", code_evidence, [_metric("ec1", "accuracy", 91.5, ev_id="ev1", modality=None)])
        report = compare_documents(paper, code)
        self.assertEqual(cf.validate_report(report), [])
        self.assertEqual(len(report["findings"]), 1)
        self.assertEqual(report["findings"][0]["key"]["canonical_key"], "accuracy::tiny_digits::tiny_net")

    def test_metric_context_join_when_dataset_or_model_keys_differ(self):
        paper_ev = [{"id": "ev1", "kind": "section", "location": {"section": "Results", "page": 5}, "excerpt": "accuracy 91.5 on TinyData"}]
        code_ev = [{"id": "ev1", "kind": "file", "location": {"file": "eval.py", "line_start": 4}, "excerpt": "accuracy = 91.5"}]

        paper = _doc(
            "paper", "P_M6", paper_ev,
            [_metric("ep1", "accuracy", 91.5, dataset="TinyData", model="TinyNet", unit="%", split="test")],
        )
        code = _doc(
            "code", "C_M6", code_ev,
            [_metric("ec1", "accuracy", 91.5, dataset=None, model=None, unit=None, split=None, ev_id="ev1", modality=None)],
        )
        report = compare_documents(paper, code)
        self.assertEqual(cf.validate_report(report), [])
        self.assertEqual(len(report["findings"]), 1)
        finding = report["findings"][0]
        self.assertEqual(finding["key"]["kind"], "metric_result")
        self.assertEqual(finding["status"], "PARTIAL_MATCH")
        self.assertEqual(finding["paper"]["entity_ids"], ["ep1"])
        self.assertEqual(finding["code"]["entity_ids"], ["ec1"])
        self.assertIn("incomplete", finding["explanation"].lower())

        # Equal values with different datasets must still join and report context difference.
        code = _doc(
            "code", "C_M7", code_ev,
            [_metric("ec1", "accuracy", 91.5, dataset="CIFAR-10", model="TinyNet", unit="%", split="test", ev_id="ev1", modality=None)],
        )
        report = compare_documents(_doc("paper", "P_M7", paper_ev, [_metric("ep1", "accuracy", 91.5, dataset="TinyData", model="TinyNet")]), code)
        self.assertEqual(cf.validate_report(report), [])
        self.assertEqual(len(report["findings"]), 1)
        self.assertEqual(report["findings"][0]["status"], "PARTIAL_MATCH")
        self.assertIn("dataset", report["findings"][0]["explanation"].lower())

    def test_scope_conflict_does_not_reuse_one_code_group_for_two_paper_entities(self):
        paper = _doc(
            "paper", "P_SCOPE",
            [{"id": "ev1", "kind": "section", "location": {"section": "S", "page": 1}, "excerpt": "learning rate 0.01"}],
            [
                _hp("ep1", "learning_rate", 0.01, "number", scope="training", ev_id="ev1"),
                _hp("ep2", "learning_rate", 0.01, "number", scope="evaluation", ev_id="ev1"),
            ],
        )
        code = _doc(
            "code", "C_SCOPE",
            [{"id": "ev1", "kind": "file", "location": {"file": "data.py", "line_start": 1}, "excerpt": "lr=0.01"}],
            [_hp("ec1", "learning_rate", 0.01, "number", scope="data", ev_id="ev1", modality=None)],
        )
        report = compare_documents(paper, code)
        self.assertEqual(cf.validate_report(report), [])
        self.assertEqual(len(report["findings"]), 2)
        statuses = sorted(f["status"] for f in report["findings"])
        self.assertEqual(statuses, ["MISSING_IN_CODE", "UNVERIFIABLE"])
        code_entity_usage = [
            f["code"]["entity_ids"]
            for f in report["findings"]
            if f["code"] is not None
        ]
        self.assertEqual(code_entity_usage, [["ec1"]])

    def test_dependency_version_operator_normalization(self):
        paper = _doc(
            "paper", "P_VER",
            [{"id": "ev1", "kind": "section", "location": {"section": "Methods", "page": 2}, "excerpt": "NumPy 1.26.4"}],
            [_dep("ep1", "NumPy", version="1.26.4")],
        )
        code = _doc(
            "code", "C_VER",
            [{"id": "ev1", "kind": "dependency_file", "location": {"file": "requirements.txt", "line_start": 1}, "excerpt": "numpy==1.26.4"}],
            [_dep("ec1", "numpy", version="==1.26.4", ev_id="ev1", modality=None)],
        )
        report = compare_documents(paper, code)
        self.assertEqual(cf.validate_report(report), [])
        self.assertEqual(len(report["findings"]), 1)
        self.assertEqual(report["findings"][0]["status"], "MATCH")


if __name__ == "__main__":
    unittest.main()
