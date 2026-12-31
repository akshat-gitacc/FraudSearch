"""Small HTTP bridge between the FraudSearch frontend and the pipeline.

Endpoints:
    POST /api/analyze        upload one PDF and one versioned GitHub URL
    GET  /api/runs/{run_id}  poll status and fetch the report when ready
    GET  /api/health         simple liveness check

It also serves the built frontend from frontend/dist when that folder exists.
Run with:  python -m uvicorn backend.server:app --port 8000
"""
from __future__ import annotations

import json
import os
import re
import tempfile
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.parse import urlparse

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

ROOT = Path(__file__).resolve().parents[1]
FRONTEND_DIST = ROOT / "frontend" / "dist"
IS_SERVERLESS = bool(os.getenv("VERCEL"))
RUNTIME_ROOT = Path(
    os.getenv("FRAUDSEARCH_DATA_ROOT")
    or (Path(tempfile.gettempdir()) / "fraudsearch" if IS_SERVERLESS else ROOT / "backend" / "data")
)
RUNS_ROOT = RUNTIME_ROOT / "web_runs"
MAX_PDF_BYTES = 60 * 1024 * 1024
CORS_ORIGINS = ["http://127.0.0.1:5173", "http://localhost:5173"] + [
    origin.strip()
    for origin in os.getenv("FRONTEND_ORIGINS", "").split(",")
    if origin.strip()
]

app = FastAPI(title="FraudSearch API", version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_methods=["*"],
    allow_headers=["*"],
)

_runs: Dict[str, Dict[str, Any]] = {}
_lock = threading.Lock()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def validate_repo_url(url: str) -> Optional[str]:
    """Return an error message, or None when the URL is a valid versioned GitHub URL.

    Mirrors backend.ingestion.git_parser.git_loader.parse_versioned_url.
    """
    parsed = urlparse(url.strip())
    if parsed.scheme not in {"https", "http"}:
        return "Use an https:// GitHub URL."
    if parsed.netloc.lower() not in {"github.com", "www.github.com"}:
        return "Only github.com repository URLs are accepted."
    parts = parsed.path.strip("/").split("/")
    if len(parts) != 4 or parts[2] != "tree" or not all(parts):
        return "Expected https://github.com/<owner>/<repo>/tree/<commit>"
    commit = parts[3]
    if not re.fullmatch(r"[A-Za-z0-9._-]+", commit):
        return "The commit part contains characters that are not allowed."
    return None


def _read_status(output_dir: Path) -> Dict[str, Any]:
    path = output_dir / "status.json"
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _read_report(output_dir: Path) -> Optional[Dict[str, Any]]:
    path = output_dir / "report" / "comparison_report.json"
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _run_pipeline_sync(pdf_path: Path, repo_url: str, output_dir: Path, on_stage: Any = None) -> Dict[str, Any]:
    from backend.orchestrator.orchestrator import run_pipeline

    return run_pipeline(
        pdf_path=pdf_path,
        repo_url=repo_url,
        output_dir=output_dir,
        grobid_url=os.getenv("GROBID_URL", "http://localhost:8070"),
        on_stage=on_stage,
    )


def _record_result(run_id: str, result: Dict[str, Any]) -> None:
    final_state = "failed" if result.get("status") == "FAILED" else str(result.get("state") or "completed").lower()
    with _lock:
        entry = _runs.get(run_id)
        if entry is not None:
            entry["result"] = result
            entry["state"] = final_state
            entry["stage"] = (result.get("status") or "FAILED").upper()
            entry["finished_at"] = _now()


def _record_crash(run_id: str, exc: Exception) -> None:
    with _lock:
        entry = _runs.get(run_id)
        if entry is not None:
            entry["state"] = "failed"
            entry["stage"] = "FAILED"
            entry["error"] = {"message": f"Pipeline crashed: {exc}"}
            entry["finished_at"] = _now()


def _build_payload(run_id: str, snapshot: Dict[str, Any]) -> Dict[str, Any]:
    output_dir = Path(snapshot["output_dir"])
    if snapshot["state"] == "running":
        status_doc = _read_status(output_dir)
        stage = snapshot.get("stage") or status_doc.get("current_stage") or "QUEUED"
        return {
            "run_id": run_id,
            "state": "running",
            "stage": stage,
            "created_at": snapshot.get("created_at"),
            "pdf_name": snapshot.get("pdf_name"),
            "repo_url": snapshot.get("repo_url"),
        }

    result = snapshot.get("result") or {}
    report = _read_report(output_dir) if snapshot["state"] != "failed" else None
    error = snapshot.get("error") or result.get("error")
    return {
        "run_id": run_id,
        "state": snapshot["state"],
        "stage": snapshot.get("stage"),
        "created_at": snapshot.get("created_at"),
        "finished_at": snapshot.get("finished_at"),
        "pdf_name": snapshot.get("pdf_name"),
        "repo_url": snapshot.get("repo_url"),
        "report": report,
        "warnings": result.get("warnings") or [],
        "partial_reasons": result.get("partial_reasons") or [],
        "error": error,
        "paper": result.get("paper"),
        "code": result.get("code"),
    }


