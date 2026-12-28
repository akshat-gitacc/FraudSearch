
from pathlib import Path
import requests


class GrobidExtractionError(Exception):
    """Raised when GROBID extraction fails."""


class GrobidExtractor:
    def __init__(
        self,
        base_url: str = "http://localhost:8070",
        timeout: int = 600,
        consolidate_header: int = 0,
        consolidate_citations: int = 0,
    ):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

        self.endpoint = (
            f"{self.base_url}/api/processFulltextDocument"
        )

        self.consolidate_header = consolidate_header
        self.consolidate_citations = consolidate_citations

        self.session = requests.Session()

    def check_health(self) -> bool:
        """Return True if the GROBID service is reachable and alive."""

        health_url = f"{self.base_url}/api/isalive"

        try:
            response = self.session.get(
                health_url,
                timeout=10,
            )

            return response.status_code == 200

        except requests.RequestException:
            return False

    def extract(self, pdf_path: str | Path) -> str:
        """
        Submit a PDF to GROBID and return its TEI XML response.
        """

        path = Path(pdf_path)

        if not path.exists() or not path.is_file():
            raise GrobidExtractionError(
                f"PDF not found: {path}"
            )

        if path.suffix.lower() != ".pdf":
            raise GrobidExtractionError(
                "GROBID input must be a PDF."
            )

        if not self.check_health():
            raise GrobidExtractionError(
                "GROBID service is unavailable. "
                "Check that the Docker container is running."
            )

        data = {
            "consolidateHeader": str(self.consolidate_header),
            "consolidateCitations": str(self.consolidate_citations),
            "includeRawCitations": "1",
        }

        try:
            with path.open("rb") as pdf_file:
                files = {
                    "input": (
                        path.name,
                        pdf_file,
                        "application/pdf",
                    )
                }

                response = self.session.post(
                    self.endpoint,
                    files=files,
                    data=data,
                    headers={"Accept": "application/xml"},
                    timeout=self.timeout,
                )

            if response.status_code != 200:
                raise GrobidExtractionError(
                    f"GROBID returned HTTP "
                    f"{response.status_code}: "
                    f"{response.text[:1000]}"
                )

            xml_content = response.text.strip()

            if not xml_content:
                raise GrobidExtractionError(
                    "GROBID returned an empty response."
                )

            return xml_content

        except GrobidExtractionError:
            raise

        except requests.Timeout as exc:
            raise GrobidExtractionError(
                f"GROBID request timed out after "
                f"{self.timeout} seconds."
            ) from exc

        except requests.RequestException as exc:
            raise GrobidExtractionError(
                f"Could not communicate with GROBID: {exc}"
            ) from exc

        except OSError as exc:
            raise GrobidExtractionError(
                f"Could not read PDF: {exc}"
            ) from exc

    def close(self):
        self.session.close()
