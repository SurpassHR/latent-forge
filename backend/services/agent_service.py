"""Global Pi Agent sessions and real workspace MCP tool dispatch."""

from __future__ import annotations

import json
import time
from typing import Any
import uuid

from ..db import get_conn, get_server_conn, serialize_agent_sessions
from . import ops_service, server_service, training_service


def list_sessions() -> list[dict[str, Any]]:
    with get_conn() as conn:
        return serialize_agent_sessions(conn)


def create_session(*, model: str = "Gemini 2.5 Pro", title: str | None = None) -> dict[str, Any]:
    now_ms = int(time.time() * 1000)
    ses_id = f"ses-{uuid.uuid4().hex[:10]}"
    msg_id = f"msg-{uuid.uuid4().hex[:10]}"
    with get_conn() as conn:
        count = conn.execute("SELECT COUNT(*) FROM agent_sessions").fetchone()[0]
        ses_title = title or f"新对话 {count + 1}"
        conn.execute(
            "INSERT INTO agent_sessions (id, title, model, updated_at) VALUES (?, ?, ?, ?)",
            (ses_id, ses_title, model, now_ms),
        )
        conn.execute(
            """
            INSERT INTO agent_messages (id, session_id, role, text, created_at)
            VALUES (?, ?, 'agent', ?, ?)
            """,
            (
                msg_id,
                ses_id,
                "已新建独立 Pi Agent 会话（后端数据库已初始化上下文）。随时输入指令或 /? 查看可用 MCP 工具。",
                now_ms,
            ),
        )
        sessions = serialize_agent_sessions(conn)
    for s in sessions:
        if s["id"] == ses_id:
            return s
    raise RuntimeError("Failed to create agent session")


def update_session(session_id: str, *, model: str | None = None, title: str | None = None) -> dict[str, Any]:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM agent_sessions WHERE id = ?", (session_id,)).fetchone()
        if not row:
            raise KeyError(f"Agent session not found: {session_id}")
        if model is not None:
            conn.execute("UPDATE agent_sessions SET model = ? WHERE id = ?", (model, session_id))
        if title is not None:
            conn.execute("UPDATE agent_sessions SET title = ? WHERE id = ?", (title, session_id))
        sessions = serialize_agent_sessions(conn)
    for s in sessions:
        if s["id"] == session_id:
            return s
    raise RuntimeError("Session missing after update")


