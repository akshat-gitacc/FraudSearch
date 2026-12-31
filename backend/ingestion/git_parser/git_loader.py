import io
import json
import os
import shutil
import tarfile
import tempfile
import uuid

from pathlib import Path
from urllib.parse import urlparse
from datetime import datetime, timezone

import requests
from git import Repo

EXCLUDED_DIRECTORIES = {
    ".git",
    ".venv",
    "venv",
    "env",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "site-packages",
    "node_modules",
    "dist",
    "build",
    "vendor",
    "vendors",
    "data",
    "datasets",
    "checkpoints",
    "logs",
    "outputs",
}

CONFIG_EXTENSIONS = {
    ".sh",
    ".yaml",
    ".yml",
    ".json",
    ".toml",
    ".cfg",
    ".ini",
}

CONFIG_FILENAMES = {
    "requirements.txt",
    "readme.md",
    "pyproject.toml",
    "setup.cfg",
}

MAX_FILE_SIZE_MB = 100
MAX_CONFIG_FILE_SIZE_MB = 5

def _runtime_data_root() -> Path:
    configured = os.getenv("FRAUDSEARCH_DATA_ROOT")
    if configured:
        return Path(configured)
    if os.getenv("VERCEL"):
        return Path(tempfile.gettempdir()) / "fraudsearch"
    return Path(__file__).resolve().parents[1] / "data"


OUTPUT_DIRECTORY = _runtime_data_root() / "git_intermediate"

def parse_versioned_url(url: str) -> tuple[str, str]:
    parsed = urlparse(url)
    if parsed.scheme not in {"https", "http"}:
        raise ValueError("Only HTTP/HTTPS GitHub URLs are supported.")

    if parsed.netloc.lower() not in {
        "github.com",
        "www.github.com",
    }:
        raise ValueError("Only GitHub repository URLs are supported.")

    parts = parsed.path.strip("/").split("/")

    if len(parts) != 4 or parts[2] != "tree" or not all(parts):
        raise ValueError(
            "Expected https://github.com/<owner>/<repo>/tree/<commit>"
        )

    owner, repository, _, commit = parts

    repository = repository.removesuffix(".git")

    return f"https://github.com/{owner}/{repository}.git", commit

def clone_repository(repository_url: str, destination: str) -> str:
    repo = Repo.clone_from(repository_url, destination)
    repo.close()
    return destination


def download_repository_archive(
    repository_url: str,
    commit: str,
    destination: str,
) -> str:
    parsed = urlparse(repository_url)
    parts = [part for part in parsed.path.strip("/").split("/") if part]
    if len(parts) < 2:
        raise ValueError("Repository URL does not contain owner and repository.")
    owner = parts[0]
    repository = parts[1].removesuffix(".git")
    archive_url = f"https://codeload.github.com/{owner}/{repository}/tar.gz/{commit}"
    response = requests.get(archive_url, timeout=120)
    response.raise_for_status()

    target_root = Path(destination)
    if target_root.exists():
        shutil.rmtree(target_root, ignore_errors=True)
    target_root.mkdir(parents=True, exist_ok=True)
    resolved_root = target_root.resolve()

    with tarfile.open(fileobj=io.BytesIO(response.content), mode="r:gz") as archive:
        for member in archive.getmembers():
            member_target = (target_root / member.name).resolve()
            if member_target != resolved_root and resolved_root not in member_target.parents:
                raise ValueError("Archive contains an unsafe path.")
            if member.isdir() or member.isfile():
                archive.extract(member, path=target_root)

    entries = [entry for entry in target_root.iterdir() if entry.name != "__MACOSX"]
    if len(entries) == 1 and entries[0].is_dir():
        wrapper = entries[0]
        unpacked = target_root.parent / f"{target_root.name}_unpacked"
        if unpacked.exists():
            shutil.rmtree(unpacked, ignore_errors=True)
        shutil.move(str(wrapper), str(unpacked))
        shutil.rmtree(target_root, ignore_errors=True)
        shutil.move(str(unpacked), str(target_root))
    return destination

def get_repository_metadata(repository_path: str, repository_url: str,) -> dict:

    with Repo(repository_path) as repo:

        commit = repo.head.commit

        branch = (
            repo.active_branch.name
            if not repo.head.is_detached
            else None
        )

        return {
            "repository_url": repository_url,
            "repository_name": Path(urlparse(repository_url).path).name.removesuffix(".git"),
            "branch": branch,
            "commit_hash": commit.hexsha,
            "commit_message": commit.message.strip(),
            "commit_date": commit.committed_datetime.isoformat(),
            "extraction_date": datetime.now(timezone.utc).isoformat(),
        }

def should_exclude_directory(name: str) -> bool:

    return (
        name in EXCLUDED_DIRECTORIES
        or name.startswith(".")
    )

def is_config_file(filename: str) -> bool:
    lower_name = filename.lower()
    return (
        lower_name in CONFIG_FILENAMES
        or Path(lower_name).suffix in CONFIG_EXTENSIONS
    )

