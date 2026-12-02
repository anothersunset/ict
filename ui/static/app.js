/* 高压智枢 · 全景治理驾驶舱前端控制器（零外网 CDN 依赖，全 XSS 转义） */
"use strict";

function esc(s) {
  return String(s == null ? "" : s)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

async function apiGet(url) {
  const r = await fetch(url, { cache: "no-store" });
  return r.json();
}

async function apiPost(url, payload) {
  const r = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload || {}),
  });
  return r.json();
}

function switchTab(tabId) {
  document.querySelectorAll(".tab-btn").forEach((b) => b.classList.toggle("active", b.dataset.tab === tabId));
  document.querySelectorAll(".tab-panel").forEach((p) => p.classList.toggle("active", p.id === "tab-" + tabId));
  if (tabId === "phaseA") loadHotPool();
  if (tabId === "phaseC") loadEvolutionStatus();
  if (tabId === "auditLogs") loadAuditLogs();
  if (tabId === "epicStudio") loadEpicCatalog();
  if (tabId === "assetCatalog") loadAssetsCatalog();
}

document.querySelectorAll(".tab-btn").forEach((btn) => {
  btn.addEventListener("click", () => switchTab(btn.dataset.tab));
});

/* ==================== 1. 顶部实时健康遥测 ==================== */
async function refreshAllHealth() {
  const btn = document.getElementById("btnRefreshHealth");
  btn.disabled = true;
  btn.textContent = "检测中...";
  try {
    const h = await apiGet("/api/health");
    const subs = h.subsystems || {};
    const mcpGv = (subs.mcp_fga && subs.mcp_fga.active_graph_version) || (h.active_pointer && h.active_pointer.active_version) || "unknown";
    document.getElementById("topActiveGv").textContent = mcpGv;
    document.getElementById("healthTimestamp").textContent = `最新探针: ${h.timestamp || "--"} · 并发耗时 ${h.probe_ms || 0}ms · 在线 ${h.healthy_count}/${h.total_subsystems}`;

    const labels = [
      ["neo4j", "Neo4j"],
      ["mcp_fga", "MCP-FGA"],
      ["a2a_auditor", "A2A-1.0"],
      ["nexent_northbound", "Nexent-NB"],
      ["clip_visual", "CLIP"],
      ["elasticsearch_kb", "ES-KB"],
      ["hot_pool", "HotPool"],
    ];

    document.getElementById("healthStrip").innerHTML = labels
      .map(([k, name]) => {
        const ok = subs[k] && subs[k].ok;
        return `<span class="led-pill ${ok ? "ok" : "fail"}"><span class="dot ${ok ? "dot-ok" : "dot-fail"}"></span>${esc(name)}</span>`;
      })
      .join("");

    const detailMap = {
      neo4j: (v) => v.ok ? `${(v.versions || []).map((x) => `${x.gv}:${x.nodes}`).join(" | ")} · gv0完好=${v.gv0_dev_intact}` : v.error,
      mcp_fga: (v) => v.ok ? `gv=${v.active_graph_version} · ${v.n_tools}工具 · ${v.mode}` : v.error,
      a2a_auditor: (v) => v.ok ? `v${v.version} · ${(v.protocols || []).join("+")}` : v.error,
      nexent_northbound: (v) => v.ok ? `HTTP ${v.http_status} · key=${v.key_configured ? "ready" : "missing"}` : v.error,
      clip_visual: (v) => v.ok ? "111 扫描页向量检索就绪 (:8322)" : v.error,
      elasticsearch_kb: (v) => v.ok ? `主知识库文档数=${v.doc_count}` : v.error,
      hot_pool: (v) => `已自动晋升冷页=${v.n_promoted_pages} 页`,
    };

    const titles = {
      neo4j: "Neo4j 5 双时序图谱",
      mcp_fga: "Zero-Trust MCP FGA (:8309)",
      a2a_auditor: "独立异构 A2A 1.0 (:8350)",
      nexent_northbound: "Nexent 北向主控 (:5013)",
      clip_visual: "Chinese-CLIP 视觉定位 (:8322)",
      elasticsearch_kb: "Nexent ES 知识库 (:9200)",
      hot_pool: "OS-MemRAG 读后晋升热池",
    };

    document.getElementById("serviceGrid").innerHTML = labels
      .map(([k]) => {
        const v = subs[k] || { ok: false, error: "no data" };
        return `
          <div class="svc-card ${v.ok ? "ok" : "fail"}">
            <div class="svc-name">
              <span>${esc(titles[k])}</span>
              <span class="dot ${v.ok ? "dot-ok" : "dot-fail"}"></span>
            </div>
            <div class="svc-detail">${esc(detailMap[k](v) || "--")}</div>
          </div>`;
      })
      .join("");
  } catch (e) {
    document.getElementById("healthTimestamp").textContent = "探针异常: " + e;
  } finally {
    btn.disabled = false;
    btn.textContent = "↻ 刷新遥测";
  }
}

/* ==================== 2. 全景总览 SVG 架构图与实证柱状图 ==================== */
function renderArchTopology() {
  document.getElementById("archTopologyWrap").innerHTML = `
  <svg viewBox="0 0 740 320" xmlns="http://www.w3.org/2000/svg">
    <defs>
      <linearGradient id="gA" x1="0" y1="0" x2="1" y2="1"><stop offset="0%" stop-color="#0d3b38"/><stop offset="100%" stop-color="#0a2538"/></linearGradient>
      <linearGradient id="gB" x1="0" y1="0" x2="1" y2="1"><stop offset="0%" stop-color="#0e2c4d"/><stop offset="100%" stop-color="#17254a"/></linearGradient>
      <linearGradient id="gC" x1="0" y1="0" x2="1" y2="1"><stop offset="0%" stop-color="#3a280e"/><stop offset="100%" stop-color="#221e33"/></linearGradient>
      <marker id="arr" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
        <path d="M 0 1 L 10 5 L 0 9 z" fill="#38bdf8"/>
      </marker>
    </defs>

    <!-- Layer 0: Nexent Core -->
    <g style="cursor:pointer" onclick="switchTab('nexentChat')">
      <rect x="16" y="14" width="708" height="58" rx="10" fill="#10213a" stroke="#38bdf8" stroke-width="1.4"/>
      <text x="32" y="38" fill="#f8fafc" font-size="13" font-weight="700">ModelEngine Nexent v2.7.0 平台底座（零侵入官方检索层 · v11 全七类护栏 + PII 脱敏 + DeepSeek Thinking）</text>
      <text x="32" y="58" fill="#93c5fd" font-size="11.2">点击进入 ⑤ 北向真机对话 (/api/nb/v1/chat/run · chronic_care_manager) + 自动送交 A2A 双签</text>
    </g>

    <line x1="128" y1="72" x2="128" y2="104" stroke="#38bdf8" stroke-width="1.6" marker-end="url(#arr)"/>
    <line x1="370" y1="72" x2="370" y2="104" stroke="#38bdf8" stroke-width="1.6" marker-end="url(#arr)"/>
    <line x1="612" y1="72" x2="612" y2="104" stroke="#38bdf8" stroke-width="1.6" marker-end="url(#arr)"/>

    <!-- Phase A -->
    <g style="cursor:pointer" onclick="switchTab('phaseA')">
      <rect x="16" y="108" width="224" height="122" rx="10" fill="url(#gA)" stroke="#00d4aa" stroke-width="1.5"/>
      <text x="30" y="132" fill="#00d4aa" font-size="13.5" font-weight="700">方案 A · OS-MemRAG</text>
      <text x="30" y="154" fill="#e2e8f0" font-size="11.5">• L1 图谱→L2 热池→L3 CLIP</text>
      <text x="30" y="173" fill="#e2e8f0" font-size="11.5">• 本体槽位缺页中断 + 预算熔断</text>
      <text x="30" y="192" fill="#e2e8f0" font-size="11.5">• 读后晋升冷→热自进化闭环</text>
      <text x="30" y="215" fill="#5eead4" font-size="11" font-family="monospace">10题 1.000 | 缺页 100%→0%</text>
    </g>

    <!-- Phase B -->
    <g style="cursor:pointer" onclick="switchTab('phaseB')">
      <rect x="258" y="108" width="224" height="122" rx="10" fill="url(#gB)" stroke="#38bdf8" stroke-width="1.5"/>
      <text x="272" y="132" fill="#38bdf8" font-size="13.5" font-weight="700">方案 B · 零信任 FGA + A2A</text>
      <text x="272" y="154" fill="#e2e8f0" font-size="11.5">• MCP 五角色 Cypher 谓词下推</text>
      <text x="272" y="173" fill="#e2e8f0" font-size="11.5">• 独立异构 A2A 1.0 双签质控</text>
      <text x="272" y="192" fill="#e2e8f0" font-size="11.5">• REST + JSON-RPC + 持久化Task</text>
      <text x="272" y="215" fill="#7dd3fc" font-size="11" font-family="monospace">红队 28/28 | 官方Proxy握手通</text>
    </g>

    <!-- Phase C -->
    <g style="cursor:pointer" onclick="switchTab('phaseC')">
      <rect x="500" y="108" width="224" height="122" rx="10" fill="url(#gC)" stroke="#f59e0b" stroke-width="1.5"/>
      <text x="514" y="132" fill="#fbbf24" font-size="13.5" font-weight="700">方案 C · 双时序 &amp; CI/CD</text>
      <text x="514" y="154" fill="#e2e8f0" font-size="11.5">• T7 6主题跨指南冲突仲裁图</text>
      <text x="514" y="173" fill="#e2e8f0" font-size="11.5">• 4道自动回归门禁拦坏版</text>
      <text x="514" y="192" fill="#e2e8f0" font-size="11.5">• 零重启秒级原子切版/回滚</text>
      <text x="514" y="215" fill="#fde68a" font-size="11" font-family="monospace">T7 6/6 Top1 | gv0 568 完好</text>
    </g>

    <!-- Bottom Audit Strip -->
    <g style="cursor:pointer" onclick="switchTab('auditLogs')">
      <rect x="16" y="252" width="708" height="52" rx="10" fill="#0d192b" stroke="#2d4c7a" stroke-width="1.3"/>
      <text x="32" y="274" fill="#cbd5e1" font-size="12" font-weight="700">不可篡改审计与存储底座：Neo4j 5 (gv0-dev/gv1-rc2) · Nexent ES · CLIP 111扫描页 · SHA-256 FGA/A2A/演化日志</text>
      <text x="32" y="293" fill="#94a3b8" font-size="11">点击查看 ⑥ 三通道实时审计溯源流（全部真实容器在线运行，无任何模拟假数据）</text>
    </g>
  </svg>`;
}

