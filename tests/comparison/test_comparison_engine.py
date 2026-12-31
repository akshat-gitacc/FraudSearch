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


if __name__ == "__main__":
    unittest.main()
