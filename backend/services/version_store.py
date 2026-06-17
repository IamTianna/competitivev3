from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from backend.services.run_manager import LOGS_ROOT, OUTPUT_ROOT, RunManager, safe_child, utc_now


ARTIFACT_FILES = [
    "planning_result.json",
    "collected_sources.json",
    "structured_schema_table.json",
    "comparison_analysis.json",
    "report_draft.md",
    "report_metadata.json",
    "quality_report.json",
    "competitive_report_final.md",
    "result.json",
]

LOG_FILES = ["status.json", "pipeline.json"]

AGENT_TO_FILE = {
    "planning": "planning_result.json",
    "collecting": "collected_sources.json",
    "structuring": "structured_schema_table.json",
    "comparing": "comparison_analysis.json",
    "writing": "report_draft.md",
    "quality": "quality_report.json",
}

RERUN_CHAIN = {
    "planning": ["planning", "collecting", "structuring", "comparing", "writing", "quality"],
    "collecting": ["collecting", "structuring", "comparing", "writing", "quality"],
    "structuring": ["structuring", "comparing", "writing", "quality"],
    "comparing": ["comparing", "writing", "quality"],
    "writing": ["writing", "quality"],
    "quality": ["quality"],
}


def version_state_path(run_id: str) -> Path:
    return safe_child(LOGS_ROOT, run_id, "version_state.json")


def feedback_path(run_id: str) -> Path:
    return safe_child(LOGS_ROOT, run_id, "feedback.json")


def load_version_state(run_id: str) -> dict[str, Any]:
    return RunManager.read_json(version_state_path(run_id), default={})


def save_version_state(run_id: str, state: dict[str, Any]) -> None:
    RunManager.write_json(version_state_path(run_id), state)


def current_version_id(run_id: str) -> str:
    return load_version_state(run_id).get("current_version", "V1")


def version_output_dir(run_id: str, version_id: str | None = None) -> Path:
    version = version_id or current_version_id(run_id)
    if version == "V1" and not (OUTPUT_ROOT / run_id / "versions" / "V1").exists():
        return safe_child(OUTPUT_ROOT, run_id)
    return safe_child(OUTPUT_ROOT, run_id, "versions", version)


def version_log_dir(run_id: str, version_id: str | None = None) -> Path:
    version = version_id or current_version_id(run_id)
    if version == "V1" and not (LOGS_ROOT / run_id / "versions" / "V1").exists():
        return safe_child(LOGS_ROOT, run_id)
    return safe_child(LOGS_ROOT, run_id, "versions", version)


def ensure_v1_snapshot(run_id: str, demo_mode: bool = False) -> None:
    state = load_version_state(run_id)
    if state.get("versions"):
        return
    output_root = safe_child(OUTPUT_ROOT, run_id)
    log_root = safe_child(LOGS_ROOT, run_id)
    v1_output = safe_child(OUTPUT_ROOT, run_id, "versions", "V1")
    v1_log = safe_child(LOGS_ROOT, run_id, "versions", "V1")
    v1_output.mkdir(parents=True, exist_ok=True)
    v1_log.mkdir(parents=True, exist_ok=True)
    for filename in ARTIFACT_FILES:
        _copy_if_exists(output_root / filename, v1_output / filename)
    for filename in LOG_FILES:
        _copy_if_exists(log_root / filename, v1_log / filename)
    state = {
        "run_id": run_id,
        "current_version": "V1",
        "versions": [
            {
                "version_id": "V1",
                "status": "completed",
                "rerun_from": "planning",
                "feedback_ids": [],
                "demo_mode": demo_mode,
                "created_at": utc_now(),
                "message": "初始版本，来自首次多 Agent 运行。",
            }
        ],
    }
    save_version_state(run_id, state)
    _stamp_result(v1_output / "result.json", state["versions"][0])
    _stamp_result(output_root / "result.json", state["versions"][0])


def next_version_id(run_id: str) -> str:
    versions = load_version_state(run_id).get("versions", [])
    return f"V{len(versions) + 1}"


def append_version(run_id: str, version_info: dict[str, Any]) -> None:
    state = load_version_state(run_id)
    versions = state.get("versions", [])
    versions.append(version_info)
    state["run_id"] = run_id
    state["versions"] = versions
    state["current_version"] = version_info["version_id"]
    save_version_state(run_id, state)


def load_feedback(run_id: str) -> list[dict[str, Any]]:
    return RunManager.read_json(feedback_path(run_id), default=[])


def record_feedback(run_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    feedbacks = load_feedback(run_id)
    feedback_id = f"F{len(feedbacks) + 1:03d}"
    record = {
        "feedback_id": feedback_id,
        "run_id": run_id,
        "agent_id": payload.get("agent_id", ""),
        "feedback_type": payload.get("feedback_type", ""),
        "message": payload.get("message", ""),
        "rerun_from": payload.get("rerun_from", ""),
        "status": "recorded",
        "version_id": "",
        "created_at": utc_now(),
    }
    feedbacks.append(record)
    RunManager.write_json(feedback_path(run_id), feedbacks)
    return record


def mark_feedback_applied(run_id: str, feedback_ids: list[str], version_id: str) -> list[dict[str, Any]]:
    feedbacks = load_feedback(run_id)
    selected = set(feedback_ids)
    for item in feedbacks:
        if item.get("feedback_id") in selected:
            item["status"] = "applied"
            item["version_id"] = version_id
            item["applied_at"] = utc_now()
    RunManager.write_json(feedback_path(run_id), feedbacks)
    return feedbacks


def prepare_version_dirs(run_id: str, version_id: str, rerun_from: str) -> tuple[Path, Path, list[str], list[str]]:
    source_output = version_output_dir(run_id)
    source_log = version_log_dir(run_id)
    target_output = safe_child(OUTPUT_ROOT, run_id, "versions", version_id)
    target_log = safe_child(LOGS_ROOT, run_id, "versions", version_id)
    target_output.mkdir(parents=True, exist_ok=True)
    target_log.mkdir(parents=True, exist_ok=True)
    rerun_agents = RERUN_CHAIN.get(rerun_from, RERUN_CHAIN["comparing"])
    rerun_files = {AGENT_TO_FILE[agent] for agent in rerun_agents if agent in AGENT_TO_FILE}
    if "writing" in rerun_agents:
        rerun_files.add("report_metadata.json")
    rerun_files.update({"competitive_report_final.md", "result.json"})
    reused = []
    rerun = []
    for filename in ARTIFACT_FILES:
        if filename in rerun_files:
            rerun.append(filename)
            continue
        if _copy_if_exists(source_output / filename, target_output / filename):
            reused.append(filename)
    _copy_if_exists(source_log / "pipeline.json", target_log / "pipeline.reused.json")
    return target_output, target_log, reused, rerun


def _copy_if_exists(source: Path, target: Path) -> bool:
    if not source.exists() or source.resolve() == target.resolve():
        return False
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, target)
    return True


def _stamp_result(result_path: Path, version_info: dict[str, Any]) -> None:
    result = RunManager.read_json(result_path, default={})
    if not result:
        return
    result.update(
        {
            "version_id": version_info.get("version_id", "V1"),
            "parent_run_id": version_info.get("parent_run_id", ""),
            "feedback_ids": version_info.get("feedback_ids", []),
            "rerun_from": version_info.get("rerun_from", ""),
            "version_message": version_info.get("message", ""),
        }
    )
    RunManager.write_json(result_path, result)
