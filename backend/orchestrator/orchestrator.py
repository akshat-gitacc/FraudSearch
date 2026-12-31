from __future__ import annotations

import json
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Union
from urllib.parse import urlsplit

from backend.common_format import common_format as cf
from backend.comparison.comparator import compare_documents
from backend.ingestion.git_parser.git_loader import parse_versioned_url
from backend.ingestion.pdf_parser.pdf_loader import PDFLoadError, PDFLoader
from backend.llm_extraction.code_extractor import extract_code
from backend.llm_extraction.extraction_pipeline import normalize_extraction
from backend.llm_extraction.groq_client import GroqClient, GroqClientError
from backend.llm_extraction.paper_extractor import extract_paper
from backend.orchestrator.errors import (
    ComparisonError,
    ExtractionError,
    GroqAPIError,
    GroqRateLimitError,
    InvalidGitHubURLError,
    InvalidPDFError,
    ParsingError,
    PipelineError,
    ReportGenerationError,
    RepositoryCloneError,
    SchemaValidationError,
    error_for_stage,
    is_rate_limit_error,
)
from backend.orchestrator.status import PipelineStage, PipelineStatusTracker

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUTPUT_ROOT = REPO_ROOT / "backend" / "data" / "runs"
DEFAULT_PARSED_PAPER_CACHE = REPO_ROOT / "data" / "parsed_papers"
DEFAULT_PARSED_REPO_CACHE = REPO_ROOT / "backend" / "ingestion" / "data" / "git_parsed"
DEFAULT_CHECKPOINT_DIR = REPO_ROOT / "backend" / "data" / "llm_extracted" / "checkpoints"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _atomic_write_json(path: Path, data: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(path.name + ".tmp")
    with tmp_path.open("w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2, ensure_ascii=False)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp_path, path)


def _find_cached_paper_dir(cache_root: Path, sha256: str) -> Optional[tuple[Path, Dict[str, Any]]]:
    if not cache_root.exists():
        return None
    for metadata_path in sorted(cache_root.glob("*/extraction_metadata.json")):
        try:
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if (metadata.get("source") or {}).get("sha256") != sha256:
            continue
        doc_dir = metadata_path.parent
        extenders = metadata.get("extractors") or {}
        has_xml = any(
            (doc_dir / (info.get("output_path") or "")).is_file()
            for info in extenders.values()
            if isinstance(info, dict) and info.get("status") == "success" and info.get("output_path")
        )
        if has_xml:
            return doc_dir, metadata
    return None


def _copy_parsed_dir(source: Path, target: Path) -> Path:
    if source.resolve() != target.resolve():
        shutil.copytree(source, target, dirs_exist_ok=True)
    return target


def _extract_xml_paths(parsed_dir: Path, document_id: str, metadata: Dict[str, Any]) -> tuple[Optional[Path], Optional[Path]]:
    docling = parsed_dir / "docling" / f"{document_id}.doclang.xml"
    grobid = parsed_dir / "grobid" / f"{document_id}.tei.xml"
    extenders = metadata.get("extractors") or {}
    for key, info in extenders.items():
        if not isinstance(info, dict) or info.get("status") != "success" or not info.get("output_path"):
            continue
        candidate = parsed_dir / info["output_path"]
        if not candidate.is_file():
            continue
        if key == "docling":
            docling = candidate
        elif key in {"grobid", "pypdf"}:
            grobid = candidate
    if not docling.is_file():
        docling_candidates = sorted((parsed_dir / "docling").glob("*.doclang.xml"))
        if len(docling_candidates) == 1:
            docling = docling_candidates[0]
    if not grobid.is_file():
        grobid_candidates = sorted((parsed_dir / "grobid").glob("*.tei.xml"))
        if len(grobid_candidates) == 1:
            grobid = grobid_candidates[0]
    return (docling if docling.is_file() else None, grobid if grobid.is_file() else None)


def _resolve_paper_parse(
    pdf_path: Path,
    paper_root: Path,
    *,
    parsed_paper_dir: Optional[Union[str, Path]],
    reuse_cache: bool,
    force_parse_pdf: bool,
    grobid_url: str,
    source_id: Optional[str],
    cache_root: Path,
) -> Dict[str, Any]:
    pdf_path = Path(pdf_path)
    try:
        loaded = PDFLoader().load(pdf_path)
    except PDFLoadError as exc:
        raise InvalidPDFError(f"Invalid PDF input: {exc}", stage=PipelineStage.PARSING.value, cause=exc) from exc

    resolved_id = source_id or f"PAPER_{loaded.sha256[:8].upper()}"
    parsed_dir: Optional[Path] = None
    metadata: Dict[str, Any] = {}
    reused = False
    parse_status = "success"

    if parsed_paper_dir is not None:
        source_dir = Path(parsed_paper_dir)
        if not source_dir.is_dir():
            raise ParsingError(
                f"Parsed paper directory not found: {source_dir}",
                stage=PipelineStage.PARSING.value,
            )
        metadata_path = source_dir / "extraction_metadata.json"
        if metadata_path.is_file():
            try:
                metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise ParsingError(
                    f"Could not read parsed paper metadata: {exc}",
                    stage=PipelineStage.PARSING.value,
                    cause=exc,
                ) from exc
        if source_id is None:
            resolved_id = metadata.get("document_id") or source_dir.name
        parsed_dir = _copy_parsed_dir(source_dir, paper_root / "parsed" / resolved_id)
        reused = True
        parse_status = (metadata.get("processing") or {}).get("overall_status") or "success"
    elif reuse_cache and not force_parse_pdf:
        cached = _find_cached_paper_dir(cache_root, loaded.sha256)
        if cached is not None:
            cached_dir, metadata = cached
            if source_id is None:
                resolved_id = metadata.get("document_id") or cached_dir.name
            parsed_dir = _copy_parsed_dir(cached_dir, paper_root / "parsed" / resolved_id)
            reused = True
            parse_status = (metadata.get("processing") or {}).get("overall_status") or "success"

    if parsed_dir is None:
        try:
            from backend.ingestion.pdf_parser.pdf_parser import PDFParser
        except Exception as exc:  # pragma: no cover - dependency import failure
            raise ParsingError(
                f"PDF parser is unavailable: {exc}",
                stage=PipelineStage.PARSING.value,
                cause=exc,
            ) from exc

        parser = PDFParser(
            output_root=paper_root / "parsed",
            grobid_url=grobid_url,
        )
        try:
            try:
                result = parser.parse(pdf_path, document_id=resolved_id)
            except PDFLoadError as exc:
                raise InvalidPDFError(
                    f"Invalid PDF input: {exc}",
                    stage=PipelineStage.PARSING.value,
                    cause=exc,
                ) from exc
            except Exception as exc:
                raise ParsingError(
                    f"PDF parsing failed: {exc}",
                    stage=PipelineStage.PARSING.value,
                    cause=exc,
                ) from exc
        finally:
            try:
                parser.close()
            except Exception:
                pass

        parse_status = result.get("status") or "success"
        if parse_status == "failed":
            extractor_errors = {
                name: (info or {}).get("error")
                for name, info in (result.get("extractors") or {}).items()
                if isinstance(info, dict) and info.get("error")
            }
            raise ParsingError(
                "Both PDF extractors failed.",
                stage=PipelineStage.PARSING.value,
                details={"extractors": extractor_errors},
            )
        resolved_id = result["document_id"]
        parsed_dir = _copy_parsed_dir(
            Path(result["output_directory"]),
            paper_root / "parsed" / resolved_id,
        )
        metadata_path = parsed_dir / "extraction_metadata.json"
        if metadata_path.is_file():
            try:
                metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                metadata = {}

    docling_xml, grobid_xml = _extract_xml_paths(parsed_dir, resolved_id, metadata)
    if docling_xml is None and grobid_xml is None:
        raise ParsingError(
            f"No valid parsed XML found for paper '{resolved_id}'.",
            stage=PipelineStage.PARSING.value,
            details={"parsed_dir": str(parsed_dir)},
        )

    return {
        "document_id": resolved_id,
        "pdf_path": str(pdf_path),
        "sha256": loaded.sha256,
        "page_count": loaded.page_count,
        "parsed_dir": str(parsed_dir),
        "metadata_path": str(parsed_dir / "extraction_metadata.json") if (parsed_dir / "extraction_metadata.json").is_file() else None,
        "docling_xml": str(docling_xml) if docling_xml else None,
        "grobid_xml": str(grobid_xml) if grobid_xml else None,
        "metadata": metadata,
        "parse_status": parse_status,
        "reused": reused,
    }


def _clone_and_parse_repository(versioned_url: str, parsed_output_path: Path) -> tuple[Dict[str, Any], Optional[Path]]:
    """Clone a versioned GitHub URL, parse it, and return parsed data plus intermediate path."""
    try:
        from backend.ingestion.git_parser.git_loader import load_github_repository
        from backend.ingestion.git_parser.git_parser import parse_intermediate_file
    except Exception as exc:  # pragma: no cover - dependency import failure
        raise ParsingError(f"Git parser is unavailable: {exc}", stage=PipelineStage.PARSING.value, cause=exc) from exc

    try:
        loaded = load_github_repository(versioned_url)
    except Exception as exc:
        raise RepositoryCloneError(
            f"Could not clone or checkout repository '{versioned_url}': {exc}",
            stage=PipelineStage.PARSING.value,
            cause=exc,
        ) from exc

    intermediate_path = Path(loaded["intermediate_path"])
    try:
        parse_intermediate_file(
            intermediate_path,
            output_path=str(parsed_output_path),
            pretty=True,
        )
        parsed_data = json.loads(parsed_output_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ParsingError(
            f"Repository parsing failed: {exc}",
            stage=PipelineStage.PARSING.value,
            cause=exc,
        ) from exc
    return parsed_data, intermediate_path


def _resolve_repo_parse(
    repo_url: str,
    code_root: Path,
    *,
    repo_json_path: Optional[Union[str, Path]],
    reuse_cache: bool,
    force_parse_repo: bool,
    cache_root: Path,
) -> Dict[str, Any]:
    try:
        git_url, requested_commit = parse_versioned_url(repo_url)
    except ValueError as exc:
        raise InvalidGitHubURLError(
            f"Invalid versioned GitHub repository URL: {exc}",
            stage=PipelineStage.PARSING.value,
            details={"repository_url": repo_url},
            cause=exc,
        ) from exc

    repo_name = Path(urlsplit(git_url).path).name.removesuffix(".git")
    parsed_target = code_root / "parsed" / "repository_parsed.json"
    parsed_target.parent.mkdir(parents=True, exist_ok=True)
    intermediate_target: Optional[Path] = None
    reused = False
    parsed_data: Optional[Dict[str, Any]] = None

    if repo_json_path is not None:
        source = Path(repo_json_path)
        if not source.is_file():
            raise ParsingError(
                f"Repository parser JSON not found: {source}",
                stage=PipelineStage.PARSING.value,
            )
        try:
            parsed_data = json.loads(source.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ParsingError(
                f"Could not read repository parser JSON: {exc}",
                stage=PipelineStage.PARSING.value,
                cause=exc,
            ) from exc
        if not isinstance(parsed_data, dict):
            raise ParsingError(
                "Repository parser JSON root must be an object.",
                stage=PipelineStage.PARSING.value,
            )
        if not isinstance(parsed_data.get("files"), list) or not isinstance(parsed_data.get("config_files"), list):
            raise ParsingError(
                "Repository parser JSON must contain 'files' and 'config_files' arrays.",
                stage=PipelineStage.PARSING.value,
            )
        _atomic_write_json(parsed_target, parsed_data)
        reused = True
    else:
        cached_path = cache_root / f"{repo_name}_{requested_commit[:12]}.json"
        if reuse_cache and not force_parse_repo and cached_path.is_file():
            try:
                candidate = json.loads(cached_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                candidate = None
            if isinstance(candidate, dict):
                meta = candidate.get("repository_metadata") or {}
                if meta.get("commit_hash") == requested_commit:
                    parsed_data = candidate
                    _atomic_write_json(parsed_target, parsed_data)
                    reused = True

        if parsed_data is None:
            parsed_data, intermediate_path = _clone_and_parse_repository(
                repo_url, parsed_target
            )
            if intermediate_path is not None and intermediate_path.is_file():
                intermediate_target = code_root / "parsed" / "repository_intermediate.json"
                shutil.copy2(intermediate_path, intermediate_target)

    metadata = parsed_data.get("repository_metadata") or {}
    file_statistics = parsed_data.get("file_statistics") or {}
    warnings: List[str] = []
    failed_files = int(file_statistics.get("failed_files") or 0)
    failed_configs = int(file_statistics.get("failed_configs") or 0)
    if failed_files:
        warnings.append(f"Repository parser failed to parse {failed_files} source file(s).")
    if failed_configs:
        warnings.append(f"Repository parser failed to parse {failed_configs} config file(s).")

    return {
        "repository_name": repo_name,
        "repository_url": metadata.get("repository_url") or repo_url,
        "requested_url": repo_url,
        "requested_commit": requested_commit,
        "commit_hash": metadata.get("commit_hash") or requested_commit,
        "commit_date": metadata.get("commit_date"),
        "parsed_path": str(parsed_target),
        "intermediate_path": str(intermediate_target) if intermediate_target else None,
        "metadata": metadata,
        "file_statistics": file_statistics,
        "warnings": warnings,
        "reused": reused,
    }


def _prepare_checkpoint(provided: Optional[Union[str, Path]], target: Path) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    if provided is not None:
        source = Path(provided)
        if source.is_file() and source.resolve() != target.resolve():
            shutil.copy2(source, target)
    return target


def _coverage_side_summary(document: Dict[str, Any]) -> Dict[str, Any]:
    source = document.get("source") or {}
    return {
        "document_id": source.get("id"),
        "source_files": source.get("source_files") or [],
        "commit_hash": source.get("commit_hash"),
        "coverage": document.get("coverage") or {},
        "coverage_complete": cf.coverage_is_complete(document.get("coverage") or {}),
        "entity_count": len(document.get("entities") or []),
        "evidence_count": len(document.get("evidence") or []),
        "validation_status": (document.get("normalization") or {}).get("validation_status"),
        "normalization_warnings": (document.get("normalization") or {}).get("warnings") or [],
    }


def _verify_extraction_coverage(side: str, extraction: Dict[str, Any]) -> List[str]:
    coverage = extraction.get("coverage") or {}
    warnings = list(coverage.get("warnings") or [])
    discovered = int(coverage.get("items_discovered") or 0)
    processed = int(coverage.get("items_processed") or 0)
    failed = int(coverage.get("items_failed") or 0)
    if discovered == 0:
        raise ExtractionError(
            f"No {side} chunks were produced for LLM extraction.",
            stage=PipelineStage.EXTRACTING.value,
            details={"side": side},
        )
    if failed > 0 and processed == 0:
        joined = " ".join(warnings)
        if any(token in joined.lower() for token in ("rate limit", "ratelimit", "429", "too many requests")):
            raise GroqRateLimitError(
                f"Groq API rate limit stopped all {side} extraction chunks.",
                stage=PipelineStage.EXTRACTING.value,
                details={"side": side, "warnings": warnings[:10]},
            )
        raise ExtractionError(
            f"All {side} extraction chunks failed.",
            stage=PipelineStage.EXTRACTING.value,
            details={"side": side, "warnings": warnings[:10]},
        )
    return warnings


def _build_traceability(
    run_id: str,
    report: Dict[str, Any],
    paper_doc: Dict[str, Any],
    code_doc: Dict[str, Any],
    paper_info: Dict[str, Any],
    repo_info: Dict[str, Any],
    paths: Dict[str, str],
) -> Dict[str, Any]:
    paper_ev = cf.evidence_by_id(paper_doc)
    code_ev = cf.evidence_by_id(code_doc)

    def side_entry(side: str, side_summary: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        if not side_summary:
            return None
        ev_map = paper_ev if side == "paper" else code_ev
        evidence = []
        for ev_id in side_summary.get("source_refs") or []:
            ev = ev_map.get(ev_id)
            if not ev:
                continue
            evidence.append(
                {
                    "evidence_id": ev["id"],
                    "kind": ev["kind"],
                    "location": ev["location"],
                    "excerpt": ev["excerpt"],
                }
            )
        if side == "paper":
            return {
                "document_id": report["paper"]["document_id"],
                "source_files": report["paper"]["source_files"],
                "entity_ids": side_summary["entity_ids"],
                "source_refs": side_summary["source_refs"],
                "evidence": evidence,
                "extraction_document": paths["paper_document"],
            }
        return {
            "document_id": report["code"]["document_id"],
            "source_files": report["code"]["source_files"],
            "commit_hash": report["code"]["commit_hash"],
            "repository_url": repo_info.get("repository_url"),
            "entity_ids": side_summary["entity_ids"],
            "source_refs": side_summary["source_refs"],
            "evidence": evidence,
            "extraction_document": paths["code_document"],
        }

    findings = []
    for finding in report.get("findings") or []:
        paper_side = side_entry("paper", finding.get("paper"))
        code_side = side_entry("code", finding.get("code"))
        findings.append(
            {
                "finding_id": finding["id"],
                "category": finding["category"],
                "status": finding["status"],
                "severity": finding["severity"],
                "key": finding["key"],
                "title": finding["title"],
                "paper": paper_side,
                "code": code_side,
                "extraction_records": {
                    "paper": {
                        "output_file": paths["paper_document"],
                        "entity_ids": paper_side["entity_ids"] if paper_side else [],
                        "evidence_ids": paper_side["source_refs"] if paper_side else [],
                    },
                    "code": {
                        "output_file": paths["code_document"],
                        "commit_hash": report["code"]["commit_hash"],
                        "entity_ids": code_side["entity_ids"] if code_side else [],
                        "evidence_ids": code_side["source_refs"] if code_side else [],
                    },
                },
            }
        )

    return {
        "schema_version": "1.0",
        "run_id": run_id,
        "generated_at": _now(),
        "paper": {
            "document_id": report["paper"]["document_id"],
            "source_files": report["paper"]["source_files"],
            "pdf_path": paper_info.get("pdf_path"),
            "pdf_sha256": paper_info.get("sha256"),
            "parsed_dir": paper_info.get("parsed_dir"),
            "parsed_metadata": paper_info.get("metadata_path"),
            "extraction_document": paths["paper_document"],
            "extraction_checkpoint": paths["paper_checkpoint"],
        },
        "code": {
            "document_id": report["code"]["document_id"],
            "source_files": report["code"]["source_files"],
            "repository_url": repo_info.get("repository_url"),
            "requested_url": repo_info.get("requested_url"),
            "commit_hash": report["code"]["commit_hash"],
            "parsed_repository": repo_info.get("parsed_path"),
            "intermediate_repository": repo_info.get("intermediate_path"),
            "extraction_document": paths["code_document"],
            "extraction_checkpoint": paths["code_checkpoint"],
        },
        "findings": findings,
    }


def run_pipeline(
    pdf_path: Union[str, Path],
    repo_url: str,
    *,
    output_dir: Optional[Union[str, Path]] = None,
    source_id: Optional[str] = None,
    repo_source_id: Optional[str] = None,
    groq_client: Any = None,
    model: Optional[str] = None,
    max_tokens: int = 4096,
    resume: bool = True,
    max_concurrency: int = 3,
    max_chunk_chars: int = 6000,
    include_hedged: bool = False,
    rel_tol: float = 1e-4,
    abs_tol: float = 1e-6,
    parsed_paper_dir: Optional[Union[str, Path]] = None,
    repo_json_path: Optional[Union[str, Path]] = None,
    paper_checkpoint: Optional[Union[str, Path]] = None,
    code_checkpoint: Optional[Union[str, Path]] = None,
    force_parse_pdf: bool = False,
    force_parse_repo: bool = False,
    reuse_parsed_cache: bool = True,
    grobid_url: str = "http://localhost:8070",
    on_stage: Optional[Any] = None,
) -> Dict[str, Any]:
    """Run the complete FraudSearch workflow: PDF + GitHub repo -> comparison report."""
    run_id = f"RUN_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"
    output_root = Path(output_dir) if output_dir is not None else DEFAULT_OUTPUT_ROOT / run_id
    output_root = output_root.resolve()
    output_root.mkdir(parents=True, exist_ok=True)

    paper_root = output_root / "paper"
    code_root = output_root / "code"
    report_root = output_root / "report"
    for directory in (paper_root, code_root, report_root):
        directory.mkdir(parents=True, exist_ok=True)

    status_path = output_root / "status.json"
    tracker = PipelineStatusTracker(status_path, run_id)
    warnings: List[str] = []
    partial_reasons: List[str] = []
    result_paths: Dict[str, str] = {
        "status": str(status_path),
        "manifest": str(output_root / "manifest.json"),
        "traceability": str(output_root / "traceability.json"),
        "paper_document": str(paper_root / "output1.json"),
        "code_document": str(code_root / "output2.json"),
        "paper_checkpoint": str(paper_root / "extraction_checkpoint.json"),
        "code_checkpoint": str(code_root / "extraction_checkpoint.json"),
        "report": str(report_root / "comparison_report.json"),
    }
    # Remove stale generated artifacts from an earlier run in this output folder.
    # Parsed inputs and checkpoints are kept so resume still works.
    for stale_key in ("manifest", "traceability", "paper_document", "code_document", "report"):
        stale_path = Path(result_paths[stale_key])
        if stale_path.is_file():
            try:
                stale_path.unlink()
            except OSError:
                pass

    def notify(stage: PipelineStage) -> None:
        if on_stage:
            try:
                on_stage(stage.value, tracker.snapshot())
            except Exception:
                pass

    def add_warning(message: str) -> None:
        if message and message not in warnings:
            warnings.append(message)
            tracker.add_warning(message)

    def add_partial_reason(message: str) -> None:
        if message and message not in partial_reasons:
            partial_reasons.append(message)

    paper_info: Dict[str, Any] = {}
    repo_info: Dict[str, Any] = {}
    paper_doc: Optional[Dict[str, Any]] = None
    code_doc: Optional[Dict[str, Any]] = None
    report: Optional[Dict[str, Any]] = None

    try:
        # ------------------------------------------------------------------
        # PARSING
        # ------------------------------------------------------------------
        tracker.complete_stage(PipelineStage.QUEUED.value, "Inputs accepted for processing.")
        tracker.set_stage(PipelineStage.PARSING.value, "Validating inputs and parsing PDF and repository.")
        notify(PipelineStage.PARSING)
        paper_info = _resolve_paper_parse(
            Path(pdf_path),
            paper_root,
            parsed_paper_dir=parsed_paper_dir,
            reuse_cache=reuse_parsed_cache,
            force_parse_pdf=force_parse_pdf,
            grobid_url=grobid_url,
            source_id=source_id,
            cache_root=DEFAULT_PARSED_PAPER_CACHE,
        )
        repo_info = _resolve_repo_parse(
            repo_url,
            code_root,
            repo_json_path=repo_json_path,
            reuse_cache=reuse_parsed_cache,
            force_parse_repo=force_parse_repo,
            cache_root=DEFAULT_PARSED_REPO_CACHE,
        )
        if paper_info.get("parse_status") in {"partial_success", "failed"}:
            add_warning(f"PDF parse metadata reports status '{paper_info.get('parse_status')}'.")
            add_partial_reason("Partial PDF parsing (one extractor failed or parse status is not success).")
        if not paper_info.get("docling_xml") and not paper_info.get("grobid_xml"):
            raise ParsingError("No parsed paper XML is available for extraction.")
        for repo_warning in repo_info.get("warnings") or []:
            add_warning(repo_warning)
            add_partial_reason(repo_warning)
        tracker.complete_stage(
            PipelineStage.PARSING.value,
            "Parsing finished.",
            details={
                "paper": {
                    "document_id": paper_info.get("document_id"),
                    "reused": paper_info.get("reused"),
                    "docling_xml": paper_info.get("docling_xml"),
                    "grobid_xml": paper_info.get("grobid_xml"),
                },
                "repository": {
                    "name": repo_info.get("repository_name"),
                    "commit_hash": repo_info.get("commit_hash"),
                    "reused": repo_info.get("reused"),
                    "parsed_path": repo_info.get("parsed_path"),
                },
            },
        )

        # ------------------------------------------------------------------
        # EXTRACTING
        # ------------------------------------------------------------------
        tracker.set_stage(PipelineStage.EXTRACTING.value, "Running LLM extraction on paper and repository.")
        notify(PipelineStage.EXTRACTING)
        if groq_client is None:
            try:
                client = GroqClient(model=model, max_tokens=max_tokens)
            except GroqClientError as exc:
                raise GroqAPIError(
                    f"Groq client could not be created: {exc}",
                    stage=PipelineStage.EXTRACTING.value,
                    cause=exc,
                ) from exc
        else:
            client = groq_client

        paper_ckpt = _prepare_checkpoint(paper_checkpoint, Path(result_paths["paper_checkpoint"]))
        code_ckpt = _prepare_checkpoint(code_checkpoint, Path(result_paths["code_checkpoint"]))

        def paper_progress(done: int, total: int, chunk_id: str, state: str) -> None:
            tracker.update_progress(
                {
                    "side": "paper",
                    "progress": {"done": done, "total": total, "chunk_id": chunk_id, "state": state},
                }
            )

        def code_progress(done: int, total: int, chunk_id: str, state: str) -> None:
            tracker.update_progress(
                {
                    "side": "code",
                    "progress": {"done": done, "total": total, "chunk_id": chunk_id, "state": state},
                }
            )

        try:
            paper_extraction = extract_paper(
                docling_xml=paper_info.get("docling_xml"),
                grobid_xml=paper_info.get("grobid_xml"),
                groq_client=client,
                source_id=paper_info["document_id"],
                checkpoint_path=paper_ckpt,
                resume=resume,
                max_concurrency=max_concurrency,
                max_chunk_chars=max_chunk_chars,
                on_progress=paper_progress,
            )
        except PipelineError:
            raise
        except Exception as exc:
            if is_rate_limit_error(exc):
                raise GroqRateLimitError(
                    f"Groq API rate limit during paper extraction: {exc}",
                    stage=PipelineStage.EXTRACTING.value,
                    cause=exc,
                ) from exc
            if isinstance(exc, GroqClientError):
                raise GroqAPIError(
                    f"Groq API failure during paper extraction: {exc}",
                    stage=PipelineStage.EXTRACTING.value,
                    cause=exc,
                ) from exc
            raise ExtractionError(
                f"Paper extraction failed: {exc}",
                stage=PipelineStage.EXTRACTING.value,
                cause=exc,
            ) from exc

        for warning_text in _verify_extraction_coverage("paper", paper_extraction):
            if "Failed chunk" in warning_text or "failed" in warning_text.lower():
                add_warning(warning_text)
        if not cf.coverage_is_complete(paper_extraction.get("coverage") or {}):
            add_partial_reason("Paper extraction coverage is incomplete.")

        try:
            code_extraction = extract_code(
                git_input=repo_info["parsed_path"],
                groq_client=client,
                source_id=repo_source_id or repo_info.get("repository_name"),
                checkpoint_path=code_ckpt,
                resume=resume,
                max_concurrency=max_concurrency,
                max_chunk_chars=max_chunk_chars,
                on_progress=code_progress,
            )
        except PipelineError:
            raise
        except Exception as exc:
            if is_rate_limit_error(exc):
                raise GroqRateLimitError(
                    f"Groq API rate limit during code extraction: {exc}",
                    stage=PipelineStage.EXTRACTING.value,
                    cause=exc,
                ) from exc
            if isinstance(exc, GroqClientError):
                raise GroqAPIError(
                    f"Groq API failure during code extraction: {exc}",
                    stage=PipelineStage.EXTRACTING.value,
                    cause=exc,
                ) from exc
            raise ExtractionError(
                f"Code extraction failed: {exc}",
                stage=PipelineStage.EXTRACTING.value,
                cause=exc,
            ) from exc

        for warning_text in _verify_extraction_coverage("code", code_extraction):
            if "Failed chunk" in warning_text or "failed" in warning_text.lower():
                add_warning(warning_text)
        if not cf.coverage_is_complete(code_extraction.get("coverage") or {}):
            add_partial_reason("Code extraction coverage is incomplete.")

        tracker.complete_stage(
            PipelineStage.EXTRACTING.value,
            "LLM extraction finished.",
            details={
                "paper": {
                    "chunks_discovered": (paper_extraction.get("coverage") or {}).get("items_discovered"),
                    "chunks_processed": (paper_extraction.get("coverage") or {}).get("items_processed"),
                    "chunks_failed": (paper_extraction.get("coverage") or {}).get("items_failed"),
                },
                "code": {
                    "chunks_discovered": (code_extraction.get("coverage") or {}).get("items_discovered"),
                    "chunks_processed": (code_extraction.get("coverage") or {}).get("items_processed"),
                    "chunks_failed": (code_extraction.get("coverage") or {}).get("items_failed"),
                },
            },
        )

        # ------------------------------------------------------------------
        # NORMALIZING
        # ------------------------------------------------------------------
        tracker.set_stage(PipelineStage.NORMALIZING.value, "Normalizing and validating both Common Format documents.")
        notify(PipelineStage.NORMALIZING)
        normalized_paper = normalize_extraction(paper_extraction)
        normalized_code = normalize_extraction(code_extraction)
        paper_doc = normalized_paper["document"]
        code_doc = normalized_code["document"]
        _atomic_write_json(Path(result_paths["paper_document"]), paper_doc)
        _atomic_write_json(Path(result_paths["code_document"]), code_doc)

        schema_errors: List[str] = []
        for side, normalized in (("paper", normalized_paper), ("code", normalized_code)):
            errors = cf.validate_document(normalized["document"])
            if not errors:
                errors = list(normalized.get("validation_errors") or [])
            if errors:
                schema_errors.extend(f"{side}: {message}" for message in errors)
        if schema_errors:
            raise SchemaValidationError(
                "Normalized Common Format document failed validation.",
                stage=PipelineStage.NORMALIZING.value,
                details={"errors": schema_errors[:20]},
            )

        for side, document in (("paper", paper_doc), ("code", code_doc)):
            coverage = document.get("coverage") or {}
            if not cf.coverage_is_complete(coverage):
                add_partial_reason(f"{side} document coverage is not complete.")
            norm_warnings = (document.get("normalization") or {}).get("warnings") or []
            for message in norm_warnings:
                if "Rejected" in message or "weak evidence" in message:
                    add_warning(f"{side}: {message}")

        tracker.complete_stage(
            PipelineStage.NORMALIZING.value,
            "Documents normalized and validated.",
            details={
                "paper_entities": len(paper_doc.get("entities") or []),
                "code_entities": len(code_doc.get("entities") or []),
                "paper_evidence": len(paper_doc.get("evidence") or []),
                "code_evidence": len(code_doc.get("evidence") or []),
            },
        )

        # ------------------------------------------------------------------
        # COMPARING
        # ------------------------------------------------------------------
        tracker.set_stage(PipelineStage.COMPARING.value, "Running the comparison engine.")
        notify(PipelineStage.COMPARING)
        try:
            report = compare_documents(
                paper_doc,
                code_doc,
                rel_tol=rel_tol,
                abs_tol=abs_tol,
                include_hedged=include_hedged,
            )
        except ValueError as exc:
            message = str(exc)
            if "Invalid" in message:
                raise SchemaValidationError(
                    f"Document schema validation failed during comparison: {message}",
                    stage=PipelineStage.COMPARING.value,
                    cause=exc,
                ) from exc
            raise ComparisonError(
                f"Comparison failed: {message}",
                stage=PipelineStage.COMPARING.value,
                cause=exc,
            ) from exc
        except Exception as exc:
            raise ComparisonError(
                f"Comparison failed: {exc}",
                stage=PipelineStage.COMPARING.value,
                cause=exc,
            ) from exc

        tracker.complete_stage(
            PipelineStage.COMPARING.value,
            "Comparison finished.",
            details={"summary": report.get("summary")},
        )

        # ------------------------------------------------------------------
        # GENERATING_REPORT
        # ------------------------------------------------------------------
        tracker.set_stage(PipelineStage.GENERATING_REPORT.value, "Writing report, traceability index, and manifest.")
        notify(PipelineStage.GENERATING_REPORT)
        report_errors = cf.validate_report(report)
        if report_errors:
            raise ReportGenerationError(
                "Comparison report failed schema validation.",
                stage=PipelineStage.GENERATING_REPORT.value,
                details={"errors": report_errors[:20]},
            )
        report_path = Path(result_paths["report"])
        _atomic_write_json(report_path, report)

        traceability = _build_traceability(
            run_id,
            report,
            paper_doc,
            code_doc,
            paper_info,
            repo_info,
            result_paths,
        )
        _atomic_write_json(Path(result_paths["traceability"]), traceability)

        final_status = PipelineStage.PARTIAL.value if partial_reasons else PipelineStage.COMPLETED.value
        manifest = {
            "run_id": run_id,
            "status": final_status,
            "created_at": tracker.created_at,
            "completed_at": _now(),
            "inputs": {
                "pdf": {
                    "path": paper_info.get("pdf_path"),
                    "sha256": paper_info.get("sha256"),
                    "page_count": paper_info.get("page_count"),
                },
                "repository": {
                    "url": repo_url,
                    "resolved_url": repo_info.get("repository_url"),
                    "requested_commit": repo_info.get("requested_commit"),
                    "commit_hash": repo_info.get("commit_hash"),
                    "reused_parsed_cache": repo_info.get("reused"),
                },
            },
            "outputs": result_paths,
            "paper": _coverage_side_summary(paper_doc),
            "code": _coverage_side_summary(code_doc),
            "paper_parse": {
                "reused": paper_info.get("reused"),
                "parse_status": paper_info.get("parse_status"),
                "parsed_dir": paper_info.get("parsed_dir"),
                "docling_xml": paper_info.get("docling_xml"),
                "grobid_xml": paper_info.get("grobid_xml"),
            },
            "code_parse": {
                "reused": repo_info.get("reused"),
                "parsed_path": repo_info.get("parsed_path"),
                "intermediate_path": repo_info.get("intermediate_path"),
                "file_statistics": repo_info.get("file_statistics"),
            },
            "comparison": {
                "comparison_id": report.get("comparison_id"),
                "summary": report.get("summary"),
            },
            "warnings": warnings,
            "partial_reasons": partial_reasons,
            "error": None,
        }
        _atomic_write_json(Path(result_paths["manifest"]), manifest)

        tracker.complete_stage(
            PipelineStage.GENERATING_REPORT.value,
            "Report generated.",
            details={"report": result_paths["report"], "traceability": result_paths["traceability"]},
            partial=bool(partial_reasons),
        )
        tracker.finish(final_status, f"Pipeline finished with status {final_status}.")
        notify(PipelineStage(final_status))

        return {
            "run_id": run_id,
            "status": final_status,
            "state": final_status.lower(),
            "output_dir": str(output_root),
            "paths": result_paths,
            "summary": report.get("summary"),
            "paper": _coverage_side_summary(paper_doc),
            "code": _coverage_side_summary(code_doc),
            "warnings": warnings,
            "partial_reasons": partial_reasons,
            "error": None,
            "status_path": str(status_path),
        }

    except Exception as exc:
        error = (
            exc
            if isinstance(exc, PipelineError)
            else error_for_stage(str(exc), tracker.current_stage, exc)
        )
        if error.stage is None:
            error.stage = tracker.current_stage
        error_record = error.to_dict()
        tracker.fail(error_record)
        failure_manifest = {
            "run_id": run_id,
            "status": PipelineStage.FAILED.value,
            "created_at": tracker.created_at,
            "completed_at": _now(),
            "inputs": {
                "pdf": {
                    "path": paper_info.get("pdf_path") or str(pdf_path),
                    "sha256": paper_info.get("sha256"),
                    "page_count": paper_info.get("page_count"),
                },
                "repository": {
                    "url": repo_url,
                    "resolved_url": repo_info.get("repository_url"),
                    "requested_commit": repo_info.get("requested_commit"),
                    "commit_hash": repo_info.get("commit_hash"),
                },
            },
            "outputs": result_paths,
            "warnings": warnings,
            "partial_reasons": partial_reasons,
            "error": error_record,
        }
        try:
            _atomic_write_json(Path(result_paths["manifest"]), failure_manifest)
        except OSError:
            pass
        notify(PipelineStage.FAILED)
        return {
            "run_id": run_id,
            "status": PipelineStage.FAILED.value,
            "state": "failed",
            "output_dir": str(output_root),
            "paths": result_paths,
            "summary": None,
            "paper": _coverage_side_summary(paper_doc) if paper_doc else None,
            "code": _coverage_side_summary(code_doc) if code_doc else None,
            "warnings": warnings,
            "partial_reasons": partial_reasons,
            "error": error_record,
            "status_path": str(status_path),
        }
