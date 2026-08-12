import { expect, test } from "@playwright/test";

const PERIOD_LABELS: Record<string, string> = {
  "1d": "日K",
  "30m": "30分",
  "15m": "15分",
  "5m": "5分",
  "60m": "60分",
  "1m": "今日",
};

function clone<T>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T;
}

test("详情聚合缓存静默更新动态柱并在故障时保留页面", async ({ page }, testInfo) => {
  await page.clock.install();
  const consoleErrors: string[] = [];
  const pageErrors: string[] = [];
  let mainFrameNavigations = 0;
  let updateCount = 0;
  let scenarioStarted = false;
  let baseSnapshot: any;
  const snapshots = new Map<string, any>();
  const expectedClientVersions = new Map<string, any>();

  page.on("console", (message) => {
    if (message.type() === "error") consoleErrors.push(message.text());
  });
  page.on("pageerror", (error) => pageErrors.push(error.message));
  page.on("framenavigated", (frame) => {
    if (frame === page.mainFrame()) mainFrameNavigations += 1;
  });

  await page.route("**/api/market/summary", async (route) => {
    const response = await route.fetch();
    const summary = await response.json();
    await route.fulfill({
      response,
      json: { ...summary, market_status: "open", stale: false },
    });
  });

  await page.route("**/api/stocks/SH/600519/detail**", async (route) => {
    const url = new URL(route.request().url());
    const period = url.searchParams.get("period") ?? "1d";
    if (!url.pathname.endsWith("/updates")) {
      if (!baseSnapshot) {
        const response = await route.fetch();
        baseSnapshot = await response.json();
      }
      const snapshot = clone(baseSnapshot);
      const start = Date.parse("2026-08-01T09:30:00+08:00");
      const intervalMinutes = period.endsWith("m") ? Number(period.slice(0, -1)) : 24 * 60;
      snapshot.bars.period = period;
      snapshot.bars.range = period === "1m" ? "today" : "60d";
      snapshot.bars.items = snapshot.bars.items.slice(0, 60).map((item: any, index: number) => ({
        ...item,
        bar_time: new Date(start + intervalMinutes * 60_000 * index).toISOString(),
        acquired_at: new Date(start + intervalMinutes * 60_000 * index).toISOString(),
        is_complete: index < 59,
        quality_status: index < 59 ? "ok" : "partial",
      }));
      Object.values(snapshot.indicators).forEach((indicator: any) => {
        if (indicator) indicator.period = period;
      });
      snapshot.versions = {
        quote: snapshot.stock.captured_at,
        bar: 10,
        indicator: 20,
        indicator_source_bar: 10,
      };
      snapshot.status = { bars: "fresh", indicators: "fresh" };
      snapshots.set(period, snapshot);
      expectedClientVersions.set(period, clone(snapshot.versions));
      await route.fulfill({ status: 200, contentType: "application/json", json: snapshot });
      return;
    }

    const snapshot = snapshots.get(period);
    if (!snapshot) throw new Error(`缺少 ${period} 聚合快照夹具`);
    const expectedVersions = expectedClientVersions.get(period);
    if (!expectedVersions) throw new Error(`缺少 ${period} 客户端版本夹具`);
    expect(url.searchParams.get("quote_version")).toBe(expectedVersions.quote);
    expect(url.searchParams.get("bar_version")).toBe(String(expectedVersions.bar));
    expect(url.searchParams.get("indicator_version")).toBe(String(expectedVersions.indicator));
    if (!scenarioStarted || period !== "30m") {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        json: {
          stock: null,
          bars: null,
          indicators: null,
          versions: snapshot.versions,
          status: snapshot.status,
        },
      });
      return;
    }
    updateCount += 1;
    const last = snapshot.bars.items.at(-1);
    if (updateCount === 1) {
      const stock = {
        ...snapshot.stock,
        latest_price: 1600.12,
        change_amount: 47.80,
        change_percent: 3.08,
        captured_at: "2026-08-04T10:31:00+08:00",
      };
      const current = {
        ...last,
        high_price: Math.max(last.high_price, 1601.00),
        low_price: Math.min(last.low_price, 1500.00),
        close_price: 1600.12,
        volume: last.volume + 1234,
        amount: last.amount + 1_975_000,
        acquired_at: stock.captured_at,
        is_complete: false,
        quality_status: "partial",
      };
      snapshot.stock = stock;
      snapshot.bars.items[snapshot.bars.items.length - 1] = current;
      snapshot.versions = { ...snapshot.versions, quote: stock.captured_at, bar: 11 };
      expectedClientVersions.set(period, clone(snapshot.versions));
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        json: {
          stock,
          bars: { replace_all: false, upsert: [current] },
          indicators: null,
          versions: { ...snapshot.versions, indicator_source_bar: 10 },
          status: { bars: "fresh", indicators: "refreshing" },
        },
      });
      return;
    }
    if (updateCount === 2) {
      const nextTime = new Date(Date.parse(last.bar_time) + 30 * 60_000).toISOString();
      const next = {
        ...last,
        bar_time: nextTime,
        acquired_at: nextTime,
        open_price: 1600.12,
        high_price: 1600.12,
        low_price: 1600.12,
        close_price: 1600.12,
        volume: 5200,
        amount: 8_320_624,
        is_complete: false,
        quality_status: "partial",
      };
      snapshot.bars.items.push(next);
      snapshot.versions = { ...snapshot.versions, bar: 12 };
      expectedClientVersions.set(period, clone(snapshot.versions));
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        json: {
          stock: null,
          bars: { replace_all: false, upsert: [next] },
          indicators: null,
          versions: { ...snapshot.versions, indicator_source_bar: 10 },
          status: { bars: "fresh", indicators: "refreshing" },
        },
      });
      return;
    }
    if (updateCount === 3) {
      const indicators = clone(snapshot.indicators);
      indicators.macd.summary = {
        ...indicators.macd.summary,
        signal_type: "golden_cross",
        signal_date: "2026-08-04",
        recent_signal_days: 0,
        recent_signal_label: "增量金叉",
        status: "golden_after",
      };
      snapshot.indicators = indicators;
      snapshot.versions = {
        ...snapshot.versions,
        indicator: 21,
        indicator_source_bar: 12,
      };
      expectedClientVersions.set(period, clone(snapshot.versions));
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        json: {
          stock: null,
          bars: null,
          indicators,
          versions: snapshot.versions,
          status: { bars: "fresh", indicators: "fresh" },
        },
      });
      return;
    }
    if (updateCount === 4) {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: "{",
      });
      return;
    }

    const replacement = clone(snapshot.bars.items.slice(-60));
    snapshot.bars.items = replacement;
    snapshot.versions = { ...snapshot.versions, bar: 13 };
    expectedClientVersions.set(period, clone(snapshot.versions));
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      json: {
        stock: null,
        bars: { replace_all: true, upsert: replacement },
        indicators: null,
        versions: snapshot.versions,
        status: { bars: "fresh", indicators: "fresh" },
      },
    });
  });

  await page.goto("/stocks/SH/600519");
  await expect(page.getByRole("heading", { name: "贵州茅台" })).toBeVisible();
  await expect(page.getByLabel(/600519 1d K 线图，共 60 根/)).toBeVisible();
  const navigationsAfterInitialRender = mainFrameNavigations;

  for (const period of ["15m", "30m", "5m", "60m", "1m"] as const) {
    await page.getByRole("button", { name: PERIOD_LABELS[period], exact: true }).click();
    await expect(page.getByLabel(new RegExp(`600519 ${period} K 线图，共 60 根`))).toBeVisible();
    await expect(page.getByText("正在加载 K 线数据…")).toHaveCount(0);
    await expect(page.getByText("当前周期暂无 K 线数据")).toHaveCount(0);
  }
  await page.getByRole("button", { name: "30分", exact: true }).click();
  const chart = page.getByLabel("600519 30m K 线图，共 60 根");
  await expect(chart).toBeVisible();
  const visibleRange = page.getByLabel("K 线当前可见区间");
  await page.getByRole("button", { name: "放大 K 线" }).click();
  await expect(visibleRange).toHaveAttribute("data-window", "80");
  scenarioStarted = true;

  await page.clock.fastForward(60_000);
  await expect(page.getByLabel("核心行情")).toContainText("1,600.12");
  const latestBar = page.getByLabel("最新一根 K 线");
  await expect(latestBar).toContainText("高 1,601.00");
  await expect(latestBar).toContainText("低 1,500.00");
  await expect(latestBar).toContainText("收 1,600.12");
  await expect(chart).toBeVisible();
  await expect(visibleRange).toHaveAttribute("data-window", "80");
  expect(updateCount).toBe(1);

  await page.clock.fastForward(60_000);
  await expect(page.getByLabel("600519 30m K 线图，共 61 根")).toBeVisible();
  await expect(page.getByLabel("最新一根 K 线")).toContainText("动态柱");
  await expect(visibleRange).toHaveAttribute("data-window", "80");
  expect(updateCount).toBe(2);

  await page.clock.fastForward(60_000);
  await expect(page.getByText("增量金叉")).toBeVisible();
  expect(updateCount).toBe(3);

  await page.clock.fastForward(60_000);
  await expect(page.getByRole("alert")).toContainText("自动刷新失败");
  await expect(page.getByLabel("核心行情")).toContainText("1,600.12");
  await expect(latestBar).toContainText("收 1,600.12");
  await expect(page.getByText("增量金叉")).toBeVisible();
  await expect(page.getByLabel("600519 30m K 线图，共 61 根")).toBeVisible();
  expect(updateCount).toBe(4);

  await page.clock.fastForward(60_000);
  await expect(page.getByRole("alert")).toHaveCount(0);
  await expect(page.getByLabel("600519 30m K 线图，共 60 根")).toBeVisible();
  await expect(page.getByText("增量金叉")).toBeVisible();
  await expect(visibleRange).toHaveAttribute("data-window", "80");
  expect(updateCount).toBe(5);
  expect(mainFrameNavigations).toBe(navigationsAfterInitialRender);
  expect(consoleErrors).toEqual([]);
  expect(pageErrors).toEqual([]);

  await page.screenshot({
    path: testInfo.outputPath("详情聚合静默更新验收.png"),
    fullPage: true,
  });
});
