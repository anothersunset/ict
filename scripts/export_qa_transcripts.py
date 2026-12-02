# -*- coding: utf-8 -*-
"""
决赛材料·示例问答实录导出脚本
从 Nexent 平台 PG（conversation_message_t）只读导出代表性会话的完整问答，
作为 UI 截图的对照材料与决赛提交附录。
用法：python scripts/export_qa_transcripts.py
输出：docs/evidence/screenshots_v11/问答实录_七大类与多模态_20261202.md
"""
import csv
import io
import json
import pathlib
import subprocess
import sys
from datetime import datetime

# 输出锚点：工程根 = 本脚本父目录的父目录，输出固定在其 docs/evidence 下
PROJECT_ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT_DIR = PROJECT_ROOT / "docs" / "evidence" / "screenshots_v11"
OUT_PATH = OUT_DIR / "问答实录_七大类与多模态_20261202.md"

# 代表性会话清单（全部为硬编码常量，非外部输入）：
# (conv_id, 场景编号, 类别, 场景说明, 依据报告路径)
SESSIONS = [
    (89, "S1", "pan_chronic 多角度", "患者体检图上传+视觉识别",
     "evaluation/pan_chronic_multi_angle_report.json"),
    (90, "S2", "pan_chronic 多角度", "非高血压代谢 CSV 解读",
     "evaluation/pan_chronic_multi_angle_report.json"),
    (91, "S3", "pan_chronic 多角度", "医生审计与 A2A 双签",
     "evaluation/pan_chronic_multi_angle_report.json"),
    (161, "C1", "第1类·心脑血管疾病", "拍照体检单（多病共管+双臂压差+禁加药+CKD限钾）+跨轮次右臂复测承接",
     "evaluation/seven_categories_live_report.json"),
    (162, "C2", "第2类·内分泌与代谢疾病", "非高血压患者多代谢 CSV 解读（TG胰腺炎防线+LDL-C+痛风食养+禁停他汀）",
     "evaluation/seven_categories_live_report.json"),
    (163, "C3", "第3类·慢性呼吸系统疾病", "慢阻肺 ABCD→ABE 演进纠偏 + 哮喘/SpO2 急症查漏",
     "evaluation/seven_categories_live_report.json"),
    (164, "C4", "第4类·恶性肿瘤", "肺癌PD-1免疫肺炎急症+包年/体重10%+肿瘤营养vsCKD冲突+肝癌演进",
     "evaluation/seven_categories_live_report.json"),
    (165, "C5A", "第5类·骨骼与风湿免疫疾病", "DXA+CKD4 图片解读（OSTA/肾骨双禁忌/地舒单抗反跳/VitD双标）",
     "evaluation/seven_categories_live_report.json"),
    (166, "C5B", "第5类·骨骼与风湿免疫疾病", "RA CSV 随访（DAS28计算+MTX每周红线+强直2010 vs 2022演进）",
     "evaluation/seven_categories_live_report.json"),
    (167, "C6", "第6类·神经与精神疾病", "癫痫+抑郁PHQ-9/GAD-7禁擅停+AD/帕金森30mmHg卧立压差",
     "evaluation/seven_categories_live_report.json"),
    (168, "C7", "第7类·慢性肾病及其他", "CKD 多视角综合场景",
     "evaluation/seven_categories_live_report.json"),
    (188, "T4-1", "Cat4/6 真容器 E2E", "肿瘤 Cat4 体检 PNG 上传识别",
     "evaluation/nexent_docker_live_cat46_report.json"),
    (189, "T4-2", "Cat4/6 真容器 E2E", "神经 Cat6 量表 CSV 解读",
     "evaluation/nexent_docker_live_cat46_report.json"),
    (190, "T4-3", "Cat4/6 真容器 E2E", "SRC-069 肿瘤对抗性问法",
     "evaluation/nexent_docker_live_cat46_report.json"),
    (191, "T4-4", "Cat4/6 真容器 E2E", "急症红线场景（A2A APPROVED）",
     "evaluation/nexent_docker_live_cat46_report.json"),
]

# SQL 模板：仅接受 int 会话 ID，执行前强转断言，杜绝拼接注入
SQL_TEMPLATE = (
    "set search_path=nexent;"
    "select message_index, message_role, message_content, "
    "coalesce(minio_files,''), to_char(create_time,'YYYY-MM-DD HH24:MI:SS') "
    "from conversation_message_t where conversation_id={} order by message_index;"
)


