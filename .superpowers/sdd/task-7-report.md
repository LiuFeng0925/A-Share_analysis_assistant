# Task 7 实施报告：详情页聚合缓存、增量刷新与预热

## 实施结果

详情页已从“股票、K 线、六类指标分别请求”的模式切换为后端聚合快照与版本增量协议。页面结构和既有指标展示保持不变，数据加载与刷新链路完成以下调整：

- 首次进入只发送一次 `intent=active` 的详情聚合请求；行情摘要仍由原有独立接口提供市场状态。
- 内存缓存和在途请求统一使用 `market/code/period/range/adjustment` 作为键。
- 已缓存周期切换时立即显示；未缓存周期切换时保留当前顶部行情、K 线和指标，待完整聚合结果返回后原子替换。
- 首屏稳定后按“日 K、30 分、15 分、5 分、60 分”顺序空闲预取；当前日 K 已缓存时自动跳过。浏览器不支持 `requestIdleCallback` 时使用 250ms 定时器降级。
- 点击正在预取的周期会复用同一个聚合 Promise，不重复发送大快照请求；结果就绪后调用轻量 `updates` 接口登记 active 并获取最新增量。
- 当前选中周期每 60 秒请求一次版本增量，合并股票快照、K 线、指标、版本和刷新状态。
- 股票报价在同一股票的所有周期缓存间共享最新版本，切换到较早预取的周期时不会回退顶部行情。
- K 线增量支持：相同 `bar_time` 覆盖当前动态柱、新 `bar_time` 追加新柱、`replace_all` 完整替换。
- 指标版本落后于 K 线时保留旧指标结果，并显示“正在更新”或“来源延迟”，不会清空副图。
- 路由代际、选中周期键和 `AbortController` 共同阻止旧股票、旧周期响应覆盖当前页面。
- 页面卸载或切股时清理轮询定时器、空闲回调和在途预取请求。
- K 线图在同股票同周期增量更新时保留缩放区间；默认视窗继续位于序列尾部，手动视窗不漂移；切换周期后再返回时恢复该周期自己的视窗，ECharts 实例不销毁重建。

## 主要文件

- `frontend/src/api/types.ts`：聚合快照、增量响应、版本与刷新状态类型。
- `frontend/src/api/client.ts`：详情聚合与版本增量客户端。
- `frontend/src/pages/StockDetailPage.tsx`：缓存、inflight 去重、空闲预取、原子切换和 60 秒增量合并。
- `frontend/src/components/KlineChart.tsx`：按序列身份保存和恢复缩放视窗。
- 对应测试文件：API URL、缓存切换、预取顺序与复用、增量合并、失败保留、代际隔离、资源清理、视窗恢复。

## TDD 记录

1. 先增加“首次仅请求一次聚合接口”与 API URL 测试，确认旧实现因缺少聚合客户端和页面调用而失败。
2. 实现 API 类型与客户端后，客户端测试转绿。
3. 增加未缓存保留旧图、缓存立即切回、预取 Promise 复用测试，再实现页面聚合状态流。
4. 增加 60 秒版本增量、动态柱覆盖、新柱追加、`replace_all`、指标滞后与失败保留测试，再实现增量合并。
5. 增加切周期返回恢复缩放视窗测试，先确认默认重置视窗的失败，再实现按序列身份保存视窗。
6. 将旧的八路请求与闭市停止轮询测试迁移到聚合/增量契约。
7. 独立审查后补充三项 RED：旧周期缓存导致报价回退、预取点击未登记 active、同周期新增柱导致缩放语义错误；分别以共享最新报价、轻量增量激活，以及“默认态重算尾部 60 根、手动态保持既定窗口”修复并转绿。
8. 正式审查补充 59→120、120→121 与手动缩放三组确定性用例：默认态按数据总量重算，用户触发 `datazoom` 后保存 `{ zoom, manual }`；图表 `setOption` 期间产生的事件不会误标为手动缩放。
9. 将 OHLC 回退测试从等待静态容器改为同时等待开盘、最高、最低具体数值和图表完成，连续定向回归验证稳定性。
10. 最终复审补充跨周期恢复用例：A 周期默认 120 根切到 B 后，A 增至 121 根再切回时按当前数据重算尾部 60 根；只有 `manual=true` 的 A 周期视窗才恢复保存值。另以同步触发 `datazoom` 的图表 mock 验证 `setOption` 不会误标手动态。

## 验证结果

- 定向前端命令连续执行两次，均为 3 个测试文件、100 项通过：
  `env PATH='/Users/liufeng/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin:/Users/liufeng/.cache/codex-runtimes/codex-primary-runtime/dependencies/bin/fallback:/usr/bin:/bin:/usr/sbin:/sbin' pnpm --dir frontend exec vitest run src/api/client.test.ts src/pages/StockDetailPage.test.tsx src/components/KlineChart.test.ts --reporter=dot`
- 前端全量命令 `pnpm --dir frontend test`：10 个测试文件、139 项通过。
- 完整脚本：`./scripts/test.sh` 退出码 0。
  - 后端：548 项通过。
  - Ruff：全部检查通过。
  - 前端：10 个测试文件、139 项通过。
  - TypeScript 检查与 Vite 生产构建通过。
- `git diff --check` 通过。

## 说明

- 本任务只修改详情页的数据获取、缓存、刷新和图表视窗行为，没有调整页面布局与指标业务规则。
- Vite 仍提示既有主包大于 500kB；这不是本任务引入的功能性失败，后续可单独进行代码分包优化。
