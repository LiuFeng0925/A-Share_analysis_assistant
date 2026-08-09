# BOLL、BBIBOLL 指标与分组筛选实施计划

> **面向代理执行者：** 必须使用 `superpowers:executing-plans` 按任务顺序实施。每个行为都遵循测试驱动：先写失败测试并确认失败，再写最小实现。

**目标：** 在不改变现有 MACD、KDJ 行为的前提下，完整接入 BOLL、BBIBOLL 的多周期详情展示、日 K 列表筛选、分组筛选弹层和指标手册。

**架构：** 两类新指标分别使用纯计算模块、独立领域模型、最新摘要表、序列表和标签历史表，由现有 `IndicatorService` 统一准备 K 线并刷新。前端并行获取四类指标，主图只互斥显示一套布林轨道，列表沿用即时筛选与 URL 同步机制。

**技术栈：** Python 3.12、FastAPI、Pydantic 2、DuckDB、pytest、React 19、TypeScript 7、ECharts 6、Vitest、Testing Library、CSS。

## 全局约束

- 设计依据：`docs/superpowers/specs/2026-08-09-BOLL与BBIBOLL指标及分组筛选设计.md`。
- 标准 BOLL 固定使用 `MA(Close,20)` 与 20 周期总体标准差的上下 2 倍标准差。
- BBIBOLL 固定使用 `BBI(3,6,12,24)`、11 周期样本标准差与 6 倍标准差。
- 当前价格位置使用收盘价；最高价、最低价只参与触轨后收回标签。
- 现有 MACD、KDJ 的计算、URL 参数、请求参数、即时刷新、图层标记和联动提示不得改变。
- 列表新指标固定使用日 K；详情支持 `1m/5m/15m/30m/60m/1d/1w/1mo`。
- 新增界面文案、测试名称和描述性注释使用中文。
- 不新增第三方运行时依赖。

---

## 文件结构

### 后端新文件

- `backend/src/a_share_radar/services/boll.py`：标准 BOLL 纯计算、标签检测。
- `backend/src/a_share_radar/services/bbiboll.py`：BBI 与 BBIBOLL 纯计算、结构和形态检测。
- `backend/tests/test_boll.py`：标准 BOLL 数学与标签测试。
- `backend/tests/test_bbiboll.py`：BBIBOLL 数学与标签测试。
- `backend/tests/test_repository_boll.py`：两类新指标仓储与筛选测试。

### 后端修改文件

- `backend/src/a_share_radar/domain/indicators.py`：新增公共轨道质量、位置、标签与两类计算结果。
- `backend/src/a_share_radar/storage/database.py`：新增六张指标表。
- `backend/src/a_share_radar/storage/repository.py`：保存、读取、列表连接与筛选。
- `backend/src/a_share_radar/services/indicator_service.py`：按需和全市场刷新。
- `backend/src/a_share_radar/api/schemas.py`：列表字段与指标响应模型。
- `backend/src/a_share_radar/api/routes.py`：两个详情接口与列表查询参数。
- `backend/tests/test_indicator_service.py`、`backend/tests/test_indicator_api.py`、`backend/tests/test_api.py`：服务和 API 回归。

### 前端修改文件

- `frontend/src/api/types.ts`：新指标、标签与列表筛选类型。
- `frontend/src/api/client.ts`：列表参数和两个详情请求。
- `frontend/src/api/client.test.ts`：URL 序列化与请求测试。
- `frontend/src/pages/StockListPage.tsx`：分组筛选弹层与新筛选状态。
- `frontend/src/pages/StockListPage.test.tsx`：原筛选非回归和新筛选交互。
- `frontend/src/components/KlineChart.tsx`：BOLL/BBIBOLL 主图轨道。
- `frontend/src/components/KlineChart.test.ts`：轨道互斥和旧标记保护。
- `frontend/src/pages/StockDetailPage.tsx`：并行请求、切换控件和两张卡片。
- `frontend/src/pages/StockDetailPage.test.tsx`：周期一致性、卡片与静默刷新。
- `frontend/src/pages/IndicatorManualPage.tsx`：四章节、公式和标签表。
- `frontend/src/pages/IndicatorManualPage.test.tsx`：手册内容测试。
- `frontend/src/app/styles.css`：弹层、切换器、卡片和手册响应式样式。
- `frontend/src/test/fixtures.ts`：BOLL、BBIBOLL 测试数据。

