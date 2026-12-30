from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Union

from backend.llm_extraction.chunker import Chunk, DEFAULT_MAX_CHUNK_CHARS, chunk_git_json
from backend.llm_extraction.groq_client import GroqClient, GroqClientError
from backend.llm_extraction.prompts import build_code_extraction_messages


def _load_git_input(value: Union[str, Path, Dict[str, Any]]) -> tuple[Dict[str, Any], str]:
    if isinstance(value, dict):
        repo_name = (value.get("repository_metadata") or {}).get("repository_name") or "git_parsed.json"
        return value, repo_name
    path = Path(value)
    if not path.exists() or not path.is_file():
        raise FileNotFoundError(f"Git parser JSON not found: {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Git parser JSON root must be an object.")
    return data, path.name


def _atomic_write_json(path: Path, data: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    with tmp_path.open("w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2, ensure_ascii=False)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp_path, path)


def _load_checkpoint(path: Optional[Path]) -> Dict[str, Any]:
    if path is None or not path.exists():
        return {"chunks": {}}
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict) and isinstance(loaded.get("chunks"), dict):
            return loaded
    except (OSError, json.JSONDecodeError):
        pass
    return {"chunks": {}}


def _extract_candidates_from_response(response: Dict[str, Any]) -> List[Dict[str, Any]]:
    raw = response.get("candidates")
    if isinstance(raw, list):
        return [item for item in raw if isinstance(item, dict)]
    return []


def _attach_chunk_context(
    candidates: List[Dict[str, Any]],
    chunk: Chunk,
) -> List[Dict[str, Any]]:
    enriched: List[Dict[str, Any]] = []
    for item in candidates:
        entry = dict(item)
        entry["_chunk_id"] = chunk.chunk_id
        entry["_source_ref"] = chunk.source_ref
        entry["_chunk_unit_kind"] = chunk.unit_kind
        entry["_chunk_location"] = dict(chunk.location)
        enriched.append(entry)
    return enriched


def extract_code(
    git_input: Union[str, Path, Dict[str, Any]],
    groq_client: Optional[GroqClient] = None,
    source_id: Optional[str] = None,
    max_chunk_chars: int = DEFAULT_MAX_CHUNK_CHARS,
    checkpoint_path: Optional[Union[str, Path]] = None,
    resume: bool = True,
    on_progress: Optional[Callable[[int, int, str, str], None]] = None,
) -> Dict[str, Any]:
    git_data, input_name = _load_git_input(git_input)
    repo_meta = git_data.get("repository_metadata") or {}
    resolved_id = source_id or repo_meta.get("repository_name") or "CODE_001"

    chunks = chunk_git_json(git_data, max_chars=max_chunk_chars)

    client = groq_client if groq_client is not None else GroqClient()
    ckpt_file = Path(checkpoint_path) if checkpoint_path else None
    checkpoint = _load_checkpoint(ckpt_file) if resume else {"chunks": {}}
    chunk_state = checkpoint["chunks"]

    all_candidates: List[Dict[str, Any]] = []
    chunk_texts: Dict[str, str] = {}
    items_processed = 0
    items_failed = 0
    uninspected_scope: List[str] = []
    warnings: List[str] = []

    for file_entry in git_data.get("files") or []:
        if not file_entry.get("extraction_successfully"):
            rel = file_entry.get("relative_path") or "unknown.py"
            uninspected_scope.append(rel)
            warnings.append(f"Source file failed parsing prior to LLM extraction: {rel}")

    for cfg_entry in git_data.get("config_files") or []:
        if not cfg_entry.get("extraction_successfully"):
            rel = cfg_entry.get("relative_path") or "unknown_config"
            uninspected_scope.append(rel)
            warnings.append(f"Config file failed parsing prior to LLM extraction: {rel}")

    total = len(chunks)
    for idx, chunk in enumerate(chunks, start=1):
        chunk_texts[chunk.chunk_id] = chunk.raw_text
        cached = chunk_state.get(chunk.chunk_id)

        if resume and isinstance(cached, dict) and cached.get("status") == "ok":
            items_processed += 1
            cached_candidates = cached.get("candidates") or []
            all_candidates.extend(_attach_chunk_context(cached_candidates, chunk))
            if on_progress:
                on_progress(idx, total, chunk.chunk_id, "cached")
            continue

        messages = build_code_extraction_messages(chunk)
        try:
            response = client.complete_json(messages)
            candidates = _extract_candidates_from_response(response)
            chunk_state[chunk.chunk_id] = {
                "status": "ok",
                "source_ref": chunk.source_ref,
                "candidates": candidates,
            }
            items_processed += 1
            all_candidates.extend(_attach_chunk_context(candidates, chunk))
            if on_progress:
                on_progress(idx, total, chunk.chunk_id, "ok")
        except (GroqClientError, Exception) as exc:
            error_msg = f"Failed chunk '{chunk.source_ref}': {exc}"
            chunk_state[chunk.chunk_id] = {
                "status": "failed",
                "source_ref": chunk.source_ref,
                "error": str(exc),
                "candidates": [],
            }
            items_failed += 1
            uninspected_scope.append(chunk.source_ref)
            warnings.append(error_msg)
            if on_progress:
                on_progress(idx, total, chunk.chunk_id, "failed")

        if ckpt_file is not None:
            _atomic_write_json(ckpt_file, checkpoint)

    if not chunks:
        warnings.append("No code chunks were generated from the provided Git parser JSON.")

    return {
        "source": {
            "source_type": "code",
            "id": resolved_id,
            "title": repo_meta.get("repository_name"),
            "url": repo_meta.get("repository_url"),
            "parser": {
                "name": "git-parser",
                "version": git_data.get("parser_version"),
            },
            "source_files": [input_name],
            "commit_hash": repo_meta.get("commit_hash"),
            "extraction_date": repo_meta.get("extraction_date"),
        },
        "llm_model": getattr(client, "model", None),
        "chunks": chunks,
        "chunk_texts": chunk_texts,
        "full_corpus_texts": [json.dumps(git_data, ensure_ascii=False)],
        "candidates": all_candidates,
        "coverage": {
            "unit": "files",
            "items_discovered": total,
            "items_processed": items_processed,
            "items_failed": items_failed,
            "uninspected_scope": list(dict.fromkeys(uninspected_scope)),
            "warnings": warnings,
        },
        "checkpoint_path": str(ckpt_file) if ckpt_file else None,
    }
