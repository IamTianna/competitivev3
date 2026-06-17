from __future__ import annotations

import sys
from pathlib import Path
from threading import Thread
from typing import Any

from fastapi import BackgroundTasks, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.models.schemas import AgentArtifactResponse, FeedbackRequest, FeedbackResponse, RerunRequest, RerunResponse, RunRequest, RunStartResponse
from backend.services import artifact_loader
from backend.services.version_store import ensure_v1_snapshot, next_version_id, record_feedback
from scripts.orchestrator import rerun_pipeline, run_pipeline, start_run


app = FastAPI(title="Competitive Analysis Agent Collaboration System")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

FRONTEND_DIR = ROOT / "frontend"
if FRONTEND_DIR.exists():
    app.mount("/frontend", StaticFiles(directory=str(FRONTEND_DIR)), name="frontend")


@app.get("/", response_class=HTMLResponse)
def index() -> FileResponse:
    return FileResponse(FRONTEND_DIR / "index.html")


@app.post("/api/runs", response_model=RunStartResponse)
def create_run(request: RunRequest, background_tasks: BackgroundTasks) -> RunStartResponse:
    task = request.model_dump()
    run_id, demo_mode = start_run(task)
    background_tasks.add_task(_run_in_thread, task, run_id, demo_mode)
    return RunStartResponse(
        run_id=run_id,
        status="started",
        message="多 Agent 协作流程已启动",
        demo_mode=demo_mode,
    )


@app.get("/api/runs/{run_id}/status")
def get_status(run_id: str) -> dict[str, Any]:
    status = artifact_loader.load_status(run_id)
    if not status:
        raise HTTPException(status_code=404, detail="run_id not found")
    return status


@app.get("/api/runs/{run_id}/logs")
def get_logs(run_id: str) -> dict[str, Any]:
    return {"logs": artifact_loader.load_logs(run_id)}


@app.get("/api/runs/{run_id}/agent/{agent_id}", response_model=AgentArtifactResponse)
def get_agent(run_id: str, agent_id: str) -> AgentArtifactResponse:
    try:
        content_type, data = artifact_loader.load_agent_artifact(run_id, agent_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="artifact not found") from exc
    status = artifact_loader.load_status(run_id)
    return AgentArtifactResponse(
        run_id=run_id,
        agent_id=agent_id,
        status=status.get("agent_status", {}).get(agent_id, "waiting"),
        content_type=content_type,
        data=data,
        demo_mode=status.get("demo_mode", False),
    )


@app.get("/api/runs/{run_id}/result")
def get_result(run_id: str) -> dict[str, Any]:
    result = artifact_loader.load_result(run_id)
    if not result:
        raise HTTPException(status_code=404, detail="result not found")
    return result


@app.get("/api/runs/{run_id}/artifacts")
def get_artifacts(run_id: str) -> dict[str, Any]:
    return artifact_loader.list_artifacts(run_id)


@app.post("/api/runs/{run_id}/feedback", response_model=FeedbackResponse)
def create_feedback(run_id: str, request: FeedbackRequest) -> FeedbackResponse:
    status = artifact_loader.load_status(run_id)
    if not status:
        raise HTTPException(status_code=404, detail="run_id not found")
    payload = request.model_dump()
    if not payload.get("rerun_from"):
        payload["rerun_from"] = _default_rerun_from(payload.get("feedback_type", ""), payload.get("agent_id", ""))
    record = record_feedback(run_id, payload)
    return FeedbackResponse(
        feedback_id=record["feedback_id"],
        run_id=run_id,
        status="recorded",
        rerun_from=record["rerun_from"],
        message=f"修改意见已记录，可从{_agent_label(record['rerun_from'])}重新运行。",
    )


@app.post("/api/runs/{run_id}/rerun", response_model=RerunResponse)
def rerun_from_feedback(run_id: str, request: RerunRequest, background_tasks: BackgroundTasks) -> RerunResponse:
    status = artifact_loader.load_status(run_id)
    if not status:
        raise HTTPException(status_code=404, detail="run_id not found")
    version_id = next_version_id(run_id)
    demo_mode = bool(status.get("demo_mode", False))
    ensure_v1_snapshot(run_id, demo_mode=demo_mode)
    task = status.get("task") or {
        "industry": "AI 会议协作工具赛道",
        "target_companies": ["飞书妙记", "腾讯文档智能助手", "钉钉智能会议", "Notion AI"],
        "dimensions": ["产品定位", "核心功能", "AI能力", "价格模式", "用户反馈", "商业模式"],
        "report_usage": "产品功能规划",
        "source_scope": ["官网", "产品页", "价格页", "帮助文档", "更新日志", "媒体报道", "应用商店评论", "社交平台公开讨论"],
    }
    background_tasks.add_task(_rerun_in_thread, task, run_id, version_id, request.feedback_ids, request.rerun_from, demo_mode)
    return RerunResponse(
        run_id=run_id,
        version_id=version_id,
        status="started",
        rerun_from=request.rerun_from,
        message=f"已从{_agent_label(request.rerun_from)}启动 {version_id} 重跑。",
    )


def _run_in_thread(task: dict[str, Any], run_id: str, demo_mode: bool) -> None:
    # Keep BackgroundTasks responsive even when a real search/LLM call is slow.
    thread = Thread(target=run_pipeline, args=(task, run_id, demo_mode), daemon=True)
    thread.start()


def _rerun_in_thread(task: dict[str, Any], run_id: str, version_id: str, feedback_ids: list[str], rerun_from: str, demo_mode: bool) -> None:
    thread = Thread(target=rerun_pipeline, args=(task, run_id, version_id, feedback_ids, rerun_from, demo_mode), daemon=True)
    thread.start()


def _default_rerun_from(feedback_type: str, agent_id: str) -> str:
    if feedback_type == "修改竞品范围":
        return "planning"
    if feedback_type == "补充资料链接":
        return "collecting"
    if feedback_type == "调整分析维度":
        return "comparing"
    if feedback_type == "修改报告重点":
        return "writing"
    if feedback_type == "对某条结论提出反馈":
        return "comparing"
    if feedback_type == "要求重新运行本 Agent":
        return agent_id or "comparing"
    return "comparing"


def _agent_label(agent_id: str) -> str:
    return {
        "planning": "任务规划 Agent",
        "collecting": "信息采集 Agent",
        "structuring": "结构化处理 Agent",
        "comparing": "对比分析 Agent",
        "writing": "报告撰写 Agent",
        "quality": "质检审查 Agent",
    }.get(agent_id, agent_id)
