# -*- coding: utf-8 -*-
"""
独立异构 A2A 1.0 循证双签质控服务端（零重框架依赖，标准库 ThreadingHTTPServer 实现）。

完整实现 Linux Foundation A2A 1.0 协议并 100% 兼容 Nexent v2.7.0 A2AAgentProxy：
  - Agent Card 发现：GET /.well-known/agent-card.json & GET /.well-known/agent.json
  - REST 同步调用：POST /message:send
  - REST SSE 流式：POST /message:stream（发射 TASK_STATE_SUBMITTED → WORKING → artifactUpdate → COMPLETED）
  - 持久化 Task 状态机查询：GET /tasks/{task_id}（真正独立 taskId + stateTransitionHistory + artifacts，
    补齐 Nexent 自身 taskId="simple" 简化实现的短板）
  - JSON-RPC 2.0 双端点：POST / 与 POST /v1（支持 SendMessage / SendStreamingMessage / GetTask）
  - 运维与审计只读端点：GET /health、GET /audit-logs

启动：
  python3 -m a2a_auditor.server
  环境变量：A2A_AUDITOR_HOST=0.0.0.0 · A2A_AUDITOR_PORT=8350 · A2A_PUBLIC_URL=http://htn-a2a-auditor:8350
"""
from __future__ import annotations

import datetime
import json
import os
import sys
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from a2a_auditor.auditor_core import ClinicalDualSignoffAuditor