def _run_worker(run_id: str, pdf_path: Path, repo_url: str, output_dir: Path) -> None:
    def on_stage(stage: Any) -> None:
        name = getattr(stage, "value", None) or str(stage)
        with _lock:
            entry = _runs.get(run_id)
            if entry is not None:
                entry["stage"] = name

    try:
        result = _run_pipeline_sync(pdf_path, repo_url, output_dir, on_stage)
        _record_result(run_id, result)
    except Exception as exc:  # pragma: no cover - defensive guard
        _record_crash(run_id, exc)


@app.get("/api/health")
def health() -> Dict[str, Any]:
    return {"ok": True, "service": "fraudsearch"}


@app.post("/api/analyze")
async def analyze(
    pdf: UploadFile = File(...),
    repo_url: str = Form(...),
) -> Dict[str, Any]:
    filename = pdf.filename or "paper.pdf"
    if not filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="The paper must be a PDF file.")

    repo_url = repo_url.strip()
    url_error = validate_repo_url(repo_url)
    if url_error:
        raise HTTPException(status_code=400, detail=url_error)

    data = await pdf.read()
    if not data:
        raise HTTPException(status_code=400, detail="The PDF file is empty.")
    if len(data) > MAX_PDF_BYTES:
        raise HTTPException(status_code=400, detail="The PDF is larger than 60 MB.")
    if not data[:5].startswith(b"%PDF"):
        raise HTTPException(status_code=400, detail="This file does not look like a PDF.")

    run_id = uuid.uuid4().hex[:12]
    output_dir = RUNS_ROOT / run_id
    upload_dir = output_dir / "input"
    upload_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = upload_dir / "paper.pdf"
    pdf_path.write_bytes(data)

    with _lock:
        _runs[run_id] = {
            "run_id": run_id,
            "state": "running",
            "stage": "QUEUED",
            "created_at": _now(),
            "output_dir": str(output_dir),
            "pdf_name": filename,
            "repo_url": repo_url,
            "result": None,
            "error": None,
        }

    if IS_SERVERLESS:
        try:
            result = await run_in_threadpool(_run_pipeline_sync, pdf_path, repo_url, output_dir)
            _record_result(run_id, result)
        except Exception as exc:  # pragma: no cover - defensive guard
            _record_crash(run_id, exc)
        with _lock:
            snapshot = dict(_runs[run_id])
        return _build_payload(run_id, snapshot)

    thread = threading.Thread(
        target=_run_worker,
        args=(run_id, pdf_path, repo_url, output_dir),
        daemon=True,
        name=f"fraudsearch-{run_id}",
    )
    thread.start()

    return {"run_id": run_id, "state": "running", "stage": "QUEUED"}


@app.get("/api/runs/{run_id}")
async def run_status(run_id: str) -> Dict[str, Any]:
    with _lock:
        entry = _runs.get(run_id)
        if entry is None:
            raise HTTPException(status_code=404, detail="Run not found.")
        snapshot = dict(entry)
    return _build_payload(run_id, snapshot)


@app.get("/api/runs/{run_id}/report")
async def run_report(run_id: str) -> Dict[str, Any]:
    with _lock:
        entry = _runs.get(run_id)
        if entry is None:
            raise HTTPException(status_code=404, detail="Run not found.")
        output_dir = Path(entry["output_dir"])
    report = _read_report(output_dir)
    if report is None:
        raise HTTPException(status_code=404, detail="Report is not ready.")
    return report


if FRONTEND_DIST.is_dir():

    class _SPAStaticFiles(StaticFiles):
        async def get_response(self, path: str, scope):  # type: ignore[override]
            try:
                return await super().get_response(path, scope)
            except Exception:
                index = FRONTEND_DIST / "index.html"
                if index.is_file():
                    return FileResponse(index)
                raise

    app.mount("/", _SPAStaticFiles(directory=FRONTEND_DIST, html=True), name="frontend")
else:

    @app.get("/")
    async def root() -> Dict[str, str]:
        return {
            "service": "FraudSearch API",
            "hint": "Build the frontend (cd frontend && npm run build) to serve it here.",
            "docs": "/docs",
        }