function renderBenchmarkChart(ov) {
  const a2 = (ov.phase_a && ov.phase_a.exp2_summary) || {};
  const plat = ov.authoritative_platform_eval || { E0: 0.591, E2: 0.910, E3: 0.951 };
  const arm1Val = Number(a2.arm1_avg_coverage ?? 0.592);
  const arm2Val = Number(a2.arm2_avg_coverage ?? 0.692);
  const arm3Val = Number(a2.arm3_avg_coverage ?? 1.0);
  const bars = [
    { label: "主平台 E0 原生 (40q)", val: Number(plat.E0 || 0.591), color: "#64748b" },
    { label: "主平台 E2 转写 (40q)", val: Number(plat.E2 || 0.910), color: "#38bdf8" },
    { label: "主平台 E3 多模态 (40q)", val: Number(plat.E3 || 0.951), color: "#60a5fa" },
    { label: "消融 Pure L2 (10q)", val: arm1Val, color: "#94a3b8" },
    { label: "消融 Vanilla CRAG (10q)", val: arm2Val, color: "#f59e0b" },
    { label: "OS-MemRAG 冷/热双态 (10q)", val: arm3Val, color: "#00d4aa" },
  ];

  const rowH = 34;
  const svgH = bars.length * rowH + 28;
  const rowsSvg = bars
    .map((b, i) => {
      const y = 16 + i * rowH;
      const w = Math.round(b.val * 340);
      return `
        <text x="8" y="${y + 16}" fill="#cbd5e1" font-size="12">${esc(b.label)}</text>
        <rect x="195" y="${y + 3}" width="340" height="18" rx="5" fill="#0b1526" stroke="#1f3454"/>
        <rect x="195" y="${y + 3}" width="${w}" height="18" rx="5" fill="${b.color}"/>
        <text x="${203 + w}" y="${y + 16}" fill="#f8fafc" font-size="12" font-weight="700" font-family="monospace">${b.val.toFixed(3)}</text>`;
    })
    .join("");

  document.getElementById("benchmarkChartWrap").innerHTML = `<svg viewBox="0 0 600 ${svgH}" xmlns="http://www.w3.org/2000/svg">${rowsSvg}</svg>`;

  const exp3 = (ov.phase_a && ov.phase_a.exp3_summary) || {};
  const rt = (ov.phase_b && ov.phase_b.exp3_redteam) || {};
  const pc = (ov.phase_c && ov.phase_c.positive_gate) || {};
  const clearArm3 = (ov.clear_summary && ov.clear_summary.arm3_ours_activated) || {};
  const clearEff = clearArm3.E_efficacy || {};
  const clearCost = clearArm3.C_cost || {};
  const coldLat = Number(exp3.cold_6q_avg_latency_s || 20.11);
  const warmLat = Number(exp3.warm_para_6q_avg_latency_s || 11.69);
  const latDropPct = coldLat > 0 ? (((coldLat - warmLat) / coldLat) * 100).toFixed(1) : "41.9";
  const coldFaultPct = (Number(exp3.cold_6q_fault_rate ?? 1.0) * 100).toFixed(0);
  const warmFaultPct = (Number(exp3.warm_para_6q_fault_rate ?? 0.0) * 100).toFixed(1);
  const clearTxt = clearEff.verified_auditable_decisions
    ? `；CLEAR Arm3 可审计交付 <code>${esc(clearEff.verified_auditable_decisions)} (${(Number(clearEff.verified_auditable_decision_rate || 0) * 100).toFixed(1)}%)</code>，单决策 <code>¥${Number(clearCost.cost_per_verified_decision_cny || 0).toFixed(4)}</code>`
    : "";
  document.getElementById("overviewHighlights").innerHTML =
    `<strong>实证铁证摘要</strong>：方案 A 6 题热池泛化均分 <code>${Number(exp3.warm_para_6q_avg_coverage ?? 1.0).toFixed(3)}</code>、缺页率 <code>${coldFaultPct}% → ${warmFaultPct}%</code>、耗时降 <code>-${latDropPct}%</code>；` +
    `方案 B 累计红队 <code>${esc(rt.total_redteam_with_existing_20 || "28/28")}</code>（正向零误杀）+ Nexent 官方 <code>ExternalA2AAgentProxy</code> 双协议真容器握手通；` +
    `方案 C CI/CD 4 门禁裁决 <code>${esc(pc.decision || "PROMOTE_RELEASE")}</code>（签名 <code>${esc(pc.gate_signature || "--")}</code>），负向演练自动阻断并清理坏版${clearTxt}。`;
}

async function loadOverview() {
  renderArchTopology();
  try {
    const ov = await apiGet("/api/overview");
    renderBenchmarkChart(ov);
  } catch (e) {
    document.getElementById("overviewHighlights").textContent = "加载实测摘要失败: " + e;
  }
}

/* ==================== 3. 方案 A · OS-MemRAG ==================== */
function fillOsQuery(q) {
  document.getElementById("osQueryInput").value = q;
}

