# 回收器误杀修复（hotfix 2026-11-19）

## 问题背景

Nexent 平台的评估看护器 `reap_stale_runs` 以"10 分钟无进度更新"为死亡判据，但进度行只在
**用例完成时**才更新——单用例超过 10 分钟（自验证修复循环 / VLM 转写慢 / 并发抢 API）就会被
误标 FAILED，文案"Server restarted — evaluation was interrupted"具有误导性。更糟的是回收
只改数据库状态，内存 worker 未死，跑完后覆写状态造成 FAILED→RUNNING/COMPLETED 来回跳变
（半僵尸）。今天（11/19）35~41 号七次评估发射中五次死于该机制。

## 补丁内容（已应用到 nexent-runtime 与 nexent-config 两个容器）

| # | 文件 | 改动 |
|---|---|---|
| A | `database/agent_evaluation_db.py` | `reap_stale_runs` 超时默认 10 → **40 分钟** |
| B | `services/agent_evaluation_service.py` | `_execute_single_case` 内新增**心跳线程**：用例执行期间每 60 秒 `update_agent_evaluation_status(status="RUNNING")` 刷新父任务行 update_time，成功/异常两条路径返回前 `_hb_stop.set()` 停心跳 |
| C | `database/agent_evaluation_db.py` | 错误文案改为 `Watchdog: no progress update within the stale-run window - marked failed (a live worker may still finish and overwrite this status)` |

原文件备份：两容器内 `.bak-20261119` 同目录各一份。

## 如何回滚

容器内把 `.bak-20261119` 覆盖回原文件并重启对应容器即可。

## 如何重新应用（镜像重建/升级后补丁会丢）

```bash
docker exec -i nexent-runtime python3 - < apply_patch.py
docker exec -i nexent-config python3 - < apply_patch.py
docker restart nexent-runtime nexent-config
```

脚本对每处替换断言"原文恰好 1 次"，镜像升级后若原锚点变化会明确报 FAIL 而不是乱改。

## 注意

- 心跳只刷 update_time、不改其它字段；worker 真死（容器重启）时心跳随之消失，启动回收器
  仍能正确清理真僵尸（startup 路径 timeout=0 的语义保留未动）。
- 补丁只在容器文件系统层，`docker compose up --force-recreate` / 镜像升级会还原为官方代码。
