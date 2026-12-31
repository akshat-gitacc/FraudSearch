
from dataclasses import dataclass, field
from lxml import etree


class ExtractionValidationError(Exception):
    """Raised when an extraction output is invalid."""


@dataclass
class ValidationResult:
    is_valid: bool
    extractor: str
    root_element: str | None = None
    character_count: int = 0
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


class ExtractionValidator:

    def validate(
        self,
        content: str,
        extractor: str,
    ) -> ValidationResult:
        """
        Validate XML output from GROBID or Docling.
        """

        extractor = extractor.lower().strip()

        if extractor not in {"grobid", "docling", "pypdf"}:
            raise ValueError(
                "Extractor must be 'grobid', 'docling', or 'pypdf'."
            )

        result = ValidationResult(
            is_valid=False,
            extractor=extractor,
        )

        if not isinstance(content, str):
            result.errors.append(
                "Output must be a string."
            )
            return result

        if not content.strip():
            result.errors.append(
                "Output is empty."
            )
            return result

        try:
            parser = etree.XMLParser(
                resolve_entities=False,
                no_network=True,
                recover=False,
                huge_tree=False,
            )

            root = etree.fromstring(
                content.encode("utf-8"),
                parser=parser,
            )

        except (etree.XMLSyntaxError, ValueError) as exc:
            result.errors.append(
                f"Output is not well-formed XML: {exc}"
            )
            return result

        root_name = etree.QName(root).localname

        result.root_element = root_name
        result.character_count = len(content)

        if extractor in {"grobid", "pypdf"}:
            if root_name.lower() != "tei":
                result.errors.append(
                    f"Expected TEI root element, got '{root_name}'."
                )
                return result

            # Check whether the TEI output contains a text element.
            text_elements = root.xpath(
                "//*[local-name()='text']"
            )

            if not text_elements:
                result.warnings.append(
                    "TEI XML does not contain a text element."
                )

            body_elements = root.xpath(
                "//*[local-name()='body']"
            )

            if not body_elements:
                result.warnings.append(
                    "TEI XML does not contain a body element."
                )

        elif extractor == "docling":
            # DocLang's root structure can vary with the
            # Docling version. XML well-formedness is checked
            # here without assuming a fixed root name.
            if not root_name:
                result.errors.append(
                    "DocLang XML has no root element."
                )
                return result

        # Basic warning only; a short document is not
        # automatically considered invalid.
        if len(content.strip()) < 100:
            result.warnings.append(
                "Output is unusually short. Inspect extraction quality."
            )

        result.is_valid = len(result.errors) == 0

        return result

    def validate_or_raise(
        self,
        content: str,
        extractor: str,
    ) -> ValidationResult:

        result = self.validate(
            content=content,
            extractor=extractor,
        )

        if not result.is_valid:
            raise ExtractionValidationError(
                "; ".join(result.errors)
            )

        return result
