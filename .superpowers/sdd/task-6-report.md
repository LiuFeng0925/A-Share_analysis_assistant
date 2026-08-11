# 任务 6 实施报告：统一行情与指标后台刷新调度

## 交付结果

- `create_app` 现在只装配一个 `RefreshCoordinator` 和一个 `ActiveSeriesRegistry`，`BarService`、`IndicatorService`、`DetailService` 共用同一组对象，并全部写入 `app.state`。
- `SnapshotCollector` 在行情快照成功落库后，只驱动五分钟内活跃的 `1m/5m/15m/30m/60m/1d` 序列；过期、预热、周 K 和月 K 均不会被快照伪造。
- 动态柱按股票分组，上一版读取和纯计算在仓储锁外完成；`commit_bars` 只有产生更高 `bar_version` 时才提交同版本的六指标 bundle。
- scheduler 的行情、归档、维护和历史回补作业现在只向 coordinator 提交；优先级为 `ACTIVE_DETAIL > MARKET_SNAPSHOT > MARKET_INDICATOR > HISTORY_BACKFILL`。
- 全市场日 K 指标按可配批量和游标续跑，已与当前 `bar_version` 一致的股票不再提交；失败或仍陈旧的同版本可在下一轮重试。
- `HistoryBootstrapper.run_batch` 支持批量、游标、开市前拒绝新批次，以及运行中市场重新开放时在股票边界安全停止；游标保留在实际已处理的位置，不跳过未处理股票。
- 历史回补改为全天每五分钟触发一次：闭市时以固定低优先级 key 提交下一批，协调器负责同 key 去重；开市时不提交新批次，已运行批次仍在股票边界检查市场状态并保留准确游标。
- 动态日 K 首根柱直接采用行情快照的开盘、最高、最低和最新价；后续快照保留当日开盘，并合并最高、最低和收盘。快照 OHLC 缺失或非法时安全回退到有效价格，分钟 K 行为不变。
- 应用关闭顺序统一为：先停 scheduler 的新提交，再等 coordinator 内已运行详情任务和有界低优先级批次结束，关闭 coordinator，最后关闭 K 线服务和数据库。测试明确断言 workers、pending 和 queue 均已清空。

## RED 证据

首轮新增用例命令：

```text
backend/.venv/bin/pytest \
  backend/tests/test_snapshot_collector.py::test_snapshot_activity_updater_only_updates_recent_supported_series \
  backend/tests/test_snapshot_collector.py::test_scheduler_only_submits_market_snapshot_to_coordinator \
  backend/tests/test_snapshot_collector.py::test_lifespan_wires_one_coordinator_registry_and_detail_service \
  backend/tests/test_bar_service.py::test_history_bootstrapper_batches_with_cursor_and_skips_new_batch_when_open \
  backend/tests/test_indicator_service.py::test_market_indicator_submission_batches_with_cursor_and_retries_stale_version -q
```

结果：`5 failed`，失败点分别为缺少活跃快照更新器、scheduler coordinator 提交入口、单例装配、历史批次游标和全市场指标批次 API，均是目标功能未实现造成的预期 RED。

后续自审又分别先复现：

- 注入共享 coordinator 后 `BarService.close` 错误关闭共享对象：`1 failed`。
- 全市场指标失败后的同版本被内存去重永久阻止：`1 failed`。
- 历史批次在运行中遇到开市时，游标跳过未处理股票：`1 failed`。
- 服务重启后进入新分钟桶时，成交量基线误沿用上一桶：`1 failed`。

正式评审修复先新增三个场景并重跑：

- 首根日 K 快照为开/高/低/最新价 `10/12/9/11` 时，实际仍错误生成 `11/11/11/11`：`1 failed`。
- 历史回补作业仍只在工作日 `15:20` 执行，而不是闭市短周期续跑：`1 failed`。
- 使用真实 `RefreshCoordinator` 重复触发相同回补 key 时不重叠，并在开市后停止新提交：`1 passed`，确认原有协调器去重和开市门禁可直接复用。

## GREEN 证据

- 活跃快照动态柱定向用例：`1 passed`。
- scheduler 提交与兼容回归：`4 passed`。
- 历史批次、游标与取消回归：`3 passed`；安全边界补充用例：`3 passed`。
- 全市场指标批次与单股 bundle 回归：`2 passed`。
- `bar/indicator/detail/coordinator` 相关回归：`120 passed`。
- 任务要求的四文件回归（固定 Node PATH）：`57 passed in 21.92s`。
- 正式评审修复的四个定向场景：`4 passed`。
- 正式评审修复相关回归（动态柱、采集器、调度器、K 线服务）：`139 passed in 12.89s`。

最终完整验证命令：

```text
env PATH='/Users/liufeng/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin:/Users/liufeng/.cache/codex-runtimes/codex-primary-runtime/dependencies/bin/fallback:/usr/bin:/bin:/usr/sbin:/sbin' ./scripts/test.sh
```

最终结果：

```text
548 passed in 59.19s
All checks passed!
Test Files 10 passed (10)
Tests 121 passed (121)
tsc --noEmit 通过
vite build 通过
后端、前端测试与生产构建全部通过
```

Vite 仅保留项目已有的大 chunk 建议警告，本任务未修改前端产物。

## 涉及文件

- `backend/src/a_share_radar/main.py`
- `backend/src/a_share_radar/services/scheduler.py`
- `backend/src/a_share_radar/services/dynamic_bars.py`
- `backend/src/a_share_radar/services/snapshot_collector.py`
- `backend/src/a_share_radar/services/bar_service.py`
- `backend/src/a_share_radar/services/indicator_service.py`
- `backend/tests/test_snapshot_collector.py`
- `backend/tests/test_dynamic_bars.py`
- `backend/tests/test_bar_service.py`
- `backend/tests/test_indicator_service.py`
- `backend/tests/test_audit_fix_a.py`
- `backend/tests/test_audit_fix_b.py`

本任务未修改前端，未推送远程，未部署。
