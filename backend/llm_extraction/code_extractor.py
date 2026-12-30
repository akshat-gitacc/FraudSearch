from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
import os
import threading
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Union

from backend.llm_extraction.chunker import (
    Chunk,
    DEFAULT_MAX_CHUNK_CHARS,
    chunk_git_json,
    split_chunk_in_half,
)
from backend.llm_extraction.deterministic_code_extractor import (
    extract_argparse_chunk_candidates,
    extract_requirements_chunk_candidates,
    extract_sh_chunk_candidates,
)
from backend.llm_extraction.groq_client import GroqClient, GroqClientError, GroqTruncationError
from backend.llm_extraction.prompts import CODE_SYSTEM_PROMPT, build_code_extraction_messages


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


def _make_cache_key(model: Optional[str], prompt_text: str, raw_text: str) -> str:
    payload = f"{model or ''}|{hashlib.sha256(prompt_text.encode('utf-8')).hexdigest()}|{raw_text}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _complete_code_chunk_recursive(
    chunk: Chunk,
    client: GroqClient,
    chunk_texts: Dict[str, str],
) -> List[Dict[str, Any]]:
    chunk_texts[chunk.chunk_id] = chunk.raw_text
    messages = build_code_extraction_messages(chunk)
    try:
        response = client.complete_json(messages)
        return _attach_chunk_context(_extract_candidates_from_response(response), chunk)
    except GroqTruncationError:
        split_pair = split_chunk_in_half(chunk)
        if split_pair is None:
            raise
        left_chunk, right_chunk = split_pair
        left_items = _complete_code_chunk_recursive(left_chunk, client, chunk_texts)
        right_items = _complete_code_chunk_recursive(right_chunk, client, chunk_texts)
        return left_items + right_items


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
    max_concurrency: int = 3,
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

    files_by_path = {
        f.get("relative_path"): f
        for f in (git_data.get("files") or [])
        if f.get("extraction_successfully") and f.get("relative_path")
    }
    configs_by_path = {
        c.get("relative_path"): c
        for c in (git_data.get("config_files") or [])
        if c.get("extraction_successfully") and c.get("relative_path")
    }

    total = len(chunks)
    model_name = getattr(client, "model", None)
    pending: List[tuple[int, Chunk, str, List[Dict[str, Any]]]] = []
    state_lock = threading.Lock()

    for idx, chunk in enumerate(chunks, start=1):
        chunk_texts[chunk.chunk_id] = chunk.raw_text
        rel_path = (chunk.location or {}).get("file")

        # Parse .sh scripts and requirements.txt deterministically in Python.
        if chunk.unit_kind == "script" and rel_path in configs_by_path:
            extracted_cfg = configs_by_path[rel_path].get("extracted_data") or {}
            sh_candidates = extract_sh_chunk_candidates(chunk, extracted_cfg)
            items_processed += 1
            all_candidates.extend(_attach_chunk_context(sh_candidates, chunk))
            if on_progress:
                on_progress(idx, total, chunk.chunk_id, "deterministic_sh")
            continue

        if (
            chunk.unit_kind == "dependency_file"
            and rel_path in configs_by_path
            and (configs_by_path[rel_path].get("file_type") or "").lower() == "txt"
        ):
            extracted_cfg = configs_by_path[rel_path].get("extracted_data") or {}
            req_candidates = extract_requirements_chunk_candidates(chunk, extracted_cfg)
            items_processed += 1
            all_candidates.extend(_attach_chunk_context(req_candidates, chunk))
            if on_progress:
                on_progress(idx, total, chunk.chunk_id, "deterministic_reqs")
            continue

        argparse_candidates: List[Dict[str, Any]] = []
        if not chunk.metadata.get("is_config") and rel_path in files_by_path:
            argparse_candidates = extract_argparse_chunk_candidates(chunk, files_by_path[rel_path])

        cache_key = _make_cache_key(model_name, CODE_SYSTEM_PROMPT, chunk.raw_text)
        cached = chunk_state.get(chunk.chunk_id)

        if (
            resume
            and isinstance(cached, dict)
            and cached.get("status") == "ok"
            and cached.get("cache_key") == cache_key
        ):
            items_processed += 1
            cached_candidates = cached.get("candidates") or []
            all_candidates.extend(_attach_chunk_context(argparse_candidates, chunk))
            all_candidates.extend(_attach_chunk_context(cached_candidates, chunk))
            if on_progress:
                on_progress(idx, total, chunk.chunk_id, "cached")
        else:
            pending.append((idx, chunk, cache_key, argparse_candidates))

    def _process_one(
        item: tuple[int, Chunk, str, List[Dict[str, Any]]],
    ) -> tuple[int, Chunk, str, List[Dict[str, Any]], List[Dict[str, Any]], Optional[str]]:
        idx_val, ch, ckey, arg_cands = item
        local_texts: Dict[str, str] = {}
        try:
            enriched = _complete_code_chunk_recursive(ch, client, local_texts)
            with state_lock:
                chunk_texts.update(local_texts)
            return idx_val, ch, ckey, arg_cands, enriched, None
        except (GroqClientError, Exception) as exc:
            return idx_val, ch, ckey, arg_cands, [], str(exc)

    workers = max(1, min(int(max_concurrency), len(pending))) if pending else 1
    completed_since_save = 0
    if pending:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(_process_one, item) for item in pending]
            for fut in as_completed(futures):
                idx_val, chunk, cache_key, arg_cands, enriched_candidates, err = fut.result()
                if err is None:
                    raw_for_cache = [
                        {k: v for k, v in item.items() if not k.startswith("_")}
                        if item.get("_chunk_id") == chunk.chunk_id
                        else item
                        for item in enriched_candidates
                    ]
                    chunk_state[chunk.chunk_id] = {
                        "status": "ok",
                        "source_ref": chunk.source_ref,
                        "cache_key": cache_key,
                        "candidates": raw_for_cache,
                    }
                    items_processed += 1
                    all_candidates.extend(_attach_chunk_context(arg_cands, chunk))
                    all_candidates.extend(enriched_candidates)
                    if on_progress:
                        on_progress(idx_val, total, chunk.chunk_id, "ok")
                else:
                    chunk_state[chunk.chunk_id] = {
                        "status": "failed",
                        "source_ref": chunk.source_ref,
                        "cache_key": cache_key,
                        "error": err,
                        "candidates": [],
                    }
                    items_failed += 1
                    uninspected_scope.append(chunk.source_ref)
                    warnings.append(f"Failed chunk '{chunk.source_ref}': {err}")
                    if on_progress:
                        on_progress(idx_val, total, chunk.chunk_id, "failed")

                completed_since_save += 1
                if ckpt_file is not None and completed_since_save >= 4:
                    _atomic_write_json(ckpt_file, checkpoint)
                    completed_since_save = 0

        if ckpt_file is not None and completed_since_save > 0:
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
        "full_corpus_texts": [json.dumps(git_data, ensure_ascii=False, default=str)],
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