---

### 任务 1：标准 BOLL 纯计算

**文件：**

- 新建：`backend/tests/test_boll.py`
- 新建：`backend/src/a_share_radar/services/boll.py`
- 修改：`backend/src/a_share_radar/domain/indicators.py`

**接口：**

- 输入：`calculate_boll_series(bars, latest_quote, trading_days, now, market_open, period)`。
- 输出：`BollCalculation(summary: BollSummary, points: tuple[BollPoint, ...], tags: tuple[BandTag, ...])`。
- 后续任务依赖枚举：`BandPosition`、`BandVolatility`、`BandRunState`、`BollTagType`、`BandQuality`。

- [ ] **步骤 1：写数学口径失败测试**

```python
def test_boll_使用20周期总体标准差():
    result = calculate_boll_series(make_bars(range(1, 21)), now=NOW, period="1d")
    point = result.points[-1]
    assert point.middle == pytest.approx(10.5)
    assert point.upper == pytest.approx(22.03256259)
    assert point.lower == pytest.approx(-1.03256259)
```

同时覆盖少于 20 根、零宽度 `%B=0.5`、四类收盘位置和动态柱质量。

- [ ] **步骤 2：运行测试并确认按预期失败**

运行：`backend/.venv/bin/pytest backend/tests/test_boll.py -q`

预期：因 `services.boll` 或 BOLL 领域类型尚不存在而失败。

- [ ] **步骤 3：实现最小轨道计算**

```python
def population_std(values: Sequence[float]) -> float:
    mean = sum(values) / len(values)
    return sqrt(sum((value - mean) ** 2 for value in values) / len(values))

def boll_values(closes: Sequence[float]) -> tuple[float, float, float]:
    window = closes[-20:]
    middle = sum(window) / 20
    deviation = population_std(window)
    return middle, middle + 2 * deviation, middle - 2 * deviation
```

实现领域对象、动态柱复用、质量和位置判断，只做到当前测试通过。

- [ ] **步骤 4：写并运行标签失败测试**

覆盖此前 120 个宽度的 20%/10% 分位、向上/向下开口、突破、1–3 根回归、沿轨和触轨收回。

运行：`backend/.venv/bin/pytest backend/tests/test_boll.py -q`

预期：新标签断言失败。

- [ ] **步骤 5：实现 BOLL 标签并转绿**

```python
def crossed_above(previous: BollPoint, current: BollPoint, previous_close: float, close: float) -> bool:
    return previous_close <= previous.upper and close > current.upper
```

实现设计文档第 6.3 节所有规则；极度收口命中时不重复低波动收口。

运行：`backend/.venv/bin/pytest backend/tests/test_boll.py backend/tests/test_macd.py backend/tests/test_kdj.py -q`

预期：全部通过。

- [ ] **步骤 6：提交任务 1**

```bash
git add backend/src/a_share_radar/domain/indicators.py backend/src/a_share_radar/services/boll.py backend/tests/test_boll.py
git commit -m "feat: 添加标准 BOLL 计算与标签"
```

---

### 任务 2：BBIBOLL 纯计算

**文件：**

- 新建：`backend/tests/test_bbiboll.py`
- 新建：`backend/src/a_share_radar/services/bbiboll.py`
- 修改：`backend/src/a_share_radar/domain/indicators.py`

**接口：**

- 输入：`calculate_bbiboll_series(...)` 与任务 1 同构。
- 输出：`BbiBollCalculation`，序列字段为 `middle/upper/lower/bandwidth/percent_b`，额外包含 `middle_direction` 与 `structure`。
- 枚举：`BbiDirection`、`BbiStructure`、`BbiBollTagType`。

- [ ] **步骤 1：写 BBI 与样本标准差失败测试**

