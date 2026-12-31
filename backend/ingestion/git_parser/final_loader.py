import json
import os
import sys
from pathlib import Path

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from git_loader import load_github_repository
    from git_parser import parse_intermediate_file
else:
    from .git_loader import load_github_repository
    from .git_parser import parse_intermediate_file

OUTPUT_DIRECTORY = Path(os.getenv("FRAUDSEARCH_DATA_ROOT") or Path(__file__).resolve().parents[1] / "data") / "git_parsed"


def run_pipeline(versioned_url: str) -> dict:
    loaded = load_github_repository(versioned_url)

    with open(loaded["intermediate_path"], "r", encoding="utf-8") as file:
        metadata = json.load(file)["repository_metadata"]

    output_name = f"{metadata['repository_name']}_{metadata['commit_hash'][:12]}.json"
    output_path = OUTPUT_DIRECTORY / output_name

    parsed = parse_intermediate_file(
        loaded["intermediate_path"],
        output_path=str(output_path),
    )

    return {
        "parsed_path": parsed["parsed_path"],
        "commit_hash": metadata["commit_hash"],
        "file_statistics": parsed["file_statistics"],
    }


if __name__ == "__main__":
    print(run_pipeline(sys.argv[1]))