# -*- coding: utf-8 -*-
"""
core.llm_gateway — LiteLLM 风格统一模型网关 + DSPy 风格声明式 PromptSignature。

解决痛点（架构诊断 C5 & C3）：
  1. 合并散落在 extract_candidates.py / orchestrator.py / ontology_slot_gate.py 的手写 HTTP 客户端；
  2. 统一强制遵守工程红线：trust_env=False、HTTPS + 域名白名单 + allow_redirects=False、密钥仅读 env/.env；
  3. 统一内置 429/5xx 指数退避、deepseek-flash 思考 token 耗尽截断自愈、None 字段防御、健壮 JSON 抽取与成本账单；
  4. 提供 DSPy 风格 PromptSignature，将“推理契约（输入/输出字段 + 约束）”与“行业人设/Few-shot”彻底解耦。
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import urlparse

import requests

from .paths import PROJECT_ROOT, read_env_value

ALLOWED_API_HOSTS = {
    "api.deepseek.com",
    "open.bigmodel.cn",
    "dashscope.aliyuncs.com",
    "api.openai.com",
    "127.0.0.1",
    "localhost",
}


@dataclass(frozen=True)
class ProviderSpec:
    name: str
    endpoint: str
    model: str
    api_key_env: str
    timeout: int = 180
    default_max_tokens: int = 4096
    price_in_per_m_cny: float = 1.0
    price_out_per_m_cny: float = 2.0
    extra_params: Tuple[Tuple[str, Any], ...] = ()


DEFAULT_PROVIDERS: Dict[str, ProviderSpec] = {
    "deepseek": ProviderSpec(
        name="deepseek",
        endpoint="https://api.deepseek.com/v1/chat/completions",
        model="deepseek-flash",
        api_key_env="DEEPSEEK_API_KEY",
        timeout=240,
        default_max_tokens=4500,
        price_in_per_m_cny=1.0,
        price_out_per_m_cny=2.0,
    ),
    "dashscope": ProviderSpec(
        name="dashscope",
        endpoint="https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions",
        model="qwen3.8-flash",
        api_key_env="DASHSCOPE_API_KEY",
        timeout=180,
        default_max_tokens=4096,
        price_in_per_m_cny=0.15,
        price_out_per_m_cny=1.5,
        extra_params=(("enable_thinking", False),),
    ),
    "glm": ProviderSpec(
        name="glm",
        endpoint="https://open.bigmodel.cn/api/paas/v4/chat/completions",
        model="glm-4-plus",
        api_key_env="GLM_API_KEY",
        timeout=120,
        default_max_tokens=4000,
        price_in_per_m_cny=5.0,
        price_out_per_m_cny=5.0,
    ),
}


def validate_endpoint_url(url: str, allowed_hosts: Optional[set] = None) -> None:
    """安全外呼边界校验：仅允许白名单域名；非本机必须 HTTPS。"""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    allow = allowed_hosts or ALLOWED_API_HOSTS
    if host not in allow:
        raise ValueError(f"LLM endpoint host '{host}' not in ALLOWED_API_HOSTS")
    if host not in ("127.0.0.1", "localhost") and parsed.scheme != "https":
        raise ValueError(f"Non-local LLM endpoint must use HTTPS, got '{parsed.scheme}'")


def extract_json_object(raw: str) -> Optional[Dict[str, Any]]:
    """健壮 JSON 解析：剥离 Markdown 代码围栏，提取最外层对象并做 None 清洗防御。"""
    if not raw or not isinstance(raw, str):
        return None
    txt = raw.strip()
    if txt.startswith("```"):
        parts = txt.split("```")
        if len(parts) >= 2:
            txt = parts[1].strip()
            if txt.lower().startswith("json"):
                txt = txt[4:].strip()
    i, j = txt.find("{"), txt.rfind("}")
    if i >= 0 and j > i:
        try:
            obj = json.loads(txt[i : j + 1])
            if isinstance(obj, dict):
                return obj
        except Exception:
            return None
    return None


def sanitize_none_fields(obj: Any, str_fields: Optional[set] = None) -> Any:
    """防御 DeepSeek 输出 null vs GLM 输出空串的兼容性问题。"""
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if v is None and (str_fields is None or k in str_fields):
                out[k] = ""
            else:
                out[k] = sanitize_none_fields(v, str_fields)
        return out
    if isinstance(obj, list):
        return [sanitize_none_fields(x, str_fields) for x in obj]
    return obj


@dataclass
class PromptSignature:
    """
    DSPy 风格声明式推理签名：将推理步骤的“任务契约”与“行业领域知识/Few-shot”解耦。
    """
    name: str
    instructions: str
    input_fields: List[str] = field(default_factory=list)
    output_schema_hint: str = ""
    domain_persona: str = ""
    safety_rules: List[str] = field(default_factory=list)
    few_shot_examples: List[Dict[str, Any]] = field(default_factory=list)

    def render_system(self) -> str:
        parts: List[str] = []
        if self.domain_persona:
            parts.append(self.domain_persona.strip())
        parts.append(self.instructions.strip())
        if self.safety_rules:
            rules_txt = "\n".join(f"- {r}" for r in self.safety_rules)
            parts.append(f"【领域合规与安全红线】\n{rules_txt}")
        if self.few_shot_examples:
            ex_lines = []
            for idx, ex in enumerate(self.few_shot_examples[:4], 1):
                ex_in = json.dumps(ex.get("input", ""), ensure_ascii=False) if not isinstance(ex.get("input"), str) else ex.get("input")
                ex_out = json.dumps(ex.get("output", ""), ensure_ascii=False) if not isinstance(ex.get("output"), str) else ex.get("output")
                ex_lines.append(f"示例 {idx}：\n输入：{ex_in}\n输出：{ex_out}")
            parts.append("【领域示范（Few-Shot）】\n" + "\n\n".join(ex_lines))
        if self.output_schema_hint:
            parts.append(f"【输出格式契约】\n{self.output_schema_hint.strip()}")
        return "\n\n".join(p for p in parts if p)

    def render_user(self, inputs: Dict[str, Any]) -> str:
        blocks: List[str] = []
        keys = self.input_fields or list(inputs.keys())
        for k in keys:
            if k not in inputs:
                continue
            val = inputs[k]
            if isinstance(val, (dict, list)):
                val_str = json.dumps(val, ensure_ascii=False)
            else:
                val_str = "" if val is None else str(val)
            blocks.append(f"【{k}】\n{val_str}")
        return "\n\n".join(blocks)


@dataclass
class UsageLedger:
    total_calls: int = 0
    total_latency_s: float = 0.0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    estimated_cost_cny: float = 0.0
    errors: int = 0

    def summary(self) -> Dict[str, Any]:
        return {
            "total_calls": self.total_calls,
            "total_latency_s": round(self.total_latency_s, 3),
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "estimated_cost_cny": round(self.estimated_cost_cny, 5),
            "errors": self.errors,
        }


MockResponder = Callable[[str, str, str], str]


class LLMGateway:
    """
    统一多模型调用网关：
      - 支持多 Provider 配置（deepseek / glm / 自定义）；
      - 支持注入 mock_responder（零网络、确定性离线单测与跨行业烟雾测试）；
      - 内置 thinking-token 截断自愈、429 指数退避、安全域名校验与成本计量。
    """

    def __init__(
        self,
        primary_provider: str = "deepseek",
        fallback_provider: Optional[str] = None,
        providers: Optional[Dict[str, ProviderSpec]] = None,
        project_root: Path = PROJECT_ROOT,
        mock_responder: Optional[MockResponder] = None,
    ):
        self.project_root = project_root
        self.providers: Dict[str, ProviderSpec] = dict(DEFAULT_PROVIDERS)
        if providers:
            self.providers.update(providers)
        self.primary_provider = primary_provider
        self.fallback_provider = fallback_provider
        self.mock_responder = mock_responder
        self.ledger = UsageLedger()
        self.http = requests.Session()
        self.http.trust_env = False  # 境内/本机直连红线

    def _call_provider_once(
        self,
        spec: ProviderSpec,
        system: str,
        user: str,
        temperature: float,
        max_tokens: int,
    ) -> Tuple[str, str, Dict[str, Any]]:
        validate_endpoint_url(spec.endpoint)
        api_key = read_env_value(spec.api_key_env, self.project_root)
        if not api_key:
            raise RuntimeError(f"Missing API key env '{spec.api_key_env}' for provider '{spec.name}'")
        payload: Dict[str, Any] = {
            "model": spec.model,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        for ek, ev in spec.extra_params:
            payload[ek] = ev
        resp = self.http.post(
            spec.endpoint,
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json=payload,
            timeout=spec.timeout,
            allow_redirects=False,
        )
        resp.raise_for_status()
        body = resp.json()
        choice = (body.get("choices") or [{}])[0]
        msg = choice.get("message") or {}
        content = (msg.get("content") or "").strip()
        finish_reason = str(choice.get("finish_reason") or "")
        usage = body.get("usage") or {}
        return content, finish_reason, usage

    def chat(
        self,
        system: str,
        user: str,
        temperature: float = 0.05,
        max_tokens: int = 4500,
        provider: Optional[str] = None,
        tag: str = "",
    ) -> str:
        t0 = time.perf_counter()
        prov_name = provider or self.primary_provider

        # 离线/确定性测试注入钩子
        if self.mock_responder is not None:
            out = self.mock_responder(system, user, tag)
            self.ledger.total_calls += 1
            self.ledger.total_latency_s += time.perf_counter() - t0
            return out or ""

        chain = [prov_name]
        if self.fallback_provider and self.fallback_provider not in chain:
            chain.append(self.fallback_provider)

        last_err: Optional[Exception] = None
        for pname in chain:
            spec = self.providers[pname]
            mt = max(int(max_tokens), 3200 if pname == "deepseek" else int(max_tokens))
            for attempt in range(3):
                try:
                    content, finish_reason, usage = self._call_provider_once(
                        spec, system, user, temperature=temperature, max_tokens=mt
                    )
                    self.ledger.total_calls += 1
                    self.ledger.total_latency_s += time.perf_counter() - t0
                    pt = int(usage.get("prompt_tokens") or 0)
                    ct = int(usage.get("completion_tokens") or 0)
                    self.ledger.prompt_tokens += pt
                    self.ledger.completion_tokens += ct
                    self.ledger.estimated_cost_cny += (
                        pt * spec.price_in_per_m_cny + ct * spec.price_out_per_m_cny
                    ) / 1_000_000.0
                    # deepseek-flash 思考 token 耗尽截断自愈
                    if not content and finish_reason == "length" and attempt < 2:
                        mt = min(mt * 2, 8192)
                        continue
                    return content
                except requests.HTTPError as exc:
                    last_err = exc
                    self.ledger.errors += 1
                    status = exc.response.status_code if exc.response is not None else 0
                    if status in (429, 500, 502, 503, 504) and attempt < 2:
                        time.sleep(min(1.5 * (2 ** attempt), 6.0))
                        continue
                    break
                except Exception as exc:
                    last_err = exc
                    self.ledger.errors += 1
                    if attempt < 1:
                        time.sleep(1.0)
                        continue
                    break
        raise RuntimeError(f"LLMGateway all providers failed: {last_err}")

    def chat_json(
        self,
        system: str,
        user: str,
        max_tokens: int = 3500,
        provider: Optional[str] = None,
        tag: str = "",
        retries: int = 3,
    ) -> Dict[str, Any]:
        sys_p = system
        for _ in range(max(1, retries)):
            raw = self.chat(
                sys_p,
                user,
                temperature=0.0,
                max_tokens=max(max_tokens, 3500),
                provider=provider,
                tag=tag,
            )
            parsed = extract_json_object(raw)
            if parsed is not None:
                return sanitize_none_fields(parsed)
            sys_p = (
                system
                + "\n严格要求：只输出一个合法 JSON 对象，禁止 Markdown 包裹、禁止尾逗号、禁止额外解释。"
            )
        raise RuntimeError(f"LLMGateway JSON parsing failed after {retries} attempts (tag={tag})")

    def run_signature(
        self,
        sig: PromptSignature,
        inputs: Dict[str, Any],
        expect_json: bool = True,
        temperature: float = 0.05,
        max_tokens: int = 4000,
    ) -> Any:
        system = sig.render_system()
        user = sig.render_user(inputs)
        if expect_json:
            return self.chat_json(system, user, max_tokens=max_tokens, tag=sig.name)
        return self.chat(system, user, temperature=temperature, max_tokens=max_tokens, tag=sig.name)
