from pathlib import Path


class DoclingExtractionError(Exception):
    """Raised when Docling extraction fails."""


class DoclingExtractor:
    def __init__(self):
        self.converter = None

    def _get_converter(self):
        if self.converter is not None:
            return self.converter
        try:
            from docling.document_converter import DocumentConverter
        except Exception as exc:
            raise DoclingExtractionError(
                "Docling is not installed in this environment."
            ) from exc
        self.converter = DocumentConverter()
        return self.converter

    def extract(self, pdf_path: str | Path) -> str:
        """
        Convert a PDF using Docling and return DocLang XML.
        """

        path = Path(pdf_path)

        if not path.exists() or not path.is_file():
            raise DoclingExtractionError(
                f"PDF not found: {path}"
            )

        if path.suffix.lower() != ".pdf":
            raise DoclingExtractionError(
                "Docling input must be a PDF."
            )

        try:
            converter = self._get_converter()
            conversion_result = converter.convert(
                str(path)
            )

            document = conversion_result.document

            if document is None:
                raise DoclingExtractionError(
                    "Docling returned no document."
                )

            # Export Docling's native structured representation.
            doclang_xml = document.export_to_doclang()

            if not doclang_xml or not doclang_xml.strip():
                raise DoclingExtractionError(
                    "Docling generated empty DocLang XML."
                )

            return doclang_xml

        except DoclingExtractionError:
            raise

        except Exception as exc:
            raise DoclingExtractionError(
                f"Docling conversion failed: {exc}"
            ) from exc
