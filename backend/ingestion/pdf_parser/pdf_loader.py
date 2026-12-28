
from dataclasses import dataclass
from pathlib import Path
import hashlib

from pypdf import PdfReader


class PDFLoadError(Exception):
    """Raised when a PDF cannot be loaded or validated."""


@dataclass
class LoadedPDF:
    file_path: Path
    file_name: str
    file_size_bytes: int
    page_count: int
    sha256: str


class PDFLoader:
    def __init__(self, max_file_size_mb: int = 200):
        self.max_file_size_bytes = max_file_size_mb * 1024 * 1024

    def load(self, file_path: str | Path) -> LoadedPDF:
        path = Path(file_path).expanduser().resolve()

        if not path.exists():
            raise PDFLoadError(f"File does not exist: {path}")

        if not path.is_file():
            raise PDFLoadError(f"Path is not a file: {path}")

        if path.suffix.lower() != ".pdf":
            raise PDFLoadError("Input file must have a .pdf extension.")

        file_size = path.stat().st_size

        if file_size == 0:
            raise PDFLoadError("PDF file is empty.")

        if file_size > self.max_file_size_bytes:
            raise PDFLoadError(
                f"PDF exceeds the maximum allowed size of "
                f"{self.max_file_size_bytes // (1024 * 1024)} MB."
            )

        # Check the PDF signature.
        with path.open("rb") as file:
            signature = file.read(5)

        if signature != b"%PDF-":
            raise PDFLoadError("File does not have a valid PDF signature.")

        try:
            reader = PdfReader(str(path), strict=False)

            if reader.is_encrypted:
                raise PDFLoadError(
                    "Encrypted PDFs are not supported. "
                    "Provide an unencrypted PDF."
                )

            page_count = len(reader.pages)

            if page_count == 0:
                raise PDFLoadError("PDF contains no pages.")

        except PDFLoadError:
            raise
        except Exception as exc:
            raise PDFLoadError(
                f"Could not read PDF: {exc}"
            ) from exc

        file_hash = self._calculate_sha256(path)

        return LoadedPDF(
            file_path=path,
            file_name=path.name,
            file_size_bytes=file_size,
            page_count=page_count,
            sha256=file_hash,
        )

    @staticmethod
    def _calculate_sha256(path: Path) -> str:
        hasher = hashlib.sha256()

        with path.open("rb") as file:
            for chunk in iter(lambda: file.read(1024 * 1024), b""):
                hasher.update(chunk)

        return hasher.hexdigest()
