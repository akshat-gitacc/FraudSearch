from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Union

from backend.llm_extraction.chunker import (
    Chunk,
    DEFAULT_MAX_CHUNK_CHARS,
    chunk_paper_inputs,
    split_chunk_in_half,
)
from backend.llm_extraction.groq_client import GroqClient, GroqClientError, GroqTruncationError
from backend.llm_extraction.prompts import PAPER_SYSTEM_PROMPT, build_paper_extraction_messages


def _load_xml_input(value: Optional[Union[str, Path]], default_name: str) -> tuple[Optional[str], Optional[str]]:
    if value is None:
        return None, None
    if isinstance(value, Path):
        return value.read_text(encoding="utf-8"), value.name
    candidate_path = Path(value)
    if "\n" not in value and len(value) < 512 and candidate_path.exists() and candidate_path.is_file():
        return candidate_path.read_text(encoding="utf-8"), candidate_path.name
    return value, default_name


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


def _make_cache_key(model: Optional[str], prompt_text: str, raw_text: str) -> str:
    payload = f"{model or ''}|{hashlib.sha256(prompt_text.encode('utf-8')).hexdigest()}|{raw_text}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _complete_paper_chunk_recursive(
    chunk: Chunk,
    client: GroqClient,
    chunk_texts: Dict[str, str],
) -> List[Dict[str, Any]]:
    chunk_texts[chunk.chunk_id] = chunk.raw_text
    messages = build_paper_extraction_messages(chunk)
    try:
        response = client.complete_json(messages)
        return _attach_chunk_context(_extract_candidates_from_response(response), chunk)
    except GroqTruncationError:
        split_pair = split_chunk_in_half(chunk)
        if split_pair is None:
            raise
        left_chunk, right_chunk = split_pair
        left_items = _complete_paper_chunk_recursive(left_chunk, client, chunk_texts)
        right_items = _complete_paper_chunk_recursive(right_chunk, client, chunk_texts)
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


def extract_paper(
    docling_xml: Optional[Union[str, Path]] = None,
    grobid_xml: Optional[Union[str, Path]] = None,
    groq_client: Optional[GroqClient] = None,
    source_id: str = "PAPER_001",
    title: Optional[str] = None,
    url: Optional[str] = None,
    max_chunk_chars: int = DEFAULT_MAX_CHUNK_CHARS,
    checkpoint_path: Optional[Union[str, Path]] = None,
    resume: bool = True,
    on_progress: Optional[Callable[[int, int, str, str], None]] = None,
) -> Dict[str, Any]:
    docling_content, docling_name = _load_xml_input(docling_xml, "docling.xml")
    grobid_content, grobid_name = _load_xml_input(grobid_xml, "grobid.tei.xml")

    if not docling_content and not grobid_content:
        raise ValueError("At least one of docling_xml or grobid_xml must be provided.")

    source_files: List[str] = []
    parsers_used: List[str] = []
    if docling_content and docling_name:
        source_files.append(docling_name)
        parsers_used.append("docling")
    if grobid_content and grobid_name:
        source_files.append(grobid_name)
        parsers_used.append("grobid")

    chunks = chunk_paper_inputs(
        docling_xml=docling_content,
        grobid_xml=grobid_content,
        docling_source_file=docling_name or "docling.xml",
        grobid_source_file=grobid_name or "grobid.tei.xml",
        max_chars=max_chunk_chars,
    )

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

    total = len(chunks)
    model_name = getattr(client, "model", None)
    for idx, chunk in enumerate(chunks, start=1):
        chunk_texts[chunk.chunk_id] = chunk.raw_text
        cache_key = _make_cache_key(model_name, PAPER_SYSTEM_PROMPT, chunk.raw_text)
        cached = chunk_state.get(chunk.chunk_id)

        if (
            resume
            and isinstance(cached, dict)
            and cached.get("status") == "ok"
            and cached.get("cache_key") == cache_key
        ):
            items_processed += 1
            cached_candidates = cached.get("candidates") or []
            all_candidates.extend(_attach_chunk_context(cached_candidates, chunk))
            if on_progress:
                on_progress(idx, total, chunk.chunk_id, "cached")
            continue

        try:
            enriched_candidates = _complete_paper_chunk_recursive(chunk, client, chunk_texts)
            # Store sub-chunk context on cached entries when split occurred, or raw candidates when not split.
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
            all_candidates.extend(enriched_candidates)
            if on_progress:
                on_progress(idx, total, chunk.chunk_id, "ok")
        except (GroqClientError, Exception) as exc:
            error_msg = f"Failed chunk '{chunk.source_ref}': {exc}"
            chunk_state[chunk.chunk_id] = {
                "status": "failed",
                "source_ref": chunk.source_ref,
                "cache_key": cache_key,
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
        warnings.append("No paper chunks were generated from the provided XML inputs.")

    return {
        "source": {
            "source_type": "paper",
            "id": source_id,
            "title": title,
            "url": url,
            "parser": {
                "name": "+".join(parsers_used),
                "version": None,
            },
            "source_files": source_files,
            "commit_hash": None,
            "extraction_date": None,
        },
        "llm_model": getattr(client, "model", None),
        "chunks": chunks,
        "chunk_texts": chunk_texts,
        "full_corpus_texts": [t for t in (docling_content, grobid_content) if t],
        "candidates": all_candidates,
        "coverage": {
            "unit": "sections",
            "items_discovered": total,
            "items_processed": items_processed,
            "items_failed": items_failed,
            "uninspected_scope": list(dict.fromkeys(uninspected_scope)),
            "warnings": warnings,
        },
        "checkpoint_path": str(ckpt_file) if ckpt_file else None,
    }