```python
def test_bbiboll_使用多周期BBI和11周期样本标准差():
    result = calculate_bbiboll_series(make_bars(range(1, 35)), now=NOW, period="1d")
    assert result.points[-1].middle == pytest.approx(expected_bbi)
    assert result.points[-1].upper == pytest.approx(expected_bbi + 6 * expected_sample_std)
```

同时断言 34 根之前完整轨道不足。

- [ ] **步骤 2：运行并确认失败**

运行：`backend/.venv/bin/pytest backend/tests/test_bbiboll.py -q`

预期：因模块或领域类型不存在而失败。

- [ ] **步骤 3：实现 BBIBOLL 基础序列**

```python
def sample_std(values: Sequence[float]) -> float:
    mean = sum(values) / len(values)
    return sqrt(sum((value - mean) ** 2 for value in values) / (len(values) - 1))

def bbi_at(closes: Sequence[float]) -> float:
    return sum(sum(closes[-period:]) / period for period in (3, 6, 12, 24)) / 4
```

- [ ] **步骤 4：写结构与形态失败测试**

分别构造 BBI 连续上行/下行、四类价格结构、收口上方阳线、收口下方阴线、趋势突破、1–3 根回轨和连续两根轨外运行。

- [ ] **步骤 5：实现形态并转绿**

```python
body_above = close > open_price and min(open_price, close) > middle
body_below = close < open_price and max(open_price, close) < middle
```

运行：`backend/.venv/bin/pytest backend/tests/test_bbiboll.py backend/tests/test_boll.py -q`

预期：全部通过，且测试证明 BBIBOLL 未读取标准 BOLL 数值。

- [ ] **步骤 6：提交任务 2**

```bash
git add backend/src/a_share_radar/domain/indicators.py backend/src/a_share_radar/services/bbiboll.py backend/tests/test_bbiboll.py
git commit -m "feat: 添加 BBIBOLL 计算与形态标签"
```

---

### 任务 3：存储、服务与指标接口

**文件：**

- 新建：`backend/tests/test_repository_boll.py`
- 修改：`backend/src/a_share_radar/storage/database.py`
- 修改：`backend/src/a_share_radar/storage/repository.py`
- 修改：`backend/src/a_share_radar/services/indicator_service.py`
- 修改：`backend/src/a_share_radar/api/schemas.py`
- 修改：`backend/src/a_share_radar/api/routes.py`
- 修改：`backend/tests/test_indicator_service.py`
- 修改：`backend/tests/test_indicator_api.py`

**接口：**

- 仓储：`upsert_boll/get_boll`、`upsert_bbiboll/get_bbiboll`。
- 服务：`get_stock_boll/get_stock_bbiboll`、`refresh_stock_boll/refresh_stock_bbiboll`。
- API：`GET .../indicators/boll`、`GET .../indicators/bbiboll`。

- [ ] **步骤 1：写仓储失败测试**

```python
repository.upsert_boll(calculation)
stored = repository.get_boll(Market.SH, "600000", "1d")
assert stored.summary.position == BandPosition.ABOVE_UPPER
assert {tag.tag_type for tag in stored.tags} == {BollTagType.UPPER_BREAKOUT, BollTagType.UPWARD_EXPANSION}
```

同时测试重算会删除已经消失的盘中标签，且 BBIBOLL 数据独立。

- [ ] **步骤 2：确认仓储测试失败**

运行：`backend/.venv/bin/pytest backend/tests/test_repository_boll.py -q`

预期：缺少表或仓储方法。

- [ ] **步骤 3：实现六张表和原子仓储**

新表：`indicator_boll_latest/series/tag`、`indicator_bbiboll_latest/series/tag`。在一个连接事务中先删除同标的同周期旧序列和标签，再写入同一批次摘要、序列、标签。

- [ ] **步骤 4：写服务与 API 失败测试**

```python
response = client.get("/api/stocks/SH/600000/indicators/boll?period=30m")
assert response.status_code == 200
assert response.json()["period"] == "30m"
assert response.json()["items"][-1]["middle"] is not None
```

