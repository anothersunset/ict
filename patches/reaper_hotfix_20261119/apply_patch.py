# -*- coding: utf-8 -*-
"""Reaper hotfix 2026-11-19 — 在容器内对两份文件做精确替换。

修复评估任务被 10 分钟僵尸看护器误杀的问题：
  Patch A: reap_stale_runs 超时 10 -> 40 分钟
  Patch B: 用例执行期间每 60 秒心跳刷新父任务行（回收器不再误判活任务）
  Patch C: 误导性错误文案改为如实描述

用法（容器内）: python apply_patch.py
每处替换要求原文恰好出现 1 次，任一失败则该文件不落盘。
"""

import io
import shutil
import sys

EDITS = {
    "/opt/backend/database/agent_evaluation_db.py": [
        # ---- Patch A: 超时阈值 10 -> 40 分钟 ----
        (
            "def reap_stale_runs(tenant_id: str, timeout_minutes: int = 10) -> int:",
            "def reap_stale_runs(tenant_id: str, timeout_minutes: int = 40) -> int:",
        ),
        # ---- Patch C: 误导性文案改为如实描述（保持原 12 空格缩进） ----
        (
            '            error_message = "Server restarted — evaluation was interrupted"\n',
            '            error_message = (\n'
            '                "Watchdog: no progress update within the stale-run window"\n'
            '                " - marked failed (a live worker may still finish and"\n'
            '                " overwrite this status)"\n'
            '            )\n',
        ),
    ],
    "/opt/backend/services/agent_evaluation_service.py": [
        # ---- Patch B-0: 引入 threading ----
        (
            "import re\nimport uuid",
            "import re\nimport threading\nimport uuid",
        ),
        # ---- Patch B-1: RUNNING 标记后启动心跳线程 ----
        (
            "    update_agent_evaluation_case_result(\n"
            "        agent_evaluation_case_id=case_id,\n"
            "        tenant_id=tenant_id,\n"
            "        status=EvalCaseStatus.RUNNING,\n"
            "        updated_by=user_id,\n"
            "    )\n",
            "    update_agent_evaluation_case_result(\n"
            "        agent_evaluation_case_id=case_id,\n"
            "        tenant_id=tenant_id,\n"
            "        status=EvalCaseStatus.RUNNING,\n"
            "        updated_by=user_id,\n"
            "    )\n"
            "\n"
            "    # [hotfix 2026-11-19] heartbeat: refresh the parent eval row while\n"
            "    # the case runs, so the stale-run watchdog cannot reap a live run.\n"
            "    _hb_stop = threading.Event()\n"
            "\n"
            "    def _hb_touch(eval_id=run[\"agent_evaluation_id\"], hb_tenant=tenant_id):\n"
            "        while not _hb_stop.wait(60.0):\n"
            "            try:\n"
            "                update_agent_evaluation_status(\n"
            "                    agent_evaluation_id=eval_id,\n"
            "                    tenant_id=hb_tenant,\n"
            "                    status=\"RUNNING\",\n"
            "                )\n"
            "            except Exception:\n"
            "                logger.debug(\n"
            "                    \"heartbeat touch failed for eval %s\", eval_id,\n"
            "                    exc_info=True,\n"
            "                )\n"
            "\n"
            "    threading.Thread(target=_hb_touch, daemon=True).start()\n",
        ),
        # ---- Patch B-2: 成功路径返回前停心跳 ----
        (
            "        predict = {\"answer\": answer_text}\n",
            "        _hb_stop.set()\n"
            "        predict = {\"answer\": answer_text}\n",
        ),
        # ---- Patch B-3: 异常路径进入 except 时停心跳 ----
        (
            "    except Exception as exc:\n"
            "        # Structured error log so we can group by tenant / run / case in\n"
            "        # log observability dashboards.  The traceback is kept via\n"
            "        # logger.exception for the stack, and the user-facing case error\n"
            "        # column stores a friendly non-stack version.\n",
            "    except Exception as exc:\n"
            "        _hb_stop.set()\n"
            "        # Structured error log so we can group by tenant / run / case in\n"
            "        # log observability dashboards.  The traceback is kept via\n"
            "        # logger.exception for the stack, and the user-facing case error\n"
            "        # column stores a friendly non-stack version.\n",
        ),
    ],
}


def apply_file(path: str, edits) -> bool:
    with io.open(path, "r", encoding="utf-8") as fh:
        src = fh.read()
    backup = path + ".bak-20261119"
    for old, new in edits:
        n = src.count(old)
        if n != 1:
            print("FAIL %s: pattern found %d times (expect 1):\n---\n%s\n---"
                  % (path, n, old[:200]))
            return False
    # 全部断言通过后再统一替换并落盘
    shutil.copy2(path, backup)
    for old, new in edits:
        src = src.replace(old, new, 1)
    from pathlib import Path
    Path(path).write_text(src, encoding="utf-8")
    print("OK   %s  (%d edits, backup -> %s)" % (path, len(edits), backup))
    return True


def main() -> int:
    ok = True
    for path, edits in EDITS.items():
        ok = apply_file(path, edits) and ok
    if not ok:
        print("NO changes were left inconsistent; failed files were not written.")
        return 1
    # 语法自检
    import py_compile
    for path in EDITS:
        try:
            py_compile.compile(path, doraise=True)
            print("COMPILE OK  %s" % path)
        except py_compile.PyCompileError as exc:
            print("COMPILE FAIL %s: %s" % (path, exc))
            ok = False
    print("DONE" if ok else "ABORTED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
