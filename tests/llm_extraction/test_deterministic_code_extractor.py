import unittest

from backend.llm_extraction.chunker import Chunk
from backend.llm_extraction import deterministic_code_extractor as dce


class TestDeterministicCodeExtractor(unittest.TestCase):
    def _chunk(self, raw_text, unit_kind="script", file_name="run.sh"):
        return Chunk(
            chunk_id="chk_test",
            source_type="code",
            unit_kind=unit_kind,
            source_ref=file_name,
            location={"file": file_name, "line_start": 1},
            text=raw_text,
            raw_text=raw_text,
        )

    def test_find_matching_excerpt_always_returns_string(self):
        found = dce._find_matching_excerpt(["missing", "present"], "here present text")
        self.assertEqual(found, "present")
        fallback = dce._find_matching_excerpt(["not-in-chunk", {"bad": 1}], "chunk text")
        self.assertIsInstance(fallback, str)
        self.assertTrue(fallback)

    def test_requirements_extractor_returns_list(self):
        chunk = self._chunk(
            '{"dependencies": ["numpy==1.26.4", "scikit-learn==1.4.0"]}',
            unit_kind="dependency_file",
            file_name="requirements.txt",
        )
        candidates = dce.extract_requirements_chunk_candidates(
            chunk,
            {"dependencies": ["numpy==1.26.4", "scikit-learn==1.4.0"]},
        )
        self.assertIsInstance(candidates, list)
        self.assertEqual(len(candidates), 2)
        self.assertEqual(candidates[0]["details"]["package"], "numpy")

    def test_sh_extractor_does_not_crash_when_snippet_format_differs(self):
        # Raw text does not contain the JSON flag snippet exactly, so fallback must stay a string.
        chunk = self._chunk("--learning_rate 0.01\n--batch_size 16", unit_kind="script")
        candidates = dce.extract_sh_chunk_candidates(
            chunk,
            {
                "parameters": [
                    {
                        "flags": {
                            "--learning_rate": "0.01",
                            "--batch_size": "16",
                        }
                    }
                ]
            },
        )
        self.assertEqual(len(candidates), 2)
        for cand in candidates:
            self.assertIsInstance(cand["evidence_excerpt"], str)
            self.assertTrue(cand["evidence_excerpt"])
        self.assertEqual(candidates[0]["details"]["value"], 0.01)
        self.assertEqual(candidates[1]["details"]["value"], 16)


if __name__ == "__main__":
    unittest.main()