覆盖全部周期校验、动态质量、旧缓存错误标记和两个接口。

- [ ] **步骤 5：接入统一刷新并转绿**

```python
for indicator_name, refresh in (
    ("MACD", self.refresh_stock_macd),
    ("KDJ", self.refresh_stock_kdj),
    ("BOLL", self.refresh_stock_boll),
    ("BBIBOLL", self.refresh_stock_bbiboll),
):
    ...
```

日 K 至少准备一年范围；其他周期沿用现有指标回看范围。详情按需计算，全市场只刷新日 K。

运行：`backend/.venv/bin/pytest backend/tests/test_repository_boll.py backend/tests/test_indicator_service.py backend/tests/test_indicator_api.py -q`

预期：全部通过。

- [ ] **步骤 6：提交任务 3**

```bash
git add backend/src backend/tests/test_repository_boll.py backend/tests/test_indicator_service.py backend/tests/test_indicator_api.py
git commit -m "feat: 接入布林指标存储与详情接口"
```

---

### 任务 4：日 K 列表数据与后端筛选

**文件：**

- 修改：`backend/src/a_share_radar/storage/repository.py`
- 修改：`backend/src/a_share_radar/api/routes.py`
- 修改：`backend/src/a_share_radar/api/schemas.py`
- 修改：`backend/tests/test_repository_boll.py`
- 修改：`backend/tests/test_api.py`

**接口：**

- 新查询参数：`boll_tags`、`boll_position`、`boll_recent_window`、`bbiboll_patterns`、`bbiboll_structure`、`bbiboll_recent_window`。
- 同组多选为 OR；跨控件和跨指标组为 AND。

- [ ] **步骤 1：写筛选失败测试**

构造四只股票，分别覆盖单标签、多标签、时间过期、质量错误，并断言：

```python
rows = repository.list_stocks(
    boll_tags=["upper_breakout", "upward_expansion"],
    boll_recent_window="3d",
    bbiboll_structure="bullish",
)
assert [row.code for row in rows] == ["600001"]
```

另加现有 MACD、KDJ 条件与新条件组合测试。

- [ ] **步骤 2：运行并确认失败**

运行：`backend/.venv/bin/pytest backend/tests/test_repository_boll.py backend/tests/test_api.py -q`

- [ ] **步骤 3：实现列表连接与参数校验**

使用日 K latest 左连接和 tag 表 `EXISTS` 子查询；交易日距离读取标签表的 `recent_days`。不修改现有 MACD、KDJ SQL 条件。

- [ ] **步骤 4：运行列表与旧指标回归**

运行：`backend/.venv/bin/pytest backend/tests/test_repository_boll.py backend/tests/test_repository_macd.py backend/tests/test_repository_kdj.py backend/tests/test_api.py -q`

预期：全部通过。

- [ ] **步骤 5：提交任务 4**

```bash
git add backend/src/a_share_radar/storage/repository.py backend/src/a_share_radar/api backend/tests/test_repository_boll.py backend/tests/test_api.py
git commit -m "feat: 增加日 K 布林指标筛选"
```

---

### 任务 5：前端类型、请求与分组筛选弹层

**文件：**

- 修改：`frontend/src/api/types.ts`
- 修改：`frontend/src/api/client.ts`
- 修改：`frontend/src/api/client.test.ts`
- 修改：`frontend/src/pages/StockListPage.tsx`
- 修改：`frontend/src/pages/StockListPage.test.tsx`
- 修改：`frontend/src/app/styles.css`

**接口：**

- `StockQuery` 增加与任务 4 同名的 camelCase 字段。
- 弹层不使用草稿状态；所有 `onChange` 继续立即 `setPage(1)`。

- [ ] **步骤 1：写请求参数失败测试**

```typescript
await marketApi.getStocks({
  ...baseQuery,
  bollTags: ["upper_breakout", "upward_expansion"],
  bollRecentWindow: "3d",
  bbibollStructure: "bullish",
});
expect(fetchUrl()).toContain("boll_tags=upper_breakout");
expect(fetchUrl()).toContain("boll_tags=upward_expansion");
```

