from backend.comparison.comparator import (
    ENGINE_VERSION,
    compare_documents,
    compare_files,
)
from backend.comparison.matcher import (
    MatchGroup,
    align_entities,
)
from backend.comparison.normalizer import (
    convert_to_compatible_units,
    normalize_ml_string,
    select_effective_code_entities,
)

__all__ = [
    "ENGINE_VERSION",
    "MatchGroup",
    "align_entities",
    "compare_documents",
    "compare_files",
    "convert_to_compatible_units",
    "normalize_ml_string",
    "select_effective_code_entities",
]
