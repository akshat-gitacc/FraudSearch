from backend.comparison.comparator import (
    ENGINE_VERSION,
    compare_documents,
    compare_files,
)
from backend.comparison.matcher import (
    MatchGroup,
    align_entities,
)

__all__ = [
    "ENGINE_VERSION",
    "MatchGroup",
    "align_entities",
    "compare_documents",
    "compare_files",
]