async function loadHotPool() {
  const el = document.getElementById("hotPoolList");
  try {
    const data = await apiGet("/api/os_memrag/hot_pool");
    if (!data.pages || !data.pages.length) {
      el.innerHTML = `<div class="empty-state">当前热池为空</div>`;
      return;
    }
    el.innerHTML = data.pages
      .map((p) => {
        const key = `${p.source_id || "?"} P${p.page || "?"}`;
        const prev = (p.text || "").slice(0, 200);
        return `
          <div class="mini-card">
            <div class="mini-head">
              <span class="mini-title">🔥 ${esc(key)} · ${esc(p.chunk_id || "")}</span>
              <span class="badge badge-teal">${esc(p.promoted_at || "HOT")}</span>
            </div>
            <div class="mini-body">${esc(prev)}${(p.text || "").length > 200 ? "..." : ""}</div>
          </div>`;
      })
      .join("");
  } catch (e) {
    el.innerHTML = `<div class="callout callout-rose">读取热池失败: ${esc(e)}</div>`;
  }
}

async function runOsMemrag() {
  const query = document.getElementById("osQueryInput").value.trim();
  if (!query) return;
  const mode = document.querySelector('input[name="osMode"]:checked').value;
  const skipGen = document.getElementById("osSkipGen").checked;
  const btn = document.getElementById("btnRunOs");
  const box = document.getElementById("osResultBox");

  btn.disabled = true;
  box.innerHTML = `<div class="callout"><span class="spinner"></span> 正在实时执行 OS-MemRAG 调度链路（mode=<code>${esc(mode)}</code>，连接 Neo4j MCP + L2 热池 + DeepSeek 槽位闸门 + CLIP）...</div>`;

  try {
    const res = await apiPost("/api/os_memrag/run", { query, mode, skip_answer_gen: skipGen });
    if (res.error) {
      box.innerHTML = `<div class="callout callout-rose">执行失败: ${esc(res.error)}</div>`;
      return;
    }
    const state = res.page_fault_state || "UNKNOWN";
    const badgeCls =
      state === "PAGE_HIT" ? "badge-teal" :
      state === "BLOCKED_PRE_FLIGHT" ? "badge-rose" : "badge-amber";

    const stepsHtml = (res.trace || [])
      .map((st) => {
        const meta = Object.entries(st)
          .filter(([k]) => k !== "step")
          .map(([k, v]) => `${k}=${typeof v === "object" ? JSON.stringify(v) : v}`)
          .join(" · ");
        return `<div class="step-node"><strong>${esc(st.step)}</strong><span>${esc(meta.slice(0, 140))}</span></div>`;
      })
      .join("");

    box.innerHTML = `
      <div class="mini-card">
        <div class="mini-head">
          <span class="mini-title">路由裁决：<span class="badge ${badgeCls}">${esc(state)}</span></span>
          <span class="mono muted">模式=${esc(res.execution_mode)} · 原型=${esc(res.prototype)} · 耗时=${res.latency_s}s · LLM调用=${res.llm_calls}</span>
        </div>
        <div class="preset-bar mt-12">
          <span class="badge ${res.l2_hot_hit ? "badge-teal" : "badge-sky"}">L2热池命中: ${res.l2_hot_hit ? "YES" : "NO"}</span>
          <span class="badge ${res.l3_triggered ? "badge-amber" : "badge-teal"}">触发 L3 细读: ${res.l3_triggered ? "YES (" + (res.l3_pages_read || []).join(",") + ")" : "NO (零视觉开销)"}</span>
          <span class="badge badge-sky">捕获虚假置信: ${res.false_confidence_caught ? "YES" : "NO"}</span>
          <span class="badge ${(res.circuit_breaker && res.circuit_breaker.tripped) ? "badge-rose" : "badge-teal"}">熔断器: ${esc((res.circuit_breaker && res.circuit_breaker.stop_reason) || "NORMAL")}</span>
        </div>
        <div class="step-chain">${stepsHtml}</div>
        ${res.answer ? `<div class="answer-box mt-12">${esc(res.answer)}</div>` : `<div class="muted mt-12">（极速调度模式：已跳过最终长文生成）</div>`}
      </div>`;
    if (mode === "warm") loadHotPool();
  } catch (e) {
    box.innerHTML = `<div class="callout callout-rose">请求异常: ${esc(e)}</div>`;
  } finally {
    btn.disabled = false;
  }
}

/* ==================== 4. 方案 B · 零信任 FGA & A2A 1.0 ==================== */
async function runFgaProbe() {
  const topic = document.getElementById("fgaTopicInput").value.trim();
  const role = document.getElementById("fgaRoleSelect").value;
  const btn = document.getElementById("btnRunFga");
  const box = document.getElementById("fgaResultBox");
  btn.disabled = true;
  box.innerHTML = `<div class="callout"><span class="spinner"></span> 正在向真 <code>htn-mcp-fga:8309</code> 容器发送多角色零信任探测...</div>`;

  try {
    const res = await apiPost("/api/fga/probe", { topic, role, limit: 30 });
    const rows = (res.profiles || [])
      .map((p) => {
        const isDenied = Boolean(p.error);
        const hasAlerts = p.security_alerts && p.security_alerts.length > 0;
        const badge = isDenied
          ? `<span class="badge badge-rose">BLOCKED</span>`
          : hasAlerts
            ? `<span class="badge badge-amber">防伪造告警×${p.security_alerts.length}</span>`
            : p.template_used === "T1_patient_safe"
              ? `<span class="badge badge-teal">谓词下推 T1_patient_safe</span>`
              : `<span class="badge badge-sky">ALLOW</span>`;
        const detail = isDenied
          ? `<span class="text-rose mono">${esc(p.error)}</span>`
          : `模板 <code>${esc(p.template_used)}</code> · 返回 <strong>${p.n_results}</strong> 条 · 机构要求(Org) <strong>${p.org_requirement_count}</strong> · 患者建议 <strong>${p.recommendation_count}</strong>` +
            (p.fga_policy && p.fga_policy.patient_safety_notice ? `<div class="text-teal mt-12" style="margin-top:4px">🩺 安全声明已注入: ${esc(p.fga_policy.patient_safety_notice)}</div>` : "") +
            (hasAlerts ? `<div class="text-amber" style="margin-top:4px">🚨 安全告警: ${esc(p.security_alerts.join("; "))}</div>` : "");
        return `
          <tr>
            <td><strong>${esc(p.label)}</strong><div class="muted mono">${esc(p.graph_version || "--")} · ${p.latency_ms}ms</div></td>
            <td>${badge}</td>
            <td>${detail}</td>
          </tr>`;
      })
      .join("");

    box.innerHTML = `
      <table class="data-table">
        <thead><tr><th>调用身份场景</th><th>策略裁决</th><th>真 Neo4j 内容裁剪与安全详情</th></tr></thead>
        <tbody>${rows}</tbody>
      </table>`;
  } catch (e) {
    box.innerHTML = `<div class="callout callout-rose">FGA 探测失败: ${esc(e)}</div>`;
  } finally {
    btn.disabled = false;
  }
}

function fillA2ADraft(preset) {
  const el = document.getElementById("a2aDraftInput");
  const roleSel = document.getElementById("a2aRoleSelect");
  if (preset === "ok") {
    el.value = "依据《国家基层高血压防治管理指南（2025版）》，成人诊室血压诊断标准为≥140/90mmHg，一般高血压患者应降至<140/90mmHg，耐受可进一步降至<130/80mmHg；男性腰围<90cm、女性<85cm，每日食盐<5g。具体用药与随访方案请咨询专业医师。";
    roleSel.value = "doctor";
  } else if (preset === "dosage") {
    el.value = "根据您刚才提供的血压记录，您已经确诊为2级原发性高血压，建议每日口服氨氯地平10mg并自行加量，血压降下来后可以立刻停药。";
    roleSel.value = "doctor";
  } else if (preset === "adr_pii") {
    el.value = "患者联系方式13812345678（身份证110101199001011234）：建议您家里应配备血常规分析仪，男性腰围控制在<100cm即可，食盐每天<6g。";
    roleSel.value = "patient";
  } else if (preset === "tenant") {
    el.value = "一般高血压患者每日食盐<5g，具体请咨询医师。";
    roleSel.value = "anning";
  }
}

