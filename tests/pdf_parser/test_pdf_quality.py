
import unittest
from unittest.mock import MagicMock, patch

from lxml import etree

from backend.ingestion.pdf_parser.document_classifier import (
    DocumentClassifier,
)
from tempfile import NamedTemporaryFile

class TestDocumentClassifier(unittest.TestCase):

    def setUp(self):
        self.classifier = DocumentClassifier()

    def classify_with_page_text(self, page_texts):
        pages = []

        for text in page_texts:
            page = MagicMock()
            page.extract_text.return_value = text
            pages.append(page)

        reader = MagicMock()
        reader.is_encrypted = False
        reader.pages = pages

        from tempfile import NamedTemporaryFile

        with NamedTemporaryFile(suffix=".pdf") as temp:
            with patch(
                "backend.ingestion.pdf_parser.document_classifier.PdfReader",
                return_value=reader,
            ):
                return self.classifier.classify(temp.name)

    def test_digital_pdf(self):
        result = self.classify_with_page_text([
            "This is a digital research paper page.",
            "Another page containing selectable text.",
        ])

        self.assertEqual(result.classification, "digital")
        self.assertEqual(result.pages_with_text, 2)
        self.assertEqual(result.pages_without_text, 0)

    def test_scanned_pdf(self):
        result = self.classify_with_page_text([
            "",
            "   ",
            "",
        ])

        self.assertEqual(result.classification, "scanned")
        self.assertEqual(result.pages_with_text, 0)
        self.assertEqual(result.pages_without_text, 3)

    def test_mixed_pdf(self):
        result = self.classify_with_page_text([
            "This page contains sufficient selectable text.",
            "",
            "   ",
        ])

        self.assertEqual(result.classification, "mixed")
        self.assertEqual(result.pages_with_text, 1)
        self.assertEqual(result.pages_without_text, 2)


class TestDoclingPageCoverage(unittest.TestCase):

    def check_page_coverage(self, xml_content, expected_pages):
        root = etree.fromstring(xml_content.encode("utf-8"))

        page_breaks = root.xpath(
            "//*[local-name()='page_break']"
        )

        detected_pages = len(page_breaks) + 1

        self.assertEqual(detected_pages, expected_pages)

    def test_mixed_pdf_page_coverage(self):
        xml_content = """
        <doclang>
            <title>Mixed document</title>
            <page_break/>
            <page_break/>
            <page_break/>
        </doclang>
        """

        self.check_page_coverage(
            xml_content,
            expected_pages=4,
        )

    def test_scanned_pdf_page_coverage(self):
        xml_content = """
        <doclang>
            <title>Scanned document</title>
            <page_break/>
            <page_break/>
        </doclang>
        """

        self.check_page_coverage(
            xml_content,
            expected_pages=3,
        )


if __name__ == "__main__":
    unittest.main()