- [ ] **步骤 2：确认失败后实现类型和序列化**

运行：`pnpm --dir frontend test -- --run src/api/client.test.ts`

预期先因类型/序列化缺失失败；实现后通过。

- [ ] **步骤 3：写分组弹层失败测试**

```typescript
fireEvent.click(screen.getByRole("button", { name: /指标筛选/ }));
expect(screen.getByRole("group", { name: "MACD 指标筛选" })).toBeVisible();
expect(screen.getByRole("group", { name: "KDJ 指标筛选" })).toBeVisible();
expect(screen.getByRole("button", { name: /BOLL/ })).toBeInTheDocument();
```

保留并更新原测试：原有选项和请求对象必须一字不变；增加外部点击、Escape、组收起、选中计数、清空和 URL 恢复。

- [ ] **步骤 4：用现有视觉体系实现弹层**

桌面端为工具栏下方白色分组面板，移动端为底部抽屉；边框、圆角、阴影和蓝色选中态复用当前设计变量。唯一强调元素是四组左侧的指标色条，用来快速定位组别，不新增装饰文案。

- [ ] **步骤 5：运行筛选测试并转绿**

运行：`pnpm --dir frontend test -- --run src/pages/StockListPage.test.tsx src/api/client.test.ts`

预期：新旧筛选测试全部通过。

- [ ] **步骤 6：提交任务 5**

```bash
git add frontend/src/api frontend/src/pages/StockListPage.tsx frontend/src/pages/StockListPage.test.tsx frontend/src/app/styles.css
git commit -m "feat: 将指标筛选改为分组弹层"
```

---

### 任务 6：详情主图轨道、双卡片与静默刷新

**文件：**

- 修改：`frontend/src/test/fixtures.ts`
- 修改：`frontend/src/components/KlineChart.tsx`
- 修改：`frontend/src/components/KlineChart.test.ts`
- 修改：`frontend/src/pages/StockDetailPage.tsx`
- 修改：`frontend/src/pages/StockDetailPage.test.tsx`
- 修改：`frontend/src/app/styles.css`

**接口：**

- `KlineChart` 新增 `boll`、`bbiboll`、`bandOverlay: "boll" | "bbiboll" | "none"`。
- `StockDetailPage` 使用 `marketApi.getBollIndicator/getBbiBollIndicator`。

- [ ] **步骤 1：写轨道互斥失败测试**

```typescript
const option = buildKlineOption(series, macd, divergences, kdj, boll, bbiboll, "boll");
expect(seriesNames(option)).toEqual(expect.arrayContaining(["BOLL UP", "BOLL MID", "BOLL LOW"]));
expect(seriesNames(option)).not.toContain("BBIBOLL UPR");
```

另测 `bbiboll` 和 `none`，并断言 K 线价格高低点、MACD 背离/交叉、KDJ 交叉仍存在。

- [ ] **步骤 2：确认失败并实现 ECharts 轨道**

运行：`pnpm --dir frontend test -- --run src/components/KlineChart.test.ts`

轨道映射到主图 `xAxisIndex: 0 / yAxisIndex: 0`，不新增网格，不写事件大段文字。

- [ ] **步骤 3：写详情交互失败测试**

覆盖：四指标并行请求、`BOLL/BBIBOLL/关闭` 三态、会话保存、周期切换响应隔离、两张卡片始终存在、不显示轨道具体数值、动态/确认时间。

- [ ] **步骤 4：实现详情状态与卡片**

```typescript
type BandOverlay = "boll" | "bbiboll" | "none";
const [bandOverlay, setBandOverlay] = useState<BandOverlay>(
  () => (sessionStorage.getItem("band-overlay") as BandOverlay | null) ?? "boll",
);
```

请求与现有 MACD/KDJ 使用相同缓存键、取消信号和周期一致性保护。右侧卡片只展示标签、最近 1–3 个事件和时间。

- [ ] **步骤 5：运行详情与轮询回归**

运行：`pnpm --dir frontend test -- --run src/components/KlineChart.test.ts src/pages/StockDetailPage.test.tsx src/hooks/usePolling.test.tsx`