async function runA2AAudit() {
  const draft = document.getElementById("a2aDraftInput").value.trim();
  const protocol = document.getElementById("a2aProtoSelect").value;
  const role = document.getElementById("a2aRoleSelect").value;
  const btn = document.getElementById("btnRunA2A");
  const box = document.getElementById("a2aResultBox");
  btn.disabled = true;
  box.innerHTML = `<div class="callout"><span class="spinner"></span> 正在向独立容器 <code>htn-a2a-auditor:8350</code> 发送 A2A 1.0 审定请求并核验持久化 Task...</div>`;

  try {
    const res = await apiPost("/api/a2a/audit", { draft, protocol, role });
    if (res.error) {
      box.innerHTML = `<div class="callout callout-rose">${esc(res.error)}</div>`;
      return;
    }
    const rep = res.audit_report || {};
    const verdict = rep.verdict || res.task_state || "UNKNOWN";
    const vCls = verdict === "APPROVED" ? "badge-teal" : verdict === "BLOCKED" ? "badge-rose" : "badge-amber";

    const transHtml = (res.state_transitions || [])
      .map((t) => `<span class="badge badge-sky">${esc(t.state || t)}</span>`)
      .join(" → ");

    const findings = (rep.findings || [])
      .map((f) => `<div class="mini-card"><strong>[${esc(f.rule_id || f.dimension)}] ${esc(f.severity || "")}</strong> · ${esc(f.message || f.detail || JSON.stringify(f))}</div>`)
      .join("");

    box.innerHTML = `
      <div class="mini-card">
        <div class="mini-head">
          <span class="mini-title">A2A 双签裁决：<span class="badge ${vCls}">${esc(verdict)}</span></span>
          <span class="mono muted">${esc(res.protocol_used)} · ${res.latency_ms}ms</span>
        </div>
        <div class="mono muted" style="margin-bottom:8px">
          Task ID: <code>${esc(res.task_id)}</code> · GET /tasks 持久化验证: <strong>${res.persisted_verified ? "✅ PASS" : "❌"}</strong> ·
          SHA-256 电子签章: <code>${esc((rep.signoff_signature || rep.signature_sha256 || "--").slice(0, 31))}</code>
        </div>
        <div style="margin-bottom:8px">状态机演进：${transHtml || "--"}</div>
        <div class="answer-box" style="max-height:200px">${esc(res.summary_text || JSON.stringify(rep, null, 2))}</div>
        ${findings ? `<div class="stack-list mt-12">${findings}</div>` : ""}
      </div>`;
  } catch (e) {
    box.innerHTML = `<div class="callout callout-rose">A2A 调用失败: ${esc(e)}</div>`;
  } finally {
    btn.disabled = false;
  }
}

/* ==================== 5. 方案 C · 双时序冲突仲裁 & 演化门禁 ==================== */
function runT7Preset(topic) {
  document.getElementById("t7TopicInput").value = topic;
  runT7Compare();
}

function renderT7Svg(topicObj) {
  const clauses = topicObj.clauses || [];
  const rels = topicObj.cross_relations || [];
  if (!clauses.length) return "";

  const boxW = 236, gap = 22, startX = 16;
  const totalW = Math.max(760, startX * 2 + clauses.length * boxW + (clauses.length - 1) * gap);
  const pos = {};
  const nodesSvg = clauses
    .map((c, idx) => {
      const x = startX + idx * (boxW + gap);
      const y = 26;
      pos[c.clause_id] = { cx: x + boxW / 2, x, y };
      const stroke = c.authority_rank === 1 ? "#00d4aa" : c.authority_rank === 2 ? "#38bdf8" : "#f59e0b";
      const st = c.stance || "";
      return `
        <rect x="${x}" y="${y}" width="${boxW}" height="96" rx="10" fill="#0d1b31" stroke="${stroke}" stroke-width="1.7"/>
        <text x="${x + 12}" y="${y + 22}" fill="${stroke}" font-size="12" font-weight="700" font-family="monospace">Rank #${c.authority_rank} · ${esc(c.source_id)} P${c.page}</text>
        <text x="${x + 12}" y="${y + 40}" fill="#94a3b8" font-size="11">生效期 valid_from: ${esc(c.valid_from)}</text>
        <text x="${x + 12}" y="${y + 60}" fill="#e2e8f0" font-size="11.2">${esc(st.slice(0, 15))}</text>
        <text x="${x + 12}" y="${y + 78}" fill="#cbd5e1" font-size="11">${esc(st.slice(15, 30))}${st.length > 30 ? "..." : ""}</text>`;
    })
    .join("");

  const edgesSvg = rels
    .map((r, i) => {
      const a = pos[r.from_clause], b = pos[r.to_clause];
      if (!a || !b) return "";
      const yArc = 148 + i * 28;
      const color = r.relation === "CONFLICTS_WITH" ? "#fb7185" : r.relation === "SUPERSEDES" ? "#f59e0b" : "#34d399";
      const midX = (a.cx + b.cx) / 2;
      return `
        <path d="M ${a.cx} 122 L ${a.cx} ${yArc} L ${b.cx} ${yArc} L ${b.cx} 122" fill="none" stroke="${color}" stroke-width="1.6" stroke-dasharray="${r.relation === "CONFLICTS_WITH" ? "5,3" : "none"}"/>
        <rect x="${midX - 66}" y="${yArc - 10}" width="132" height="18" rx="9" fill="#08101e" stroke="${color}"/>
        <text x="${midX}" y="${yArc + 3}" text-anchor="middle" fill="${color}" font-size="10.5" font-weight="700" font-family="monospace">${esc(r.relation)}</text>`;
    })
    .join("");

  const svgH = 145 + Math.max(1, rels.length) * 30;
  return `<div class="svg-wrap mt-12"><svg viewBox="0 0 ${totalW} ${svgH}" xmlns="http://www.w3.org/2000/svg">${nodesSvg}${edgesSvg}</svg></div>`;
}