def scan_repository(repository_path: str) -> tuple[list[Path], list[Path]]:
    root = Path(repository_path)

    python_files = []
    config_files = []

    for current_root, directories, filenames in os.walk(root):

        directories[:] = sorted(
            directory
            for directory in directories
            if not should_exclude_directory(directory)
        )

        for filename in sorted(filenames):

            file_path = Path(current_root) / filename

            if filename.endswith(".py"):
                python_files.append(file_path)
            elif is_config_file(filename):
                config_files.append(file_path)

    return sorted(python_files), sorted(config_files)

def resolve_module(file_path: Path, repository_path: str,) -> dict:

    relative_path = file_path.relative_to(
        Path(repository_path)
    )

    parts = list(relative_path.with_suffix("").parts)

    is_package = parts[-1] == "__init__"

    if is_package:
        parts.pop()

    return {
        "relative_path": relative_path.as_posix(),
        "module_name": ".".join(parts),
        "is_package": is_package,
    }

def read_text_file(file_path: Path, max_size_mb: int = MAX_FILE_SIZE_MB) -> dict:
    try:

        size_mb = file_path.stat().st_size / (1024 * 1024)

        if size_mb > max_size_mb:
            return {
                "content": None,
                "read_successfully": False,
                "error": "File exceeds maximum size limit.",
            }

        content = file_path.read_text(
            encoding="utf-8-sig"
        )

        return {
            "content": content,
            "read_successfully": True,
            "error": None,
        }

    except (OSError, UnicodeDecodeError) as error:

        return {
            "content": None,
            "read_successfully": False,
            "error": str(error),
        }

def read_python_file(file_path: Path) -> dict:
    result = read_text_file(file_path, MAX_FILE_SIZE_MB)
    return {
        "source_code": result["content"],
        "read_successfully": result["read_successfully"],
        "error": result["error"],
    }

def extract_config_files(config_files: list[Path], repository_path: str) -> list[dict]:
    root = Path(repository_path)
    extracted_configs = []

    for file_path in config_files:
        relative_path = file_path.relative_to(root)
        file_info = read_text_file(file_path, MAX_CONFIG_FILE_SIZE_MB)

        extracted_configs.append({
            "relative_path": relative_path.as_posix(),
            "file_type": file_path.suffix.lower().lstrip(".") or file_path.name.lower(),
            **file_info,
        })

    return extracted_configs

def extract_python_files(python_files: list[Path],repository_path: str,) -> list[dict]:

    extracted_files = []

    for file_path in python_files:

        module_info = resolve_module(
            file_path,
            repository_path,
        )

        source_info = read_python_file(file_path)

        extracted_files.append({
            **module_info,
            **source_info,
        })

    return extracted_files

def save_intermediate(data: dict) -> str:

    OUTPUT_DIRECTORY.mkdir(
        parents=True,
        exist_ok=True,
    )

    extraction_id = uuid.uuid4().hex

    extraction_directory = (
        OUTPUT_DIRECTORY / extraction_id
    )

    extraction_directory.mkdir(
        parents=True,
        exist_ok=True,
    )

    output_path = (
        extraction_directory / "repository_intermediate.json"
    )

    temporary_path = output_path.with_suffix(".tmp")

    with open(
        temporary_path,
        "w",
        encoding="utf-8",
    ) as file:

        json.dump(
            data,
            file,
            indent=2,
            ensure_ascii=False,
        )

    temporary_path.replace(output_path)

    return str(output_path)

def load_github_repository(versioned_url: str,) -> dict:

    repository_url, commit = parse_versioned_url(versioned_url)

    with tempfile.TemporaryDirectory(
        prefix="fraudsearch_git_",
        ignore_cleanup_errors=True,
    ) as temporary_directory:

        repository_path = str(
            Path(temporary_directory) / "repository"
        )

        try:
            clone_repository(
                repository_url=repository_url,
                destination=repository_path,
            )
            with Repo(repository_path) as repo:
                repo.git.checkout(commit)
            metadata = get_repository_metadata(
                repository_path,
                repository_url,
            )
        except Exception:
            download_repository_archive(
                repository_url=repository_url,
                commit=commit,
                destination=repository_path,
            )
            parsed = urlparse(repository_url)
            metadata = {
                "repository_url": repository_url,
                "repository_name": Path(parsed.path).name.removesuffix(".git"),
                "branch": None,
                "commit_hash": commit,
                "commit_message": None,
                "commit_date": None,
                "extraction_date": datetime.now(timezone.utc).isoformat(),
            }

        python_files, config_files = scan_repository(
            repository_path
        )

        extracted_files = extract_python_files(
            python_files,
            repository_path,
        )

        extracted_configs = extract_config_files(
            config_files,
            repository_path,
        )

        successful_files = sum(
            file["read_successfully"]
            for file in extracted_files
        )

        successful_configs = sum(
            file["read_successfully"]
            for file in extracted_configs
        )

        intermediate = {
            "repository_metadata": metadata,

            "file_statistics": {
                "total_python_files": len(extracted_files),
                "successfully_read": successful_files,
                "failed_files": (
                    len(extracted_files) - successful_files
                ),
                "total_config_files": len(extracted_configs),
                "configs_read": successful_configs,
                "failed_configs": (
                    len(extracted_configs) - successful_configs
                ),
            },

            "source_files": extracted_files,
            "config_files": extracted_configs,
        }

        intermediate_path = save_intermediate(
            intermediate
        )

    return {
        "intermediate_path": intermediate_path,
        "file_statistics": intermediate["file_statistics"],
    }