预期：全部通过。

- [ ] **步骤 6：提交任务 6**

```bash
git add frontend/src/components frontend/src/pages/StockDetailPage.tsx frontend/src/pages/StockDetailPage.test.tsx frontend/src/test/fixtures.ts frontend/src/app/styles.css
git commit -m "feat: 在详情页展示 BOLL 与 BBIBOLL"
```

---

### 任务 7：扩展关键指标介绍手册

**文件：**

- 修改：`frontend/src/pages/IndicatorManualPage.tsx`
- 修改：`frontend/src/pages/IndicatorManualPage.test.tsx`
- 修改：`frontend/src/app/styles.css`

**接口：**

- 手册章节固定为 MACD、KDJ、标准 BOLL、BBIBOLL。
- BOLL、BBIBOLL 章节各自包含公式表与标签定义表。

- [ ] **步骤 1：写手册失败测试**

```typescript
expect(screen.getByRole("heading", { name: "BBIBOLL 指标" })).toBeInTheDocument();
expect(screen.getByText("BBI(3,6,12,24) + STD(11) × 6")).toBeInTheDocument();
expect(screen.getByText("收口·中轨上方阳线")).toBeInTheDocument();
expect(screen.getByText(/当前位置统一使用收盘价/)).toBeInTheDocument();
```

- [ ] **步骤 2：运行并确认失败**

运行：`pnpm --dir frontend test -- --run src/pages/IndicatorManualPage.test.tsx`

- [ ] **步骤 3：扩展数据模型与页面**

为手册模型增加 `formulaRows`、`tagRows` 和 BBIBOLL 图示类型。MACD/KDJ 原文保持不变；标准 BOLL 状态改为“已接入”。表格在窄屏横向滚动，不压缩公式。

- [ ] **步骤 4：运行手册与应用路由测试**

运行：`pnpm --dir frontend test -- --run src/pages/IndicatorManualPage.test.tsx src/app/App.test.tsx src/components/AppShell.test.tsx`

预期：全部通过。

- [ ] **步骤 5：提交任务 7**

```bash
git add frontend/src/pages/IndicatorManualPage.tsx frontend/src/pages/IndicatorManualPage.test.tsx frontend/src/app/styles.css
git commit -m "docs: 补充 BOLL 与 BBIBOLL 指标手册"
```

---

### 任务 8：全量验证、线上部署与冒烟

**文件：**

- 修改范围：仅限任务 1 至任务 7 已列出的功能文件，并且每个验证缺陷必须先增加失败测试再修复。
- 部署：`scripts/deploy_server.sh`

- [ ] **步骤 1：运行后端全量测试和静态检查**

```bash
backend/.venv/bin/pytest backend/tests -q
backend/.venv/bin/ruff check backend/src backend/tests
```

预期：全部通过，无新增警告。

- [ ] **步骤 2：运行前端全量测试和生产构建**

```bash
pnpm --dir frontend test
pnpm --dir frontend build
```

预期：Vitest 全通过，TypeScript 与 Vite 构建成功。

- [ ] **步骤 3：本地浏览器验收**

启动 `./scripts/dev.sh`，验证：

- 列表分组弹层与原 MACD/KDJ 筛选；
- BOLL/BBIBOLL 日 K 新筛选；
- 详情三态轨道、两张卡片、30 分钟周期；
- MACD 背离、金死叉、KDJ 金死叉、价格高低点没有消失；
- 手册公式表和移动端布局。

- [ ] **步骤 4：检查差异并提交修正**

```bash
git diff --check
git status --short
```

若本地验收发现缺陷，必须先增加能复现的失败测试，再修复并提交。

- [ ] **步骤 5：推送 main 并部署**

```bash
git push origin main
DEPLOY_ENABLE_HTTPS=false ./scripts/deploy_server.sh
```

- [ ] **步骤 6：线上冒烟**

检查健康接口、任选一只股票的 BOLL/BBIBOLL 日 K 与 30 分钟接口、列表新筛选、详情轨道和手册页面。线上版本必须对应本地最终提交。