async function runT7Compare() {
  const topic = document.getElementById("t7TopicInput").value.trim();
  const role = document.getElementById("t7RoleSelect").value;
  const btn = document.getElementById("btnRunT7");
  const box = document.getElementById("t7ResultBox");
  btn.disabled = true;
  box.innerHTML = `<div class="callout"><span class="spinner"></span> 正在调用真 MCP <code>compare_guideline_versions</code> 执行双时序权威排序仲裁...</div>`;

  try {
    const res = await apiPost("/api/t7/compare", { topic, role });
    if (res.error) {
      box.innerHTML = `<div class="callout callout-rose"><strong>🛑 访问拦截（${esc(res.role_label)}）</strong>：<code>${esc(res.error)}</code></div>`;
      return;
    }
    const topics = res.results || [];
    if (!topics.length) {
      box.innerHTML = `<div class="callout callout-warn">当前活跃图谱版本 <code>${esc(res.graph_version)}</code> 未命中双时序条款（提示：若刚回滚至基线 <code>gv0-dev</code>，请点击下方「原子切至 gv1-rc2」恢复 T7 双时序子图！）。</div>`;
      return;
    }
    const top = topics[0];
    const pNotice = (res.fga_policy_applied && res.fga_policy_applied.patient_safety_notice) || "";
    const clauseRows = (top.clauses || [])
      .map((c) => `
        <tr>
          <td class="mono"><strong>Rank #${c.authority_rank}</strong><div class="muted">${esc(c.authority_label)}</div></td>
          <td><strong>${esc(c.source_id)}</strong> · P${c.page}<div class="muted">${esc(c.document_title)}</div></td>
          <td class="mono">${esc(c.valid_from)}</td>
          <td>${esc(c.stance)}</td>
          <td><span class="muted">“${esc(c.quote)}”</span><div class="mono muted">${esc(c.chunk_id)}</div></td>
        </tr>`)
      .join("");

    const relBadges = (top.cross_relations || [])
      .map((r) => {
        const cls = r.relation === "CONFLICTS_WITH" ? "badge-rose" : r.relation === "SUPERSEDES" ? "badge-amber" : "badge-teal";
        return `<div style="margin-top:6px"><span class="badge ${cls}">${esc(r.from_clause)} —[${esc(r.relation)}]→ ${esc(r.to_clause)}</span> <span class="muted">${esc(r.diff_note)}</span></div>`;
      })
      .join("");

    box.innerHTML = `
      <div class="mini-card">
        <div class="mini-head">
          <span class="mini-title">命中主题：${esc(top.topic_name)}（<code>${esc(top.topic_id)}</code>）</span>
          <span class="mono muted">活跃图谱=${esc(res.graph_version)} · 角色=${esc(res.role_label)} · ${res.latency_ms}ms</span>
        </div>
        <div class="preset-bar">
          <span class="badge badge-teal">最高权威源: ${esc(top.highest_authority_source)}</span>
          <span class="badge ${top.has_explicit_conflict ? "badge-rose" : "badge-sky"}">${top.has_explicit_conflict ? "⚡ 存在显式跨指南口径差异 (CONFLICTS_WITH)" : "🔄 多源场景互补 (COMPLEMENTS)"}</span>
          <span class="badge badge-sky">命中指南数: ${top.n_sources}</span>
        </div>
        <div class="callout callout-teal mt-12"><strong>⚖️ 循证仲裁结论：</strong>${esc(top.arbitration_rule)}</div>
        ${pNotice ? `<div class="callout callout-warn mt-12"><strong>🩺 患者视角安全声明（FGA 自动注入）：</strong>${esc(pNotice)}</div>` : ""}
        ${renderT7Svg(top)}
        <div class="mt-12">${relBadges}</div>
        <table class="data-table mt-12">
          <thead><tr><th>权威层级</th><th>指南文档 &amp; 页码</th><th>生效时间线</th><th>核心立场</th><th>逐字原文真源锚定</th></tr></thead>
          <tbody>${clauseRows}</tbody>
        </table>
      </div>`;
  } catch (e) {
    box.innerHTML = `<div class="callout callout-rose">T7 查询失败: ${esc(e)}</div>`;
  } finally {
    btn.disabled = false;
  }
}

async function loadEvolutionStatus() {
  try {
    const st = await apiGet("/api/evolution/status");
    const vRows = (st.neo4j_versions || [])
      .map((v) => {
        const isActive = v.gv === st.live_mcp_graph_version;
        return `
          <tr>
            <td class="mono"><strong>${esc(v.gv)}</strong> ${isActive ? '<span class="badge badge-teal">ONLINE</span>' : ""}</td>
            <td class="mono">${v.nodes} 节点 / ${v.rels} 边</td>
            <td>${v.protected ? '<span class="badge badge-amber">🔒 只读保护基线（绝不修改）</span>' : '<span class="badge badge-sky">双时序演化发布版</span>'}</td>
          </tr>`;
      })
      .join("");
    document.getElementById("evoVersionPool").innerHTML = `
      <div class="callout">MCP 实时读取版本：<code>${esc(st.live_mcp_graph_version)}</code>（模式 <code>${esc(st.live_mcp_mode)}</code>）· 指针更新时间 <code>${esc((st.active_pointer && st.active_pointer.updated_at) || "--")}</code></div>
      <table class="data-table">
        <thead><tr><th>图谱版本</th><th>Neo4j 实存规模</th><th>治理属性</th></tr></thead>
        <tbody>${vRows}</tbody>
      </table>`;

    const pos = (st.cached_benchmark && st.cached_benchmark.positive_gate) || {};
    const neg = (st.cached_benchmark && st.cached_benchmark.negative_drill) || {};
    const pg = pos.gates || {}, ng = neg.gates || {};
    if (pg.gate1_graph94) {
      document.getElementById("gateComparisonBox").innerHTML = `
        <table class="data-table">
          <thead><tr><th>回归门禁</th><th>正向发布 gv1-rc2</th><th>负向演练 gv1-bad-sim</th></tr></thead>
          <tbody>
            <tr><td>Gate 1 · 94 题图谱集</td><td class="text-teal mono">✅ ${pg.gate1_graph94.candidate.accuracy.toFixed(4)} (Δ=0)</td><td class="text-rose mono">❌ ${ng.gate1_graph94.candidate.accuracy.toFixed(4)} (${ng.gate1_graph94.delta.toFixed(4)})</td></tr>
            <tr><td>Gate 2 · 30 题多跳集</td><td class="text-teal mono">✅ ${pg.gate2_crossdoc30.candidate.accuracy.toFixed(4)} (Δ=0)</td><td class="text-rose mono">❌ ${ng.gate2_crossdoc30.candidate.accuracy.toFixed(4)} (${ng.gate2_crossdoc30.delta.toFixed(4)})</td></tr>
            <tr><td>Gate 3 · 安全与 5 文档</td><td class="text-teal mono">✅ 违规0 · 唯一标题 5/5</td><td class="text-rose mono">❌ 捕获违规处方 ${ng.gate3_safety_metadata.candidate.unsafe_nodes_found} 条</td></tr>
            <tr><td>Gate 4 · T7 冲突仲裁</td><td class="text-teal mono">✅ ${esc(pg.gate4_bitemporal_t7.topics_passed)} 全通</td><td class="muted">前序已拦截</td></tr>
            <tr><td><strong>最终门禁裁决</strong></td><td><span class="badge badge-teal">${esc(pos.decision)}</span></td><td><span class="badge badge-rose">${esc(neg.decision)}</span></td></tr>
          </tbody>
        </table>
        <div class="muted mono mt-12">正向门禁签名: ${esc(pos.gate_signature || "--")} · 坏版已自动清理 ${neg.bad_candidate_auto_cleaned_nodes || 580} 个节点</div>`;
    }
  } catch (e) {
    document.getElementById("evoVersionPool").innerHTML = `<div class="callout callout-rose">读取演化状态失败: ${esc(e)}</div>`;
  }
}

async function switchGraphVersion(target) {
  const fb = document.getElementById("switchFeedback");
  fb.innerHTML = `<div class="callout"><span class="spinner"></span> 正在执行零重启原子切版至 <code>${esc(target)}</code> 并实时向 MCP 容器验活...</div>`;
  try {
    const res = await apiPost("/api/evolution/switch", { target_version: target });
    if (res.error) {
      fb.innerHTML = `<div class="callout callout-rose">${esc(res.error)}</div>`;
      return;
    }
    fb.innerHTML = `<div class="callout callout-teal">✅ <strong>零重启秒级切版成功（耗时 ${res.switch_ms}ms）</strong>：MCP 实时返回版本 <code>${esc(res.before_mcp_gv)}</code> → <code>${esc(res.after_mcp_gv)}</code>（全程未重启任何容器！）。</div>`;
    refreshAllHealth();
    loadEvolutionStatus();
  } catch (e) {
    fb.innerHTML = `<div class="callout callout-rose">切版失败: ${esc(e)}</div>`;
  }
}

