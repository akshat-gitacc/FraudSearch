
import json
import os

from pathlib import Path
from datetime import datetime, timezone
from typing import Any


class StorageError(Exception):
    """Raised when an extraction output cannot be stored."""


class StorageManager:

    def __init__(
        self,
        output_root: str | Path = "data/parsed_papers",
    ):
        self.output_root = Path(output_root).resolve()
        self.output_root.mkdir(
            parents=True,
            exist_ok=True,
        )

    def create_document_directory(
        self,
        document_id: str,
    ) -> Path:
        """
        Create the output directory for one document.

        Existing directories are reused so that a successful
        extractor's output can be retained if another fails.
        """

        if (
            not document_id
            or document_id in {".", ".."}
            or Path(document_id).name != document_id
            or "/" in document_id
            or "\\" in document_id
        ):
            raise StorageError("Invalid document ID.")

        document_dir = self.output_root / document_id
        document_dir.mkdir(
            parents=True,
            exist_ok=True,
        )

        return document_dir

    @staticmethod
    def _atomic_write_text(
        path: Path,
        content: str,
    ) -> None:
        """Write to a temporary file before replacing the target."""

        temp_path = path.with_name(path.name + ".tmp")

        try:
            with temp_path.open(
                "w",
                encoding="utf-8",
                newline="\n",
            ) as file:
                file.write(content)
                file.flush()
                os.fsync(file.fileno())

            os.replace(temp_path, path)

        except Exception:
            if temp_path.exists():
                temp_path.unlink()
            raise

    def save_extraction(
        self,
        document_id: str,
        extractor: str,
        content: str,
    ) -> str:
        """
        Save one extractor's output.

        Returns the path relative to the document directory.
        """

        document_dir = self.create_document_directory(
            document_id
        )

        extractor = extractor.lower().strip()

        if extractor == "grobid":
            subdirectory = document_dir / "grobid"
            filename = f"{document_id}.tei.xml"

        elif extractor == "docling":
            subdirectory = document_dir / "docling"
            filename = f"{document_id}.doclang.xml"

        elif extractor == "pypdf":
            subdirectory = document_dir / "text"
            filename = f"{document_id}.tei.xml"

        else:
            raise StorageError(
                "Extractor must be 'grobid', 'docling', or 'pypdf'."
            )

        if not isinstance(content, str) or not content.strip():
            raise StorageError(
                f"Cannot save empty {extractor} output."
            )

        subdirectory.mkdir(
            parents=True,
            exist_ok=True,
        )

        output_path = subdirectory / filename

        try:
            self._atomic_write_text(
                output_path,
                content,
            )

        except OSError as exc:
            raise StorageError(
                f"Could not save {extractor} output: {exc}"
            ) from exc

        return str(output_path.relative_to(document_dir))

    def save_manifest(
        self,
        document_id: str,
        metadata: dict[str, Any],
    ) -> Path:
        """
        Save operational extraction metadata.

        This is not a standardized paper schema.
        """

        document_dir = self.create_document_directory(
            document_id
        )

        manifest = dict(metadata)

        manifest["document_id"] = document_id
        manifest["updated_at"] = datetime.now(
            timezone.utc
        ).isoformat()

        manifest_path = (
            document_dir / "extraction_metadata.json"
        )

        try:
            serialized = json.dumps(
                manifest,
                indent=4,
                ensure_ascii=False,
                default=str,
            )

            self._atomic_write_text(
                manifest_path,
                serialized,
            )

        except (OSError, TypeError, ValueError) as exc:
            raise StorageError(
                f"Could not save extraction manifest: {exc}"
            ) from exc

        return manifest_path