def send_message(
    session_id: str,
    *,
    text: str,
    selected_ids: list[str] | None = None,
    active_collection_id: str | None = None,
) -> dict[str, Any]:
    goal = (text or "").strip()
    if not goal:
        raise ValueError("Message text cannot be empty")
    sel = selected_ids or []
    now_ms = int(time.time() * 1000)
    user_msg_id = f"u-{uuid.uuid4().hex[:10]}"

    with get_conn() as conn:
        ses = conn.execute("SELECT * FROM agent_sessions WHERE id = ?", (session_id,)).fetchone()
        if not ses:
            raise KeyError(f"Agent session not found: {session_id}")
        conn.execute(
            "INSERT INTO agent_messages (id, session_id, role, text, created_at) VALUES (?, ?, 'user', ?, ?)",
            (user_msg_id, session_id, goal, now_ms),
        )
        if ses["title"].startswith("新对话") or ses["title"] == "工作区助手":
            conn.execute(
                "UPDATE agent_sessions SET title = ?, updated_at = ? WHERE id = ?",
                (goal[:24], now_ms, session_id),
            )
        else:
            conn.execute(
                "UPDATE agent_sessions SET updated_at = ? WHERE id = ?",
                (now_ms, session_id),
            )

        assets = conn.execute("SELECT * FROM assets WHERE trashed = 0").fetchall()
        collections = conn.execute("SELECT * FROM collections WHERE trashed = 0").fetchall()
        jobs = conn.execute("SELECT * FROM training_jobs").fetchall()

    with get_server_conn() as sconn:
        servers = sconn.execute("SELECT * FROM servers").fetchall()

    lower = goal.lower()
    tool_calls: list[dict[str, Any]] = []
    thinking = "正在查询后端工作区数据库与节点状态…"
    reply_text = ""

    if "放大" in goal or "upscale" in lower:
        targets = sel or [
            a["id"] for a in assets if a["kind"] == "image" and not a["upscaled"]
        ][:4]
        res = ops_service.upscale_assets(targets, scale="2x", allow_local_fallback=True)
        tool_calls.append(
            {
                "id": f"tc-{uuid.uuid4().hex[:8]}",
                "tool": "ldp_upscale_batch",
                "argsSummary": json.dumps({"files": len(targets), "scale": "2x"}),
                "status": "done",
                "resultSummary": res["message"],
            }
        )
        thinking = f"已检索到 {len(targets)} 张待放大图片，调用引擎：{res['engine']}。"
        reply_text = f"已执行 `ldp_upscale_batch`：{res['message']}。"
    elif "打标" in goal or "caption" in lower:
        targets = sel or [
            a["id"] for a in assets if a["kind"] == "image" and a["caption_status"] != "done"
        ]
        res = ops_service.caption_assets(targets)
        tool_calls.append(
            {
                "id": f"tc-{uuid.uuid4().hex[:8]}",
                "tool": "ldp_caption_batch",
                "argsSummary": json.dumps({"files": len(targets)}),
                "status": "done",
                "resultSummary": res["message"],
            }
        )
        thinking = "已通过后端 CaptionClient 检查本地 VLM 打标节点并调度批量推理。"
        reply_text = f"已调用 `ldp_caption_batch`：{res['message']}。"
    elif "唤醒" in goal or "modal" in lower or "启动服务器" in goal:
        modal_srv = next((s for s in servers if s["kind"] == "modal"), None)
        if modal_srv:
            try:
                upd = server_service.toggle_power(modal_srv["id"])
                summary = f"{upd['name']} -> {upd['status']}"
            except Exception as exc:
                summary = f"操作失败：{exc}"
        else:
            summary = "未配置 Modal 服务器实例"
        tool_calls.append(
            {
                "id": f"tc-{uuid.uuid4().hex[:8]}",
                "tool": "studio_modal_control",
                "argsSummary": '{"action":"toggle_power"}',
                "status": "done",
                "resultSummary": summary,
            }
        )
        thinking = "已调用后端 server_service 切换 Modal GPU 实例状态。"
        reply_text = f"已执行 `studio_modal_control`：{summary}。"
    elif "裁切" in goal or "crop" in lower:
        uncropped = [a["title"] for a in assets if a["kind"] == "image" and not a["crop_box_json"] and not a["crop_skipped"]]
        tool_calls.append(
            {
                "id": f"tc-{uuid.uuid4().hex[:8]}",
                "tool": "ldp_crop_inspect",
                "argsSummary": json.dumps({"totalImages": len([a for a in assets if a["kind"] == "image"])}),
                "status": "done",
                "resultSummary": f"待裁切/待确认 {len(uncropped)} 张",
            }
        )
        thinking = "已扫描所有图片资产的 crop_box 与 crop_skipped 标记。"
        reply_text = f"当前共 {len(uncropped)} 张图片尚未裁切或跳过裁切。双击图片卡片进入「裁切」即可使用真实 Pillow 裁切。"
    elif "训练" in goal or "train" in lower or "队列" in goal:
        active_col = next((c for c in collections if c["id"] == active_collection_id), None) or (collections[0] if collections else None)
        if ("立即" in goal or "直接" in goal) and active_col:
            job = training_service.enqueue_job(
                dataset_id=active_col["id"],
                train_mode="auto",
                server_id=(servers[0]["id"] if servers else "srv-fizgig-local"),
                rank=16,
                epochs=20,
                low_res_test_first=True,
                sample_prompts=[],
            )
            summary = f"已入队 {job['id']} ({job['datasetName']})"
        else:
            summary = f"当前队列共 {len(jobs)} 个任务"
        tool_calls.append(
            {
                "id": f"tc-{uuid.uuid4().hex[:8]}",
                "tool": "studio_train_continue",
                "argsSummary": json.dumps({"jobs": len(jobs)}),
                "status": "done",
                "resultSummary": summary,
            }
        )
        thinking = "已查询 SQLite training_jobs 表与当前数据集配置。"
        reply_text = f"训练队列检查结果：{summary}。"
    else:
        hr_count = sum(1 for a in assets if a["upscaled"])
        cap_count = sum(1 for a in assets if a["caption_status"] == "done")
        online_srvs = sum(1 for s in servers if s["status"] == "online")
        tool_calls.append(
            {
                "id": f"tc-{uuid.uuid4().hex[:8]}",
                "tool": "ldp_dataset_status",
                "argsSummary": json.dumps({"collections": len(collections), "selected": len(sel)}),
                "status": "done",
                "resultSummary": f"assets={len(assets)}, HR={hr_count}, captioned={cap_count}, servers={online_srvs}/{len(servers)}",
            }
        )
        thinking = "已汇总真实 SQLite 资产库、集合树、服务节点与训练队列状态。"
        reply_text = (
            f"工作区实时状态（后端 SQLite）：\n"
            f"• 媒体资产：{len(assets)} 项（已放大 HR {hr_count} · 已打标 {cap_count}）\n"
            f"• 数据集集合：{len(collections)} 个\n"
            f"• 服务节点：{online_srvs}/{len(servers)} 在线\n"
            f"• 训练任务：{len(jobs)} 个"
        )

    agent_msg_id = f"a-{uuid.uuid4().hex[:10]}"
    agent_ts = int(time.time() * 1000)
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO agent_messages (id, session_id, role, text, thinking, tool_calls_json, created_at)
            VALUES (?, ?, 'agent', ?, ?, ?, ?)
            """,
            (
                agent_msg_id,
                session_id,
                reply_text,
                thinking,
                json.dumps(tool_calls, ensure_ascii=False),
                agent_ts,
            ),
        )
        conn.execute(
            "UPDATE agent_sessions SET updated_at = ? WHERE id = ?",
            (agent_ts, session_id),
        )

    return {
        "userMessage": {
            "id": user_msg_id,
            "role": "user",
            "text": goal,
            "createdAt": now_ms,
        },
        "agentMessage": {
            "id": agent_msg_id,
            "role": "agent",
            "text": reply_text,
            "thinking": thinking,
            "toolCalls": tool_calls,
            "createdAt": agent_ts,
        },
    }