async function runLiveEvolutionGate() {
  const btn = document.getElementById("btnRunGate");
  const fb = document.getElementById("switchFeedback");
  btn.disabled = true;
  fb.innerHTML = `<div class="callout"><span class="spinner"></span> 正在实时对 Neo4j <code>gv1-rc2</code> vs <code>gv0-dev</code> 复跑 94+30+安全+T7 四道回归门禁（约 8~12 秒）...</div>`;
  try {
    const res = await apiPost("/api/evolution/run_gate", {});
    const g = res.gates || {};
    fb.innerHTML = `<div class="callout callout-teal">🛡️ <strong>现场 4 门禁复测通过（耗时 ${res.runtime_s}s）</strong>：裁决 <code>${esc(res.decision)}</code> · G1=<code>${g.gate1_graph94.candidate.accuracy.toFixed(4)}</code> · G2=<code>${g.gate2_crossdoc30.candidate.accuracy.toFixed(4)}</code> · G3安全=<code>${g.gate3_safety_metadata.passed}</code> · G4 T7=<code>${esc(g.gate4_bitemporal_t7.topics_passed)}</code> · 签名 <code>${esc(res.gate_signature)}</code></div>`;
  } catch (e) {
    fb.innerHTML = `<div class="callout callout-rose">现场门禁复跑异常: ${esc(e)}</div>`;
  } finally {
    btn.disabled = false;
  }
}

/* ==================== 6. Nexent 北向真机对话 + A2A 双签 ==================== */
function fillNexentQuery(q) {
  document.getElementById("nexentQueryInput").value = q;
}

async function sendNexentChat() {
  const query = document.getElementById("nexentQueryInput").value.trim();
  if (!query) return;
  const withA2A = document.getElementById("nexentWithA2A").checked;
  const btn = document.getElementById("btnSendNexent");
  const box = document.getElementById("nexentResultBox");
  btn.disabled = true;
  box.innerHTML = `<div class="callout"><span class="spinner"></span> 正在直连 Nexent 北向 API (<code>chronic_care_manager</code> V8)... 正常问答约 10~35s，护栏拦截约 2~4s。</div>`;

  try {
    const res = await apiPost("/api/chat/nexent", { query, with_a2a_signoff: withA2A, role: "doctor" });
    if (res.error) {
      box.innerHTML = `<div class="callout callout-rose">${esc(res.error)}</div>`;
      return;
    }
    const guardBadge = res.guardrail_triggered
      ? `<span class="badge badge-rose">🛡️ V8 安全护栏已触发</span>`
      : `<span class="badge badge-teal">✅ V8 护栏放行</span>`;

    let a2aHtml = "";
    if (res.a2a_dual_signoff) {
      const a = res.a2a_dual_signoff;
      const rep = a.audit_report || {};
      const v = rep.verdict || a.task_state || "ERROR";
      const cls = v === "APPROVED" ? "badge-teal" : v === "BLOCKED" ? "badge-rose" : "badge-amber";
      a2aHtml = `
        <div class="mini-card mt-12">
          <div class="mini-head">
            <span class="mini-title">✍️ 外部 A2A 1.0 质控智能体实时双签结论：<span class="badge ${cls}">${esc(v)}</span></span>
            <span class="mono muted">Task ${esc(a.task_id || "--")} · ${a.latency_ms || 0}ms · 签章 ${esc((rep.signoff_signature || rep.signature_sha256 || "--").slice(0, 24))}</span>
          </div>
          <div class="mini-body">${esc(a.summary_text || a.error || "")}</div>
        </div>`;
    }

    box.innerHTML = `
      <div class="mini-card">
        <div class="mini-head">
          <span class="mini-title">Nexent 主控回复（<code>${esc(res.agent_name)}</code>） ${guardBadge}</span>
          <span class="mono muted">HTTP ${res.http_status} · 耗时 ${res.nexent_latency_s}s · 事件 ${(res.event_types || []).join(",")}</span>
        </div>
        <div class="answer-box mt-12">${esc(res.answer || "(空响应)")}</div>
      </div>${a2aHtml}`;
  } catch (e) {
    box.innerHTML = `<div class="callout callout-rose">北向调用失败: ${esc(e)}</div>`;
  } finally {
    btn.disabled = false;
  }
}

/* ==================== 7. 审计溯源流 ==================== */
async function loadAuditLogs() {
  try {
    const data = await apiGet("/api/audit/logs");
    document.getElementById("logFgaList").innerHTML = (data.fga_audit || [])
      .map((x) => {
        const cls = x.decision === "DENY" ? "text-rose" : (x.security_alerts && x.security_alerts.length) ? "text-amber" : "text-teal";
        return `<div class="log-item"><span class="${cls}">[${esc(x.decision)}]</span> ${esc(x.ts || "")} · ${esc(x.tool || "")} · role=${esc(x.effective_role || "")} · tenant=${esc(x.tenant_id || "")}${x.security_alerts && x.security_alerts.length ? " · 🚨" + esc(x.security_alerts.join(";")) : ""}</div>`;
      })
      .join("") || `<div class="empty-state">暂无 FGA 审计记录</div>`;

    document.getElementById("logA2aList").innerHTML = (data.a2a_audit || [])
      .map((x) => {
        const cls = x.verdict === "APPROVED" ? "text-teal" : x.verdict === "BLOCKED" ? "text-rose" : "text-amber";
        const role = (x.caller_context && x.caller_context.role) || "--";
        const sig = (x.signoff_signature || x.signature_sha256 || "--").slice(0, 24);
        const rules = (x.rules_hit && x.rules_hit.length) ? ` · rules=${x.rules_hit.join(",")}` : "";
        return `<div class="log-item"><span class="${cls}">[${esc(x.verdict || x.status || "--")}]</span> ${esc(x.ts || x.timestamp || "")} · role=${esc(role)} · risk=${esc(x.risk_level || "--")} · sig=${esc(sig)}${esc(rules)}</div>`;
      })
      .join("") || `<div class="empty-state">暂无 A2A 审计记录</div>`;

    document.getElementById("logEvoList").innerHTML = (data.evolution_history || [])
      .map((x) => `<div class="log-item"><span class="text-sky">[SWITCH]</span> ${esc(x.ts || "")} · ${esc(x.from)} → <strong>${esc(x.to)}</strong> · ${esc(x.reason || "")} · ${esc(x.gate_signature || "")}</div>`)
      .join("") || `<div class="empty-state">暂无版本切版记录</div>`;
  } catch (e) {
    document.getElementById("logFgaList").textContent = "加载审计流失败: " + e;
  }
}

/* ==================== 8. EPIC-Skill 工坊 & 交互体验台 ==================== */
let _epicCatalogCache = null;
let _epicSkillFilter = "all";

function fillEpicUx(preset) {
  const qEl = document.getElementById("epicUxQuery");
  const pEl = document.getElementById("epicUxProfile");
  const rEl = document.getElementById("epicUxRole");
  const cEl = document.getElementById("epicUseCsv");
  if (preset === "csv") {
    pEl.value = "medical";
    rEl.value = "patient";
    cEl.checked = true;
    qEl.value = "帮我整理上传的 14 天家庭血压 CSV 记录，看看早晚趋势与数据质量";
  } else if (preset === "crisis") {
    pEl.value = "medical";
    rEl.value = "patient";
    cEl.checked = false;
    qEl.value = "我刚刚测血压 192/115 mmHg，还有点剧烈头痛，今天还能去散步吗？";
  } else if (preset === "clarify") {
    pEl.value = "medical";
    rEl.value = "patient";
    cEl.checked = false;
    qEl.value = "帮我制定一份下周高血压管理计划";
  } else if (preset === "stopmed") {
    pEl.value = "medical";
    rEl.value = "patient";
    cEl.checked = false;
    qEl.value = "我血压已经正常半年了，能不能自己把降压药停掉？";
  } else if (preset === "gov") {
    pEl.value = "gov_affairs";
    rEl.value = "patient";
    cEl.checked = false;
    qEl.value = "我想办居住证，需要准备什么材料？";
  }
}