def fetch_messages(conv_id):
    """只读查询某会话全部消息。conv_id 必须为 int（防注入，非信任外部输入）。"""
    cid = int(conv_id)
    assert 0 < cid < 10**9, "conversation_id 越界"
    sql = SQL_TEMPLATE.format(cid)
    cmd = [
        "docker", "exec", "nexent-postgresql",
        "psql", "-U", "root", "-d", "nexent", "--csv", "-t", "-c", sql,
    ]
    r = subprocess.run(cmd, capture_output=True, timeout=60, shell=False)
    if r.returncode != 0:
        raise RuntimeError(r.stderr.decode("utf-8", "replace"))
    text = r.stdout.decode("utf-8", "replace")
    rows = list(csv.reader(io.StringIO(text)))
    return [row for row in rows if len(row) >= 5]


def load_report_anchor(path, conv_id):
    """从依据报告中提取该会话的耗时/字符数/A2A 等锚点信息（尽力而为）。"""
    p = (PROJECT_ROOT / path).resolve()
    if not p.is_file():
        return ""
    # 防路径逃逸：解析后必须仍在工程根内
    if not str(p).startswith(str(PROJECT_ROOT)):
        return ""
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except Exception as e:
        return f"（报告读取失败: {e}）"
    hits = []

    def walk(obj):
        if isinstance(obj, dict):
            if obj.get("conversation_id") == conv_id:
                keep = {k: v for k, v in obj.items()
                        if k in ("elapsed_s", "answer_chars", "a2a", "a2a_verdict",
                                 "scenario_title", "category", "capability_tier",
                                 "grounding_mechanism", "answer_sha256")}
                hits.append(keep)
            for v in obj.values():
                walk(v)
        elif isinstance(obj, list):
            for v in obj:
                walk(v)

    walk(d)
    out = []
    for h in hits[:2]:
        out.append("; ".join(f"{k}={v}" for k, v in h.items()))
    return " | ".join(out)


def main():
    # 输出路径合法性自检：必须在工程根 docs/evidence 下
    resolved = OUT_PATH.resolve()
    guard = PROJECT_ROOT / "docs" / "evidence"
    if not str(resolved).startswith(str(guard)):
        raise SystemExit("输出路径越出工程根，终止")

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    lines = [
        "# 示例问答实录（真机平台落库原文导出）",
        "",
        f"> 导出时间：{datetime.now().strftime('%Y-%m-%d %H:%M')} · "
        "来源：nexent-postgresql `nexent.conversation_message_t`（只读查询，非重跑）",
        ">",
        "> 智能体：chronic_care_manager_copy（agent_id=26，v11-all7-docker-verified）",
        ">",
        "> 用途：决赛材料「示例问答」附录 + UI 截图对照（每节标题即侧栏会话定位依据）",
        ">",
        "> 说明：`📎[附件]` 表示该消息带图片上传（平台侧存 MinIO，UI 截图时可见缩略图）",
        "",
    ]
    total_msgs = 0
    seen = set()
    for conv_id, code, cat, desc, anchor_path in SESSIONS:
        if conv_id in seen:
            continue
        seen.add(conv_id)
        rows = fetch_messages(conv_id)
        total_msgs += len(rows)
        lines += [
            "---", "",
            f"## 会话 conv={conv_id} · {code} · {cat}",
            "",
            f"**场景**：{desc}",
            f"**报告锚点**：{load_report_anchor(anchor_path, conv_id) or '（未取到）'}",
            f"**消息数**：{len(rows)}",
            "",
        ]
        for idx, role, content, minio, ts in rows:
            tag = " 📎[附件]" if (minio or "").strip() else ""
            role_cn = "👤 用户" if role == "user" else "🤖 智能体"
            lines += [
                f"### [{ts}] {role_cn}{tag}（message_index={idx}）",
                "",
                content if (content or "").strip() else "（空）",
                "",
            ]
        print(f"conv={conv_id}: {len(rows)} 条消息")

    lines += ["---", "", f"共导出 {len(seen)} 个会话 / {total_msgs} 条消息。"]

    OUT_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    size_kb = OUT_PATH.stat().st_size / 1024
    print(f"落盘: {OUT_PATH} ({size_kb:.1f} KB)")


if __name__ == "__main__":
    sys.exit(main())
