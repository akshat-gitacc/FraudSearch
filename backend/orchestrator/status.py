from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional


class PipelineStage(str, Enum):
    QUEUED = "QUEUED"
    PARSING = "PARSING"
    EXTRACTING = "EXTRACTING"
    NORMALIZING = "NORMALIZING"
    COMPARING = "COMPARING"
    GENERATING_REPORT = "GENERATING_REPORT"
    COMPLETED = "COMPLETED"
    PARTIAL = "PARTIAL"
    FAILED = "FAILED"


STAGE_ORDER = (
    PipelineStage.QUEUED,
    PipelineStage.PARSING,
    PipelineStage.EXTRACTING,
    PipelineStage.NORMALIZING,
    PipelineStage.COMPARING,
    PipelineStage.GENERATING_REPORT,
)
FINAL_STAGES = {PipelineStage.COMPLETED, PipelineStage.PARTIAL, PipelineStage.FAILED}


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


class PipelineStatusTracker:
    """Tracks pipeline stages and persists status.json after every change."""

    def __init__(
        self,
        status_path: Path,
        run_id: str,
        stages: Optional[List[PipelineStage]] = None,
    ) -> None:
        self.status_path = Path(status_path)
        self.run_id = run_id
        self.created_at = _now()
        self.updated_at = self.created_at
        self.current_stage = PipelineStage.QUEUED.value
        self.final_status: Optional[str] = None
        self.error: Optional[Dict[str, Any]] = None
        self.warnings: List[str] = []
        stage_list = list(stages or STAGE_ORDER)
        self.state: Dict[str, Any] = {
            "run_id": run_id,
            "state": "in_progress",
            "final_status": None,
            "current_stage": self.current_stage,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "stages": {
                stage.value: {
                    "state": "pending",
                    "started_at": None,
                    "completed_at": None,
                    "message": None,
                    "details": {},
                }
                for stage in stage_list
            },
            "history": [],
            "warnings": [],
            "error": None,
        }
        self._record(PipelineStage.QUEUED, "queued", "Pipeline run queued.")
        self.save()

    def _stage_entry(self, stage: PipelineStage) -> Dict[str, Any]:
        stages = self.state["stages"]
        if stage.value not in stages:
            stages[stage.value] = {
                "state": "pending",
                "started_at": None,
                "completed_at": None,
                "message": None,
                "details": {},
            }
        return stages[stage.value]

    def _record(
        self,
        stage: PipelineStage,
        status: str,
        message: Optional[str] = None,
        details: Optional[Dict[str, Any]] = None,
    ) -> None:
        timestamp = _now()
        self.updated_at = timestamp
        entry = self._stage_entry(stage)
        entry["state"] = status
        entry["message"] = message
        if details:
            entry["details"].update(details)
        if status == "running":
            entry["started_at"] = timestamp
        if status in {"succeeded", "failed", "partial"}:
            entry["completed_at"] = timestamp
        self.state["history"].append(
            {
                "stage": stage.value,
                "state": status,
                "timestamp": timestamp,
                "message": message,
                "details": details or {},
            }
        )
        self.state["current_stage"] = stage.value
        self.state["updated_at"] = timestamp

    def set_stage(
        self,
        stage: PipelineStage,
        message: Optional[str] = None,
        details: Optional[Dict[str, Any]] = None,
    ) -> None:
        stage = PipelineStage(stage)
        if stage in FINAL_STAGES:
            raise ValueError("Use finish() or fail() for final states.")
        self.current_stage = stage.value
        self._record(stage, "running", message or f"{stage.value} started.", details)
        self.save()

    def complete_stage(
        self,
        stage: PipelineStage,
        message: Optional[str] = None,
        details: Optional[Dict[str, Any]] = None,
        partial: bool = False,
    ) -> None:
        stage = PipelineStage(stage)
        self._record(
            stage,
            "partial" if partial else "succeeded",
            message or f"{stage.value} finished.",
            details,
        )
        self.save()

    def update_progress(self, details: Dict[str, Any]) -> None:
        if self.current_stage in self.state["stages"]:
            self.state["stages"][self.current_stage]["details"].update(details)
        self.state["updated_at"] = _now()
        self.save()

    def add_warning(self, message: str) -> None:
        if message and message not in self.warnings:
            self.warnings.append(message)
            self.state["warnings"] = list(self.warnings)
            self.state["updated_at"] = _now()
            self.save()

    def finish(self, final_status: str, message: Optional[str] = None) -> None:
        if final_status not in {PipelineStage.COMPLETED.value, PipelineStage.PARTIAL.value}:
            raise ValueError("finish() accepts COMPLETED or PARTIAL.")
        stage = PipelineStage(final_status)
        self.final_status = final_status
        self._record(stage, final_status.lower(), message or f"Pipeline {final_status.lower()}.")
        self.state["state"] = final_status.lower()
        self.state["final_status"] = final_status
        self.state["warnings"] = list(self.warnings)
        self.save()

    def fail(self, error: Dict[str, Any]) -> None:
        self.error = error
        self.final_status = PipelineStage.FAILED.value
        failed_stage = self.current_stage
        if failed_stage in self.state["stages"]:
            entry = self.state["stages"][failed_stage]
            entry["state"] = "failed"
            entry["completed_at"] = _now()
            entry["message"] = error.get("message")
        self.state["history"].append(
            {
                "stage": failed_stage,
                "state": "failed",
                "timestamp": _now(),
                "message": error.get("message"),
                "details": {"code": error.get("code")},
            }
        )
        self._record(PipelineStage.FAILED, "failed", error.get("message"))
        self.state["state"] = "failed"
        self.state["final_status"] = PipelineStage.FAILED.value
        self.state["error"] = error
        self.save()

    def snapshot(self) -> Dict[str, Any]:
        self.state["warnings"] = list(self.warnings)
        return json.loads(json.dumps(self.state))

    def save(self) -> None:
        self.state["warnings"] = list(self.warnings)
        self.state["updated_at"] = self.updated_at
        _atomic_write_json(self.status_path, self.state)