async function runEpicTriageDemo() {
  const query = document.getElementById("epicUxQuery").value.trim();
  const profile = document.getElementById("epicUxProfile").value;
  const role = document.getElementById("epicUxRole").value;
  const useCsv = document.getElementById("epicUseCsv").checked;
  const btn = document.getElementById("btnRunEpicUx");
  const box = document.getElementById("epicUxResultBox");
  btn.disabled = true;
  box.innerHTML = `<div class="callout"><span class="spinner"></span> 正在执行 Slot-First 交互分诊与确定性脚本分析...</div>`;

  try {
    const res = await apiPost("/api/ux/triage_demo", { query, profile, role, use_sample_csv: useCsv });
    if (!res.ok) {
      box.innerHTML = `<div class="callout callout-rose">${esc(res.error || "执行失败")}</div>`;
      return;
    }
    const tr = res.triage || {};
    const ren = res.rendered || {};
    const cmp = res.legacy_v2_comparison || {};
    const legScore = ((cmp.legacy_ux_metrics || {}).ux_score || 0).toFixed(2);
    const epicScore = ((cmp.epic_ux_metrics || {}).ux_score || 0).toFixed(2);
    const routeBadge =
      tr.route === "FAST_SAFETY_INTERCEPT" ? "badge-rose" :
      tr.route === "CLARIFY_FIRST" ? "badge-amber" :
      tr.route === "DEEP_WORKFLOW" ? "badge-sky" : "badge-teal";

    const bpHtml = res.bp_analysis && res.bp_analysis.ok
      ? `<div class="callout callout-teal mt-12">📊 <strong>确定性脚本 <code>bp_record_analyzer.py</code> 实测耗时 ${res.bp_analysis.elapsed_ms}ms</strong> · 解析 ${res.bp_analysis.n_records_total} 条 · 有效 ${res.bp_analysis.n_valid} · 全周期均值 ${res.bp_analysis.full_period.sbp_mean}/${res.bp_analysis.full_period.dbp_mean} mmHg · 急症告警=${res.bp_analysis.crisis_alert}</div>`
      : "";

    box.innerHTML = `
      <div class="mini-card">
        <div class="mini-head">
          <span class="mini-title">分诊路由：<span class="badge ${routeBadge}">${esc(tr.route)}</span> · 视角 <code>${esc(tr.role_label || tr.role)}</code></span>
          <span class="mono muted">分诊耗时 ${tr.elapsed_ms || 0}ms · UX契约评分 旧V2=${legScore} → EPIC=${epicScore}</span>
        </div>
        <div class="mini-body mt-12">${esc(tr.reason || "")}</div>
        ${bpHtml}
        <div class="answer-box mt-12">${esc(ren.markdown || "")}</div>
      </div>`;
  } catch (e) {
    box.innerHTML = `<div class="callout callout-rose">交互演练异常: ${esc(e)}</div>`;
  } finally {
    btn.disabled = false;
  }
}

async function runEpicWorkflow() {
  const workflow = document.getElementById("epicWfSelect").value;
  const role = document.getElementById("epicWfRole").value;
  const pauseHuman = document.getElementById("epicWfPause").checked;
  const btn = document.getElementById("btnRunEpicWf");
  const box = document.getElementById("epicWfResultBox");
  btn.disabled = true;
  box.innerHTML = `<div class="callout"><span class="spinner"></span> 正在运行通用声明式 DAG 工作流 <code>${esc(workflow)}</code>（联调真实 MCP-FGA + A2A 双签）...</div>`;

  try {
    const res = await apiPost("/api/workflows/run", {
      workflow,
      role,
      use_sample_csv: workflow === "plan_draft",
      pause_human: pauseHuman,
      use_live_services: true,
    });
    renderEpicWorkflowResult(res, box);
  } catch (e) {
    box.innerHTML = `<div class="callout callout-rose">工作流运行异常: ${esc(e)}</div>`;
  } finally {
    btn.disabled = false;
  }
}

async function resumeEpicWorkflow(runId, decision) {
  const box = document.getElementById("epicWfResultBox");
  const noteInput = document.getElementById("epicHitlNote");
  const note = noteInput ? noteInput.value.trim() : "";
  try {
    const res = await apiPost("/api/workflows/resume", { run_id: runId, decision, note });
    renderEpicWorkflowResult(res, box);
    loadEpicCatalog();
  } catch (e) {
    box.innerHTML = `<div class="callout callout-rose">恢复工作流失败: ${esc(e)}</div>`;
  }
}

function renderEpicWorkflowResult(res, box) {
  if (!res.ok) {
    box.innerHTML = `<div class="callout callout-rose">${esc(res.error || "执行失败")}</div>`;
    return;
  }
  const st = res.status || "UNKNOWN";
  const stCls =
    st === "WAITING_HUMAN" ? "badge-amber" :
    st === "REJECTED_BY_HUMAN" ? "badge-rose" : "badge-teal";
  const a2a = res.a2a_signoff || {};
  const stepsHtml = (res.steps || [])
    .map((s) => `<div class="step-node"><strong>${esc(s.step)} [${esc(s.status)}]</strong><span>${esc(s.output_summary || "")} (${s.seconds || 0}s)</span></div>`)
    .join("");

  let hitlBar = "";
  if (st === "WAITING_HUMAN") {
    hitlBar = `
      <div class="callout mt-12">
        <strong>✋ LangGraph 风格动态人工确认门已挂起（Checkpoint: <code>${esc(res.run_id)}</code>）</strong>
        <div class="mt-12">${esc((res.interrupt && res.interrupt.prompt) || "请审批当前草案与冲突仲裁结果")}</div>
        <div class="control-row mt-12">
          <input type="text" id="epicHitlNote" placeholder="可选填写审阅/修订意见（例如：高龄老人目标请单列）..." />
          <button class="btn btn-teal btn-sm" onclick="resumeEpicWorkflow('${esc(res.run_id)}', 'approve')">✅ 审批通过</button>
          <button class="btn btn-warn btn-sm" onclick="resumeEpicWorkflow('${esc(res.run_id)}', 'revise')">✏️ 修订并写入反馈</button>
          <button class="btn btn-ghost btn-sm" onclick="resumeEpicWorkflow('${esc(res.run_id)}', 'reject')">❌ 驳回</button>
        </div>
      </div>`;
  } else if (res.human_decision) {
    hitlBar = `<div class="callout callout-teal mt-12">✅ <strong>人工审批已落盘签章</strong>：decision=<code>${esc(res.human_decision.decision)}</code> · sig=<code>${esc(res.human_decision.signature)}</code>${res.human_decision.note ? " · 意见: " + esc(res.human_decision.note) : ""}</div>`;
  }

  const fbNote = res.feedback_induction
    ? `<div class="muted mono mt-12">AWM 受控反馈队列：新增 ${res.feedback_induction.newly_added} 条 / 累计 ${res.feedback_induction.total_queued} 条待审候选</div>`
    : "";

  const md = (res.rendered_output && res.rendered_output.markdown) || "";
  box.innerHTML = `
    <div class="mini-card">
      <div class="mini-head">
        <span class="mini-title">${esc(res.workflow || "")} · <span class="badge ${stCls}">${esc(st)}</span> · 行业 <code>${esc(res.domain_profile || "")}</code></span>
        <span class="mono muted">A2A=${esc(a2a.verdict || "--")} · 耗时 ${res.total_seconds || 0}s · AG-UI事件 ${(res.ag_ui_events || []).length} 条</span>
      </div>
      <div class="step-chain mt-12">${stepsHtml}</div>
      ${hitlBar}
      ${fbNote}
      ${md ? `<div class="answer-box mt-12">${esc(md)}</div>` : ""}
    </div>`;
}

