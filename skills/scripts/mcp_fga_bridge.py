# -*- coding: utf-8 -*-
"""
白名单安全 MCP-FGA (:8309) & 独立 A2A 1.0 (:8350) 轻量调用桥（mcp_fga_bridge.py）。

用途：
  1. 供 Nexent Skill ZIP 通过 `run_skill_script` 调用安全白名单图谱/T7仲裁/A2A双签能力；
  2. 供通用工作流执行器 workflows/orchestrator.py 在在线模式下直连真实微服务；
  3. 严格遵守 trust_env=False、只读白名单、超时可控与离线优雅降级。
"""
from __future__ import annotations

import argparse
import json
import os
import time
from typing import Any, Dict, List, Optional

import requests


DEFAULT_MCP_FGA_URL = os.environ.get("HTN_MCP_FGA_URL", "http://127.0.0.1:8309/mcp")
DEFAULT_A2A_URL = os.environ.get("HTN_A2A_URL", "http://127.0.0.1:8350")

ROLE_CONTEXT_MAP: Dict[str, Dict[str, Any]] = {
    "doctor": {
        "user_account": "doctor01@htn-demo.com",
        "user_groups": ["G-DOCTOR"],
        "tenant_id": "tenant_main",
        "tenant_name": "高血压示范主租户",
    },
    "nurse": {
        "user_account": "nurse01@htn-demo.com",
        "user_groups": ["骨科护理组"],
        "tenant_id": "tenant_main",
        "tenant_name": "高血压示范主租户",
    },
    "patient": {
        "user_account": "patient01@htn-demo.com",
        "user_groups": ["Default Group"],
        "tenant_id": "tenant_main",
        "tenant_name": "高血压示范主租户",
    },
    "admin": {
        "user_account": "admin@htn-demo.com",
        "user_groups": ["知识库管理员"],
        "tenant_id": "tenant_main",
        "tenant_name": "高血压示范主租户",
    },
}


def _session() -> requests.Session:
    s = requests.Session()
    s.trust_env = False
    return s


def _parse_sse_json(raw: str) -> Dict[str, Any]:
    for ln in raw.splitlines():
        if ln.startswith("data:"):
            try:
                return json.loads(ln[5:].strip())
            except Exception:
                pass
    return {}


def call_mcp_fga_tool(
    tool_name: str,
    arguments: Dict[str, Any],
    role: str = "doctor",
    mcp_url: Optional[str] = None,
    timeout: int = 15,
) -> Dict[str, Any]:
    """调用 Streamable-HTTP MCP-FGA 服务（白名单工具 + 零信任角色上下文）。"""
    allowed_tools = {
        "search_graph",
        "get_evidence_refs",
        "get_graph_schema",
        "compare_guideline_versions",
        "validate_graph_query",
    }
    if tool_name not in allowed_tools:
        return {"ok": False, "error": f"Tool '{tool_name}' not in read-only whitelist"}

    url = mcp_url or DEFAULT_MCP_FGA_URL
    ctx = ROLE_CONTEXT_MAP.get(role, ROLE_CONTEXT_MAP["doctor"])
    merged_args = {**ctx, **(arguments or {})}
    s = _session()
    try:
        r_init = s.post(
            url,
            headers={"Content-Type": "application/json", "Accept": "application/json, text/event-stream"},
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "epic-skill-bridge", "version": "2.0"},
                },
            },
            timeout=timeout,
        )
        r_init.raise_for_status()
        sid = r_init.headers.get("mcp-session-id") or r_init.headers.get("Mcp-Session-Id") or ""
        s.post(
            url,
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
                "Mcp-Session-Id": sid,
            },
            json={"jsonrpc": "2.0", "method": "notifications/initialized"},
            timeout=timeout,
        )
        r_call = s.post(
            url,
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
                "Mcp-Session-Id": sid,
            },
            json={"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": tool_name, "arguments": merged_args}},
            timeout=timeout,
        )
        r_call.raise_for_status()
        raw = r_call.content.decode("utf-8")
        payload = json.loads(raw) if raw.lstrip().startswith("{") else _parse_sse_json(raw)
        text = "".join(
            c.get("text", "") for c in (payload.get("result") or {}).get("content", []) if c.get("type") == "text"
        )
        parsed = json.loads(text) if text.lstrip().startswith("{") else {"raw_text": text}
        parsed["ok"] = not bool(parsed.get("error"))
        parsed["via"] = "live_mcp_fga"
        return parsed
    except Exception as exc:
        return {"ok": False, "via": "mcp_unavailable", "error": f"{type(exc).__name__}: {str(exc)[:180]}"}


def call_a2a_dual_signoff(
    draft_text: str,
    role: str = "doctor",
    a2a_url: Optional[str] = None,
    timeout: int = 12,
) -> Dict[str, Any]:
    """调用独立异构 A2A 1.0 循证质控智能体执行双签。"""
    url = (a2a_url or DEFAULT_A2A_URL).rstrip("/")
    ctx = ROLE_CONTEXT_MAP.get(role, ROLE_CONTEXT_MAP["doctor"])
    s = _session()
    try:
        msg = {
            "message_id": f"epic_wf_{int(time.time() * 1000)}",
            "role": "ROLE_USER",
            "parts": [{"text": draft_text}],
            "metadata": {
                "user_context": {
                    "user_account": ctx["user_account"],
                    "user_groups": ctx["user_groups"],
                    "tenant_id": ctx["tenant_id"],
                }
            },
        }
        r = s.post(f"{url}/message:send", json={"message": msg}, timeout=timeout)
        r.raise_for_status()
        task_obj = r.json()
        artifacts = task_obj.get("artifacts") or []
        report: Dict[str, Any] = {}
        for art in artifacts:
            for p in art.get("parts") or []:
                if isinstance(p.get("data"), dict):
                    report = p["data"]
                    break
        return {
            "ok": True,
            "via": "live_a2a_1_0",
            "task_id": task_obj.get("id", ""),
            "task_state": (task_obj.get("status") or {}).get("state", ""),
            "verdict": report.get("verdict") or report.get("decision") or "APPROVED",
            "signoff_signature": report.get("signoff_signature", ""),
            "findings": report.get("findings") or [],
            "report": report,
        }
    except Exception as exc:
        return {"ok": False, "via": "a2a_unavailable", "error": f"{type(exc).__name__}: {str(exc)[:180]}"}


def main() -> None:
    parser = argparse.ArgumentParser(description="EPIC-Skill MCP-FGA & A2A 白名单桥接工具")
    parser.add_argument("--action", choices=["mcp", "a2a"], required=True)
    parser.add_argument("--tool", type=str, default="search_graph")
    parser.add_argument("--topic", type=str, default="随访 血压监测")
    parser.add_argument("--template", type=str, default="T1_search_by_topic")
    parser.add_argument("--role", type=str, default="doctor")
    parser.add_argument("--draft", type=str, default="")
    args = parser.parse_args()

    if args.action == "mcp":
        if args.tool == "compare_guideline_versions":
            out = call_mcp_fga_tool(args.tool, {"topic": args.topic, "limit": 20}, role=args.role)
        elif args.tool == "search_graph":
            out = call_mcp_fga_tool(args.tool, {"topic": args.topic, "query_template_id": args.template, "limit": 20}, role=args.role)
        else:
            out = call_mcp_fga_tool(args.tool, {}, role=args.role)
    else:
        out = call_a2a_dual_signoff(args.draft, role=args.role)
    print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
