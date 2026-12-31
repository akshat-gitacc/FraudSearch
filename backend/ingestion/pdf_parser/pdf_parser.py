
import uuid
import logging

from datetime import datetime, timezone
from pathlib import Path
from importlib.metadata import version, PackageNotFoundError
from typing import Any

from .pdf_loader import PDFLoader, PDFLoadError
from .grobid_extractor import (
    GrobidExtractor,
    GrobidExtractionError,
)
from .docling_extractor import (
    DoclingExtractor,
    DoclingExtractionError,
)
from .text_extractor import PypdfExtractor, TextExtractionError
from .extraction_validator import ExtractionValidator
from .storage_manager import StorageManager, StorageError
from .document_classifier import (
    DocumentClassifier,
    DocumentClassificationError,
)

logger = logging.getLogger(__name__)


class PDFParser:

    def __init__(
        self,
        output_root: str | Path = "data/parsed_papers",
        grobid_url: str = "http://localhost:8070",
        max_file_size_mb: int = 200,
        grobid_timeout: int = 600,
    ):
        self.loader = PDFLoader(
            max_file_size_mb=max_file_size_mb
        )

        self.grobid = GrobidExtractor(
            base_url=grobid_url,
            timeout=grobid_timeout,
        )

        self.docling = DoclingExtractor()
        self.pypdf = PypdfExtractor()

        self.validator = ExtractionValidator()

        self.storage = StorageManager(
            output_root=output_root
        )
        self.classifier = DocumentClassifier()

    @staticmethod
    def _get_package_version(
        package_name: str,
    ) -> str | None:
        try:
            return version(package_name)
        except PackageNotFoundError:
            return None

    @staticmethod
    def _new_extractor_status() -> dict[str, Any]:
        return {
            "status": "not_started",
            "output_path": None,
            "validation": None,
            "error": None,
            "started_at": None,
            "completed_at": None,
        }

    def _run_extractor(
        self,
        extractor_name: str,
        extractor,
        pdf_path: Path,
        document_id: str,
    ) -> dict[str, Any]:
        """
        Run one extractor, validate its output, and save it.

        This method handles its own errors so that one
        extractor cannot prevent the other from running.
        """

        status = self._new_extractor_status()

        status["started_at"] = datetime.now(
            timezone.utc
        ).isoformat()

        try:
            logger.info(
                "Starting %s extraction for %s",
                extractor_name,
                document_id,
            )

            content = extractor.extract(pdf_path)

            validation = self.validator.validate(
                content=content,
                extractor=extractor_name,
            )

            status["validation"] = {
                "is_valid": validation.is_valid,
                "root_element": validation.root_element,
                "character_count": validation.character_count,
                "warnings": validation.warnings,
                "errors": validation.errors,
            }

            if not validation.is_valid:
                raise ValueError(
                    "; ".join(validation.errors)
                )

            output_path = self.storage.save_extraction(
                document_id=document_id,
                extractor=extractor_name,
                content=content,
            )

            status["status"] = "success"
            status["output_path"] = output_path

            logger.info(
                "%s extraction succeeded for %s",
                extractor_name,
                document_id,
            )

        except Exception as exc:
            status["status"] = "failed"
            status["error"] = str(exc)

            logger.exception(
                "%s extraction failed for %s",
                extractor_name,
                document_id,
            )

        finally:
            status["completed_at"] = datetime.now(
                timezone.utc
            ).isoformat()

        return status

    def parse(
        self,
        pdf_path: str | Path,
        document_id: str | None = None,
    ) -> dict[str, Any]:
        """
        Process a research paper PDF with GROBID and Docling.

        Returns a processing summary and output paths.
        """

        started_at = datetime.now(
            timezone.utc
        ).isoformat()

        # Generate an ID if the caller did not supply one.
        document_id = (
            document_id
            or f"PAPER_{uuid.uuid4().hex[:12].upper()}"
        )

        # Load and validate the original PDF.
        loaded_pdf = self.loader.load(pdf_path)
        classification_metadata = {
            "status": "failed",
            "classification": None,
            "page_count": loaded_pdf.page_count,
            "pages_with_text": None,
            "pages_without_text": None,
            "page_char_counts": [],
            "min_text_chars_per_page": self.classifier.min_text_chars,
            "error": None,
        }

        try:
            classification = self.classifier.classify(
                loaded_pdf.file_path
            )

            classification_metadata.update({
                "status": "success",
                "classification": classification.classification,
                "pages_with_text": classification.pages_with_text,
                "pages_without_text": classification.pages_without_text,
                "page_char_counts": classification.page_char_counts,
            })

        except DocumentClassificationError as exc:
            classification_metadata["error"] = str(exc)

            logger.exception(
                "Document classification failed for %s",
                document_id,
            )
        metadata = {
            "classification": classification_metadata,
            "document_id": document_id,
            "source": {
                "file_name": loaded_pdf.file_name,
                "file_path": str(loaded_pdf.file_path),
                "file_size_bytes": loaded_pdf.file_size_bytes,
                "page_count": loaded_pdf.page_count,
                "sha256": loaded_pdf.sha256,
            },
            "processing": {
                "started_at": started_at,
                "completed_at": None,
                "overall_status": "processing",
            },
            "extractors": {
                "grobid": self._new_extractor_status(),
                "docling": self._new_extractor_status(),
                "pypdf": self._new_extractor_status(),
            },
            "tool_versions": {
                "grobid_service_url": self.grobid.base_url,
                "docling": self._get_package_version("docling"),
                "pypdf": self._get_package_version("pypdf"),
            },
        }

        # Create the output directory before extraction.
        self.storage.create_document_directory(
            document_id
        )

        # Run GROBID independently.
        metadata["extractors"]["grobid"] = (
            self._run_extractor(
                extractor_name="grobid",
                extractor=self.grobid,
                pdf_path=loaded_pdf.file_path,
                document_id=document_id,
            )
        )

        # Run Docling independently, even if GROBID failed.
        metadata["extractors"]["docling"] = (
            self._run_extractor(
                extractor_name="docling",
                extractor=self.docling,
                pdf_path=loaded_pdf.file_path,
                document_id=document_id,
            )
        )

        grobid_success = (
            metadata["extractors"]["grobid"]["status"]
            == "success"
        )

        docling_success = (
            metadata["extractors"]["docling"]["status"]
            == "success"
        )

        pypdf_success = False
        if not grobid_success and not docling_success:
            metadata["extractors"]["pypdf"] = self._run_extractor(
                extractor_name="pypdf",
                extractor=self.pypdf,
                pdf_path=loaded_pdf.file_path,
                document_id=document_id,
            )
            pypdf_success = (
                metadata["extractors"]["pypdf"]["status"]
                == "success"
            )

        if grobid_success and docling_success:
            overall_status = "success"

        elif grobid_success or docling_success or pypdf_success:
            overall_status = "partial_success"

        else:
            overall_status = "failed"

        metadata["processing"]["overall_status"] = (
            overall_status
        )

        metadata["processing"]["completed_at"] = (
            datetime.now(timezone.utc).isoformat()
        )

        # Save the manifest after both extraction attempts.
        manifest_path = self.storage.save_manifest(
            document_id=document_id,
            metadata=metadata,
        )

        return {
            "document_id": document_id,
            "status": overall_status,
            "source_pdf": str(loaded_pdf.file_path),
            "output_directory": str(
                self.storage.output_root / document_id
            ),
            "manifest_path": str(manifest_path),
            "extractors": metadata["extractors"],
        }

    def close(self):
        """Close the GROBID HTTP session."""

        self.grobid.close()