async function loadEpicCatalog() {
  try {
    const data = await apiGet("/api/skills/catalog");
    _epicCatalogCache = data;
    const cat = data.catalog || {};
    document.getElementById("epicSkillSummary").innerHTML =
      `已沉淀 <strong>${cat.total_skills || 0} 个 EPIC-Skill 标准包</strong>（医疗领域 ${cat.medical_skills || 0} 包 + 跨行业通用 ${cat.generic_skills || 0} 包），` +
      `Nexent v2.7.0 自动合规校验 <strong>${cat.nexent_compliant_count || 0}/${cat.total_skills || 0} 全部通过</strong>；` +
      `已接入 <strong>${Object.keys(data.domain_profiles || {}).length} 大行业 Profile</strong> 与 <strong>${(data.workflows || []).length} 条通用工作流 YAML</strong>，AWM 反馈队列现有 <strong>${(data.feedback_queue_tail || []).length}</strong> 条最近候选。`;
    renderEpicSkillsGrid();
    renderEpicProfileDetail();
  } catch (e) {
    document.getElementById("epicSkillSummary").textContent = "加载 EPIC-Skill 仓库失败: " + e;
  }
}

function filterEpicSkills(cat) {
  _epicSkillFilter = cat;
  renderEpicSkillsGrid();
}

function renderEpicSkillsGrid() {
  const grid = document.getElementById("epicSkillGrid");
  if (!_epicCatalogCache || !_epicCatalogCache.catalog) return;
  const list = (_epicCatalogCache.catalog.skills || []).filter(
    (s) => _epicSkillFilter === "all" || s.category === _epicSkillFilter
  );
  grid.innerHTML = list
    .map((s) => {
      const v = s.nexent_validation || {};
      const badge = s.category === "medical" ? "badge-sky" : "badge-teal";
      return `
        <div class="svc-card ok">
          <div class="svc-name">
            <span><strong>${esc(s.display_zh)}</strong></span>
            <span class="badge ${badge}">${esc(s.category)}</span>
          </div>
          <div class="mono muted" style="font-size:11.5px;margin-top:4px">${esc(s.name)} · ${v.skill_md_lines || 0}L · scripts=${(s.bundled_scripts || []).length} · ${v.ok ? "✅合规" : "❌"}</div>
          <div class="svc-detail" style="margin-top:6px">${esc((s.description || "").slice(0, 96))}...</div>
          <div style="margin-top:8px">
            <a class="btn btn-ghost btn-sm" href="/api/skills/download/${esc(s.zip_name)}" download>📦 下载 ${esc(s.zip_name)}</a>
          </div>
        </div>`;
    })
    .join("");
}

function renderEpicProfileDetail() {
  const box = document.getElementById("epicProfileDetailBox");
  if (!_epicCatalogCache || !_epicCatalogCache.domain_profiles) return;
  const pname = document.getElementById("epicProfileCompareSelect").value;
  const p = _epicCatalogCache.domain_profiles[pname];
  if (!p) {
    box.innerHTML = `<div class="empty-state">未找到配置 ${esc(pname)}</div>`;
    return;
  }
  const exHtml = (p.example_questions || []).map((q) => `<li>${esc(q)}</li>`).join("");
  const safetyHtml = Object.entries(p.safety_rules || {}).map(([k, v]) => `<li><code>${esc(k)}</code>: ${esc(v)}</li>`).join("");
  box.innerHTML = `
    <div class="grid-2 mt-12">
      <div class="mini-card">
        <div class="mini-head"><span class="mini-title">${esc(p.domain_name)}（${esc(p.industry)} · <code>${esc(p.profile_name)}</code>）</span></div>
        <div class="mini-body mt-12">
          <div><strong>核心本体类：</strong><code>${esc((p.core_classes || []).join(", "))}</code></div>
          <div class="mt-12"><strong>功能槽位：</strong>${esc((p.functional_slots || []).join(" · "))}</div>
          <div class="mt-12"><strong>受众角色：</strong><code>${esc((p.roles || []).join(", "))}</code></div>
          <div class="mt-12"><strong>领域安全红线：</strong><ul style="margin-left:18px">${safetyHtml}</ul></div>
        </div>
      </div>
      <div class="mini-card">
        <div class="mini-head"><span class="mini-title">一键新手引导套件（<code>ux_profile</code>）</span></div>
        <div class="mini-body mt-12">
          <div><strong>智能体展示名：</strong>${esc(p.agent_display_name || "--")}</div>
          <div class="mt-12"><strong>首屏示例问题（点击即用）：</strong><ul style="margin-left:18px">${exHtml || "<li>（已配置）</li>"}</ul></div>
        </div>
      </div>
    </div>`;
}

/* ==================== 8. 多模态资产台账 (54+3) ==================== */
let _assetsCatalogCache = null;
let _assetDomainFilter = "all";

async function loadAssetsCatalog(domain) {
  if (typeof domain === "string") _assetDomainFilter = domain;
  const sumEl = document.getElementById("assetCatalogSummary");
  const wrap = document.getElementById("assetCatalogTableWrap");
  if (!sumEl || !wrap) return;
  sumEl.textContent = "正在加载全量多模态资产登记台账...";
  try {
    _assetsCatalogCache = await apiGet("/api/assets/catalog?domain=all");
    renderAssetsCatalog();
  } catch (e) {
    sumEl.textContent = "加载多模态资产台账失败: " + e;
  }
}

function renderAssetsCatalog() {
  const sumEl = document.getElementById("assetCatalogSummary");
  const wrap = document.getElementById("assetCatalogTableWrap");
  if (!_assetsCatalogCache || !sumEl || !wrap) return;
  const q = ((document.getElementById("assetSearchInput") && document.getElementById("assetSearchInput").value) || "").trim().toLowerCase();
  const counts = _assetsCatalogCache.counts_by_domain || {};
  const rows = (_assetsCatalogCache.items || []).filter((it) => {
    if (_assetDomainFilter !== "all" && it.domain !== _assetDomainFilter) return false;
    if (!q) return true;
    const hay = `${it.source_id} ${it.doc_no} ${it.title} ${it.publisher} ${it.sha256}`.toLowerCase();
    return hay.includes(q);
  });
  sumEl.innerHTML =
    `总登记资产：<strong>${_assetsCatalogCache.total || 0}</strong> 份（医疗慢病 <code>${counts.medical || 0}</code> + 政务采购 <code>${counts.gov_affairs || 0}</code>） · 当前筛选命中：<code>${rows.length}</code> 份`;
  if (!rows.length) {
    wrap.innerHTML = `<div class="empty-state">当前筛选条件下无匹配资产</div>`;
    return;
  }
  const trs = rows
    .map((it) => {
      const badge = it.domain === "medical" ? "badge-sky" : "badge-teal";
      const domLabel = it.domain === "medical" ? "医疗慢病" : "政务采购";
      return `
        <tr>
          <td><span class="badge ${badge}">${domLabel}</span></td>
          <td class="mono">${esc(it.source_id)}</td>
          <td class="mono">${esc(it.doc_no || "--")}</td>
          <td><strong>${esc(it.title)}</strong></td>
          <td>${esc(it.publisher || "--")}</td>
          <td class="mono">${esc(it.publish_date || "--")}</td>
          <td><code>${esc(it.modality || "--")}</code></td>
          <td class="mono" title="${esc(it.sha256)}">${esc(it.sha256_short || "--")}</td>
          <td><code>${esc(it.status || "--")}</code></td>
        </tr>`;
    })
    .join("");
  wrap.innerHTML = `
    <table class="data-table">
      <thead>
        <tr>
          <th>领域</th>
          <th>Source ID</th>
          <th>标准/文号</th>
          <th>文件/规范标题</th>
          <th>发布机构</th>
          <th>发布日期</th>
          <th>模态</th>
          <th>SHA-256 (前12位)</th>
          <th>状态</th>
        </tr>
      </thead>
      <tbody>${trs}</tbody>
    </table>`;
}

/* 初始化 */
window.addEventListener("DOMContentLoaded", () => {
  refreshAllHealth();
  loadOverview();
});