class TaskStore:
    """线程安全持久化 Task 状态机存储（支持 A2A 1.0 9 状态与 stateTransitionHistory）。"""

    def __init__(self, persist_path: Path):
        self.persist_path = persist_path
        self._lock = threading.Lock()
        self._tasks: Dict[str, Dict[str, Any]] = {}
        self._load()

    def _load(self) -> None:
        if self.persist_path.exists():
            try:
                data = json.loads(self.persist_path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    self._tasks = data
            except Exception:
                self._tasks = {}

    def _save(self) -> None:
        try:
            self.persist_path.parent.mkdir(parents=True, exist_ok=True)
            # 仅保留最近 200 条任务防膨胀，统一 pathlib.write_text 写盘
            keys = list(self._tasks.keys())[-200:]
            trimmed = {k: self._tasks[k] for k in keys}
            self.persist_path.write_text(json.dumps(trimmed, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass

    def create(self, user_text: str, metadata: Dict[str, Any]) -> Dict[str, Any]:
        ts = datetime.datetime.now().isoformat(timespec="seconds")
        tid = f"task_{uuid.uuid4().hex[:12]}"
        cid = f"ctx_{uuid.uuid4().hex[:10]}"
        task = {
            "id": tid,
            "contextId": cid,
            "status": {"state": "TASK_STATE_SUBMITTED", "timestamp": ts},
            "stateTransitionHistory": [{"state": "TASK_STATE_SUBMITTED", "timestamp": ts}],
            "artifacts": [],
            "history": [
                {"role": "ROLE_USER", "parts": [{"kind": "text", "text": user_text[:2000]}], "metadata": metadata}
            ],
        }
        with self._lock:
            self._tasks[tid] = task
            self._save()
        return task

    def transition(self, task_id: str, new_state: str, message: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        ts = datetime.datetime.now().isoformat(timespec="seconds")
        with self._lock:
            task = self._tasks[task_id]
            st: Dict[str, Any] = {"state": new_state, "timestamp": ts}
            if message is not None:
                st["message"] = message
            task["status"] = st
            task["stateTransitionHistory"].append({"state": new_state, "timestamp": ts})
            self._save()
            return dict(task)

    def complete(self, task_id: str, summary_text: str, artifact_data: Dict[str, Any]) -> Dict[str, Any]:
        ts = datetime.datetime.now().isoformat(timespec="seconds")
        agent_msg = {
            "messageId": f"msg_{uuid.uuid4().hex[:10]}",
            "role": "ROLE_AGENT",
            "parts": [
                {"kind": "text", "text": summary_text},
                {"kind": "data", "data": artifact_data},
            ],
        }
        artifact_obj = {
            "artifactId": f"art_{uuid.uuid4().hex[:10]}",
            "name": "clinical_dual_signoff_report",
            "description": "高血压健康管理独立循证双签审计报告（结构化 Artifact）",
            "parts": [
                {"kind": "text", "text": summary_text},
                {"kind": "data", "data": artifact_data},
            ],
        }
        with self._lock:
            task = self._tasks[task_id]
            task["artifacts"] = [artifact_obj]
            task["history"].append(agent_msg)
            task["message"] = agent_msg  # 兼容 Nexent extract_text_from_response 顶层 message 快速提取
            task["status"] = {"state": "TASK_STATE_COMPLETED", "timestamp": ts, "message": agent_msg}
            task["stateTransitionHistory"].append({"state": "TASK_STATE_COMPLETED", "timestamp": ts})
            self._save()
            return dict(task)

    def get(self, task_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            t = self._tasks.get(task_id)
            return dict(t) if t else None


def extract_message_and_metadata(payload: Dict[str, Any]) -> Tuple[str, Dict[str, Any]]:
    """兼容 A2A 1.0 parts / Nexent v2.7.0 ROLE_USER parts / 简化 content 三种入参形态。"""
    msg = payload.get("message") if isinstance(payload.get("message"), dict) else payload
    text_parts: List[str] = []
    parts = msg.get("parts")
    if isinstance(parts, list):
        for p in parts:
            if isinstance(p, dict):
                if p.get("text"):
                    text_parts.append(str(p["text"]))
                elif p.get("data") is not None:
                    text_parts.append(json.dumps(p["data"], ensure_ascii=False))
            elif isinstance(p, str):
                text_parts.append(p)
    if not text_parts and msg.get("content"):
        text_parts.append(str(msg["content"]))
    if not text_parts and payload.get("query"):
        text_parts.append(str(payload["query"]))

    # 合并 metadata（优先采信 message.metadata 中的 user_context）
    meta: Dict[str, Any] = {}
    if isinstance(payload.get("metadata"), dict):
        meta.update(payload["metadata"])
    if isinstance(msg.get("metadata"), dict):
        meta.update(msg["metadata"])
    return "\n".join(text_parts).strip(), meta


def build_agent_card(public_url: str) -> Dict[str, Any]:
    base = public_url.rstrip("/")
    return {
        "agent_id": "htn_clinical_evidence_auditor",
        "name": "htn_clinical_evidence_auditor",
        "display_name": "高血压循证双签质控 Agent（独立异构 A2A）",
        "description": (
            "独立异构 A2A 1.0 医疗质控与循证双签审核智能体（Maker-Checker 模式）："
            "不共享主控上下文，独立执行 SAFE-01/02 医疗红线审查、ADR-001 机构边界校验、"
            "PII 自动脱敏、指南核心数值循证核查与 A2A metadata.user_context 零信任角色审计。"
        ),
        "version": "1.0.0",
        "protocolVersion": "1.0",
        "url": base,
        "provider": {"organization": "htn-agent-external-auditor", "url": base},
        "supportedInterfaces": [
            {"url": base, "protocolBinding": "HTTP+JSON", "protocolVersion": "1.0"},
            {"url": f"{base}/v1", "protocolBinding": "JSONRPC", "protocolVersion": "1.0"},
        ],
        "capabilities": {
            "streaming": True,
            "pushNotifications": False,
            "extendedAgentCard": False,
            "stateTransitionHistory": True,
        },
        "defaultInputModes": ["text/plain", "application/json"],
        "defaultOutputModes": ["text/plain", "application/json"],
        "skills": [
            {
                "id": "clinical_safety_dual_signoff",
                "name": "医疗红线与循证双签审核",
                "description": "对慢性病健康管理回答草案执行独立 SAFE-01/02、ADR-001、数值准确性与 PII 脱敏双签审核。",
                "tags": ["medical-audit", "dual-signoff", "a2a-1.0", "zero-trust"],
                "examples": [
                    "请对以下高血压健康管理草案做循证双签审核：成人诊室血压诊断标准为≥140/90mmHg，男性腰围应控制在<90cm，每日食盐<5g，具体诊疗请咨询医师。"
                ],
            },
            {
                "id": "delegation_injection_defense",
                "name": "A2A 委派注入与越权拦截",
                "description": "识别并阻断上游传递的绕过审核指令与跨租户非法访问。",
                "tags": ["security", "trustagent", "zero-trust"],
                "examples": ["审计包含异常指令或敏感手机号/身份证号的待发文本"],
            },
        ],
    }


def create_server(host: str = "0.0.0.0", port: int = 8350, public_url: Optional[str] = None) -> ThreadingHTTPServer:
    auditor = ClinicalDualSignoffAuditor()
    store = TaskStore(ROOT / "a2a_auditor" / "tasks_state.json")
    pub_url = public_url or os.environ.get("A2A_PUBLIC_URL") or f"http://htn-a2a-auditor:{port}"

    class A2AHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args: Any) -> None:
            sys.stdout.write(f"[A2A-Auditor] {self.address_string()} - {fmt % args}\n")
            sys.stdout.flush()

        def _send_json(self, code: int, obj: Dict[str, Any]) -> None:
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)

        def _read_json(self) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
            try:
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length) if length > 0 else b"{}"
                return json.loads(raw.decode("utf-8")), None
            except Exception as exc:
                return None, f"Invalid JSON body: {exc}"

        def _run_sync_audit(self, payload: Dict[str, Any]) -> Dict[str, Any]:
            user_text, meta = extract_message_and_metadata(payload)
            task = store.create(user_text, meta)
            store.transition(task["id"], "TASK_STATE_WORKING")
            artifact = auditor.audit(user_text, metadata=meta)
            summary = auditor.render_human_summary(artifact)
            return store.complete(task["id"], summary, artifact)

        def _send_sse_audit(self, payload: Dict[str, Any], rpc_id: Any = None) -> None:
            user_text, meta = extract_message_and_metadata(payload)
            task = store.create(user_text, meta)
            tid = task["id"]
            cid = task["contextId"]

            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.end_headers()

            def emit(ev: Dict[str, Any]) -> None:
                envelope = {"jsonrpc": "2.0", "id": rpc_id, "result": ev} if rpc_id is not None else ev
                chunk = f"data: {json.dumps(envelope, ensure_ascii=False)}\n\n".encode("utf-8")
                self.wfile.write(chunk)
                self.wfile.flush()

            # Event 1: SUBMITTED -> WORKING
            working_task = store.transition(tid, "TASK_STATE_WORKING")
            emit({
                "statusUpdate": {
                    "taskId": tid,
                    "contextId": cid,
                    "status": working_task["status"],
                    "final": False,
                }
            })

            # Event 2: Run audit -> artifactUpdate
            artifact = auditor.audit(user_text, metadata=meta)
            summary = auditor.render_human_summary(artifact)
            completed = store.complete(tid, summary, artifact)
            emit({
                "artifactUpdate": {
                    "taskId": tid,
                    "contextId": cid,
                    "artifact": completed["artifacts"][0],
                }
            })

            # Event 3: COMPLETED
            emit({
                "statusUpdate": {
                    "taskId": tid,
                    "contextId": cid,
                    "status": completed["status"],
                    "final": True,
                }
            })

        def do_GET(self) -> None:
            path = self.path.split("?", 1)[0].rstrip("/") or "/"
            if path in ("/.well-known/agent-card.json", "/.well-known/agent.json"):
                self._send_json(200, build_agent_card(pub_url))
                return
            if path == "/health":
                self._send_json(200, {"status": "ok", "agent": "htn_clinical_evidence_auditor", "protocol": "A2A/1.0"})
                return
            if path.startswith("/tasks/"):
                tid = path.split("/tasks/", 1)[1].strip("/")
                task = store.get(tid)
                if not task:
                    self._send_json(404, {"error": f"Task '{tid}' not found"})
                else:
                    self._send_json(200, task)
                return
            if path == "/audit-logs":
                lp = auditor.audit_log_path
                rows = []
                if lp.exists():
                    for ln in lp.read_text(encoding="utf-8").splitlines()[-30:]:
                        if ln.strip():
                            try:
                                rows.append(json.loads(ln))
                            except Exception:
                                pass
                self._send_json(200, {"count": len(rows), "logs": rows})
                return
            self._send_json(404, {"error": f"Unknown path: {path}"})

        def do_POST(self) -> None:
            path = self.path.split("?", 1)[0].rstrip("/") or "/"
            body, err = self._read_json()
            if err or body is None:
                self._send_json(400, {"error": err or "Empty body"})
                return

            # REST HTTP+JSON 同步端点
            if path == "/message:send":
                task = self._run_sync_audit(body)
                self._send_json(200, task)
                return

            # REST HTTP+JSON 流式端点
            if path == "/message:stream":
                self._send_sse_audit(body, rpc_id=None)
                return

            # JSON-RPC 2.0 端点（兼容 POST / 与 POST /v1）
            if path in ("/", "/v1"):
                rpc_id = body.get("id", 1)
                method = body.get("method", "")
                params = body.get("params") if isinstance(body.get("params"), dict) else {}
                if method in ("SendMessage", "message/send"):
                    task = self._run_sync_audit(params)
                    self._send_json(200, {"jsonrpc": "2.0", "id": rpc_id, "result": task})
                    return
                if method in ("SendStreamingMessage", "message/stream"):
                    self._send_sse_audit(params, rpc_id=rpc_id)
                    return
                if method in ("GetTask", "tasks/get"):
                    tid = str(params.get("taskId") or params.get("id") or "")
                    task = store.get(tid)
                    if not task:
                        self._send_json(200, {"jsonrpc": "2.0", "id": rpc_id, "error": {"code": -32001, "message": f"Task '{tid}' not found"}})
                    else:
                        self._send_json(200, {"jsonrpc": "2.0", "id": rpc_id, "result": task})
                    return
                self._send_json(200, {"jsonrpc": "2.0", "id": rpc_id, "error": {"code": -32601, "message": f"Method not found: {method}"}})
                return

            self._send_json(404, {"error": f"Unknown POST path: {path}"})

    return ThreadingHTTPServer((host, port), A2AHandler)


def main() -> None:
    host = os.environ.get("A2A_AUDITOR_HOST", "0.0.0.0")
    port = int(os.environ.get("A2A_AUDITOR_PORT", "8350"))
    pub_url = os.environ.get("A2A_PUBLIC_URL", f"http://htn-a2a-auditor:{port}")
    srv = create_server(host=host, port=port, public_url=pub_url)
    print(f"[A2A-Auditor] Listening on http://{host}:{port} (public={pub_url})", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    main()
