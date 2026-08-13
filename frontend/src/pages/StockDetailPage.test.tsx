import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { marketApi } from "../api/client";
import type { StockDetailSnapshot } from "../api/types";
import {
  bbiBollIndicatorFixture,
  bollIndicatorFixture,
  dailyBarsFixture,
  dmiIndicatorFixture,
  kdjIndicatorFixture,
  macdIndicatorFixture,
  psyIndicatorFixture,
  stockDetailFixture,
  summaryFixture,
  todayBarsFixture,
} from "../test/fixtures";
import { StockDetailPage } from "./StockDetailPage";

vi.mock("../api/client", () => ({
  isAbortError: (error: unknown) => error instanceof DOMException && error.name === "AbortError",
  marketApi: {
    getStock: vi.fn(),
    getBars: vi.fn(),
    getSummary: vi.fn(),
    getStocks: vi.fn(),
    getMacdIndicator: vi.fn(),
    getKdjIndicator: vi.fn(),
    getPsyIndicator: vi.fn(),
    getDmiIndicator: vi.fn(),
    getBollIndicator: vi.fn(),
    getBbiBollIndicator: vi.fn(),
    getStockDetail: vi.fn(),
    getStockDetailUpdates: vi.fn(),
  },
}));

function detailSnapshot({
  stock = stockDetailFixture,
  bars = dailyBarsFixture,
  macd = macdIndicatorFixture,
  kdj = kdjIndicatorFixture,
  psy = psyIndicatorFixture,
  dmi = dmiIndicatorFixture,
  boll = bollIndicatorFixture,
  bbiboll = bbiBollIndicatorFixture,
  barVersion = 1,
  indicatorVersion = 1,
  indicatorSourceBar = barVersion,
  barsStatus = "fresh",
  indicatorsStatus = "fresh",
}: {
  stock?: typeof stockDetailFixture;
  bars?: typeof dailyBarsFixture;
  macd?: typeof macdIndicatorFixture;
  kdj?: typeof kdjIndicatorFixture;
  psy?: typeof psyIndicatorFixture;
  dmi?: typeof dmiIndicatorFixture;
  boll?: typeof bollIndicatorFixture;
  bbiboll?: typeof bbiBollIndicatorFixture;
  barVersion?: number;
  indicatorVersion?: number;
  indicatorSourceBar?: number;
  barsStatus?: StockDetailSnapshot["status"]["bars"];
  indicatorsStatus?: StockDetailSnapshot["status"]["indicators"];
} = {}): StockDetailSnapshot {
  return {
    stock,
    bars,
    indicators: { macd, kdj, psy, dmi, boll, bbiboll },
    versions: {
      quote: stock.captured_at,
      bar: barVersion,
      indicator: indicatorVersion,
      indicator_source_bar: indicatorSourceBar,
    },
    status: { bars: barsStatus, indicators: indicatorsStatus },
  };
}

function detailSnapshotForPeriod(period: "1d" | "30m" | "15m" | "5m" | "60m" | "1w" | "1mo") {
  return detailSnapshot({
    bars: { ...dailyBarsFixture, period },
    macd: { ...macdIndicatorFixture, period },
    kdj: { ...kdjIndicatorFixture, period },
    psy: { ...psyIndicatorFixture, period },
    dmi: { ...dmiIndicatorFixture, period },
    boll: { ...bollIndicatorFixture, period },
    bbiboll: { ...bbiBollIndicatorFixture, period },
  });
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((resolvePromise, rejectPromise) => {
    resolve = resolvePromise;
    reject = rejectPromise;
  });
  return { promise, resolve, reject };
}

vi.mock("../components/KlineChart", () => ({
  KlineChart: ({
    series,
    macd,
    kdj,
    psy,
    dmi,
    boll,
    bbiBoll,
    bandOverlay,
  }: {
    series: typeof dailyBarsFixture;
    macd?: typeof macdIndicatorFixture | null;
    kdj?: typeof kdjIndicatorFixture | null;
    psy?: typeof psyIndicatorFixture | null;
    dmi?: typeof dmiIndicatorFixture | null;
    boll?: typeof bollIndicatorFixture | null;
    bbiBoll?: typeof bbiBollIndicatorFixture | null;
    bandOverlay?: "boll" | "bbiboll" | "none";
  }) => (
    <div
      data-testid="kline-chart"
      data-macd-divergence-count={macd?.divergences.length ?? 0}
      data-first-bar-time={series.items[0]?.bar_time ?? ""}
    >
      {series.period}:{series.items.length}:{macd?.summary.recent_signal_label ?? "无 MACD"}:{kdj?.summary.recent_signal_label ?? "无 KDJ"}:{psy?.summary.recent_signal_label ?? "无 PSY"}:{dmi?.summary.status ?? "无 DMI"}:{bandOverlay}:{boll?.summary.position ?? "无 BOLL"}:{bbiBoll?.summary.structure ?? "无 BBIBOLL"}
    </div>
  ),
}));

beforeEach(() => {
  window.sessionStorage.clear();
  vi.mocked(marketApi.getStock).mockReset().mockResolvedValue(stockDetailFixture);
  vi.mocked(marketApi.getBars).mockReset().mockResolvedValue(dailyBarsFixture);
  vi.mocked(marketApi.getSummary).mockReset().mockResolvedValue(summaryFixture);
  vi.mocked(marketApi.getStocks).mockReset().mockResolvedValue({
    total: 0,
    page: 1,
    page_size: 10,
    items: [],
  });
  vi.mocked(marketApi.getMacdIndicator).mockReset().mockResolvedValue(macdIndicatorFixture);
  vi.mocked(marketApi.getKdjIndicator).mockReset().mockResolvedValue(kdjIndicatorFixture);
  vi.mocked(marketApi.getPsyIndicator).mockReset().mockResolvedValue(psyIndicatorFixture);
  vi.mocked(marketApi.getDmiIndicator).mockReset().mockResolvedValue(dmiIndicatorFixture);
  vi.mocked(marketApi.getBollIndicator).mockReset().mockResolvedValue(bollIndicatorFixture);
  vi.mocked(marketApi.getBbiBollIndicator).mockReset().mockResolvedValue(bbiBollIndicatorFixture);
  vi.mocked(marketApi.getStockDetail).mockReset().mockImplementation(async (query, options) => {
    const [nextStock, nextBars, nextMacd, nextKdj, nextPsy, nextDmi, nextBoll, nextBbiBoll] = await Promise.all([
      marketApi.getStock(query.market, query.code, options),
      marketApi.getBars(query, options),
      marketApi.getMacdIndicator(query.market, query.code, query.period, options),
      marketApi.getKdjIndicator(query.market, query.code, query.period, options),
      marketApi.getPsyIndicator(query.market, query.code, query.period, options),
      marketApi.getDmiIndicator(query.market, query.code, query.period, options),
      marketApi.getBollIndicator(query.market, query.code, query.period, options),
      marketApi.getBbiBollIndicator(query.market, query.code, query.period, options),
    ]);
    return detailSnapshot({
      stock: nextStock,
      bars: nextBars,
      macd: nextMacd,
      kdj: nextKdj,
      psy: nextPsy,
      dmi: nextDmi,
      boll: nextBoll,
      bbiboll: nextBbiBoll,
    });
  });
  vi.mocked(marketApi.getStockDetailUpdates).mockReset().mockResolvedValue({
    stock: null,
    bars: null,
    indicators: null,
    versions: {
      quote: stockDetailFixture.captured_at,
      bar: 1,
      indicator: 1,
      indicator_source_bar: 1,
    },
    status: { bars: "fresh", indicators: "fresh" },
  });
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

function renderDetail(path = "/stocks/SH/600519") {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="/stocks/:market/:code" element={<StockDetailPage />} />
      </Routes>
    </MemoryRouter>,
  );
}

test("首次打开只请求一次详情聚合接口", async () => {
  vi.mocked(marketApi.getStockDetail).mockResolvedValue(detailSnapshot());
  vi.mocked(marketApi.getStock).mockReset();
  vi.mocked(marketApi.getBars).mockReset();
  vi.mocked(marketApi.getMacdIndicator).mockReset();
  vi.mocked(marketApi.getKdjIndicator).mockReset();
  vi.mocked(marketApi.getPsyIndicator).mockReset();
  vi.mocked(marketApi.getDmiIndicator).mockReset();
  vi.mocked(marketApi.getBollIndicator).mockReset();
  vi.mocked(marketApi.getBbiBollIndicator).mockReset();

  renderDetail();

  expect(await screen.findByRole("heading", { name: /贵州茅台/ })).toBeInTheDocument();
  expect(marketApi.getStockDetail).toHaveBeenCalledTimes(1);
  expect(marketApi.getStockDetail).toHaveBeenCalledWith(
    {
      market: "SH",
      code: "600519",
      period: "1d",
      range: "60d",
      adjustment: "qfq",
    },
    expect.objectContaining({ intent: "active", signal: expect.any(AbortSignal) }),
  );
  expect(marketApi.getStock).not.toHaveBeenCalled();
  expect(marketApi.getBars).not.toHaveBeenCalled();
  expect(marketApi.getMacdIndicator).not.toHaveBeenCalled();
  expect(marketApi.getDmiIndicator).not.toHaveBeenCalled();
});

test("未缓存周期加载时保留旧图，聚合结果完成后再原子替换", async () => {
  const pendingThirtyMinute = deferred<StockDetailSnapshot>();
  vi.stubGlobal("requestIdleCallback", vi.fn(() => 1));
  vi.stubGlobal("cancelIdleCallback", vi.fn());
  vi.mocked(marketApi.getStockDetail).mockImplementation((query) => (
    query.period === "30m"
      ? pendingThirtyMinute.promise
      : Promise.resolve(detailSnapshot())
  ));

  renderDetail();
  expect(await screen.findByTestId("kline-chart")).toHaveTextContent("1d:1");

  fireEvent.click(screen.getByRole("button", { name: "30分" }));

  expect(screen.getByRole("button", { name: "30分" })).toHaveAttribute("aria-pressed", "true");
  expect(screen.getByTestId("kline-chart")).toHaveTextContent("1d:1");
  expect(screen.getByText("正在刷新 K 线…")).toBeInTheDocument();

  await act(async () => pendingThirtyMinute.resolve(detailSnapshotForPeriod("30m")));

  expect(screen.getByTestId("kline-chart")).toHaveTextContent("30m:1");
  expect(screen.getByText("MACD 指标 · 30分")).toBeInTheDocument();
});

test("首次周期仍在准备时短轮询直到 K 线落库", async () => {
  vi.useFakeTimers();
  vi.stubGlobal("requestIdleCallback", vi.fn(() => 1));
  vi.stubGlobal("cancelIdleCallback", vi.fn());
  const emptyFifteenMinute = detailSnapshot({
    bars: { ...dailyBarsFixture, period: "15m", items: [] },
    macd: { ...macdIndicatorFixture, period: "15m" },
    kdj: { ...kdjIndicatorFixture, period: "15m" },
    psy: { ...psyIndicatorFixture, period: "15m" },
    dmi: { ...dmiIndicatorFixture, period: "15m" },
    boll: { ...bollIndicatorFixture, period: "15m" },
    bbiboll: { ...bbiBollIndicatorFixture, period: "15m" },
    barVersion: 0,
    indicatorVersion: 0,
    indicatorSourceBar: 0,
    barsStatus: "preparing",
    indicatorsStatus: "preparing",
  });
  vi.mocked(marketApi.getStockDetail).mockImplementation((query) => Promise.resolve(
    query.period === "15m" ? emptyFifteenMinute : detailSnapshot(),
  ));
  vi.mocked(marketApi.getStockDetailUpdates)
    .mockResolvedValueOnce({
      stock: null,
      bars: null,
      indicators: null,
      versions: {
        quote: stockDetailFixture.captured_at,
        bar: 0,
        indicator: 0,
        indicator_source_bar: 0,
      },
      status: { bars: "preparing", indicators: "preparing" },
    })
    .mockResolvedValueOnce({
      stock: null,
      bars: {
        replace_all: true,
        upsert: [dailyBarsFixture.items[0]],
      },
      indicators: null,
      versions: {
        quote: stockDetailFixture.captured_at,
        bar: 1,
        indicator: 0,
        indicator_source_bar: 0,
      },
      status: { bars: "fresh", indicators: "preparing" },
    });

  renderDetail();
  await act(async () => Promise.resolve());
  fireEvent.click(screen.getByRole("button", { name: "15分" }));
  await act(async () => Promise.resolve());

  expect(screen.getByText("当前周期暂无 K 线数据")).toBeInTheDocument();
  expect(marketApi.getStockDetailUpdates).toHaveBeenCalledTimes(1);

  await act(async () => vi.advanceTimersByTimeAsync(1_000));

  expect(screen.getByTestId("kline-chart")).toHaveTextContent("15m:1");
  expect(marketApi.getStockDetailUpdates).toHaveBeenCalledTimes(2);
});

test("点击预取到的准备中周期只复用一条更新请求", async () => {
  vi.useFakeTimers();
  const idleCallbacks: IdleRequestCallback[] = [];
  vi.stubGlobal("requestIdleCallback", vi.fn((callback: IdleRequestCallback) => {
    idleCallbacks.push(callback);
    return idleCallbacks.length;
  }));
  vi.stubGlobal("cancelIdleCallback", vi.fn());
  const emptyThirtyMinute = detailSnapshot({
    bars: { ...dailyBarsFixture, period: "30m", items: [] },
    barVersion: 0,
    indicatorVersion: 0,
    indicatorSourceBar: 0,
    barsStatus: "preparing",
    indicatorsStatus: "preparing",
  });
  const pendingUpdate = deferred<Awaited<ReturnType<typeof marketApi.getStockDetailUpdates>>>();
  vi.mocked(marketApi.getStockDetail).mockImplementation((query) => Promise.resolve(
    query.period === "30m" ? emptyThirtyMinute : detailSnapshot(),
  ));
  vi.mocked(marketApi.getStockDetailUpdates).mockReturnValue(pendingUpdate.promise);

  renderDetail();
  await act(async () => Promise.resolve());
  expect(screen.getByTestId("kline-chart")).toHaveTextContent("1d:1");
  act(() => idleCallbacks.shift()?.({ didTimeout: false, timeRemaining: () => 10 }));
  await act(async () => Promise.resolve());
  fireEvent.click(screen.getByRole("button", { name: "30分" }));
  await act(async () => Promise.resolve());

  expect(marketApi.getStockDetailUpdates).toHaveBeenCalledTimes(1);

  act(() => vi.advanceTimersByTime(1_000));
  expect(marketApi.getStockDetailUpdates).toHaveBeenCalledTimes(1);
});

test("切回已缓存周期立即展示且不重复请求", async () => {
  vi.stubGlobal("requestIdleCallback", vi.fn(() => 1));
  vi.stubGlobal("cancelIdleCallback", vi.fn());
  vi.mocked(marketApi.getStockDetail).mockImplementation((query) => Promise.resolve(
    query.period === "30m" ? detailSnapshotForPeriod("30m") : detailSnapshot(),
  ));

  renderDetail();
  expect(await screen.findByTestId("kline-chart")).toHaveTextContent("1d:1");
  fireEvent.click(screen.getByRole("button", { name: "30分" }));
  expect(await screen.findByTestId("kline-chart")).toHaveTextContent("30m:1");
  expect(marketApi.getStockDetail).toHaveBeenCalledTimes(2);

  fireEvent.click(screen.getByRole("button", { name: "日K" }));

  expect(screen.getByTestId("kline-chart")).toHaveTextContent("1d:1");
  expect(screen.queryByText("正在刷新 K 线…")).not.toBeInTheDocument();
  expect(marketApi.getStockDetail).toHaveBeenCalledTimes(2);
});

test("点击正在预取的周期会复用同一个 Promise", async () => {
  const idleCallbacks: IdleRequestCallback[] = [];
  const pendingThirtyMinute = deferred<StockDetailSnapshot>();
  vi.stubGlobal("requestIdleCallback", vi.fn((callback: IdleRequestCallback) => {
    idleCallbacks.push(callback);
    return idleCallbacks.length;
  }));
  vi.stubGlobal("cancelIdleCallback", vi.fn());
  vi.mocked(marketApi.getStockDetail).mockImplementation((query) => (
    query.period === "30m"
      ? pendingThirtyMinute.promise
      : Promise.resolve(detailSnapshotForPeriod(query.period as "1d" | "15m" | "5m" | "60m"))
  ));

  renderDetail();
  expect(await screen.findByTestId("kline-chart")).toHaveTextContent("1d:1");
  expect(idleCallbacks).toHaveLength(1);
  act(() => idleCallbacks.shift()?.({ didTimeout: false, timeRemaining: () => 10 }));
  await act(async () => Promise.resolve());
  expect(marketApi.getStockDetail).toHaveBeenCalledWith(
    expect.objectContaining({ period: "30m" }),
    expect.objectContaining({ intent: "prefetch" }),
  );

  fireEvent.click(screen.getByRole("button", { name: "30分" }));

  expect(vi.mocked(marketApi.getStockDetail).mock.calls.filter(([query]) => query.period === "30m")).toHaveLength(1);
  expect(screen.getByTestId("kline-chart")).toHaveTextContent("1d:1");

  await act(async () => pendingThirtyMinute.resolve(detailSnapshotForPeriod("30m")));
  expect(screen.getByTestId("kline-chart")).toHaveTextContent("30m:1");
  await waitFor(() => expect(marketApi.getStockDetailUpdates).toHaveBeenCalledWith(
    expect.objectContaining({ period: "30m" }),
    expect.anything(),
    expect.objectContaining({ signal: expect.any(AbortSignal) }),
  ));
});

test("行情更新后切换到旧周期缓存不会回退顶部报价", async () => {
  vi.useFakeTimers();
  const idleCallbacks: IdleRequestCallback[] = [];
  vi.stubGlobal("requestIdleCallback", vi.fn((callback: IdleRequestCallback) => {
    idleCallbacks.push(callback);
    return idleCallbacks.length;
  }));
  vi.stubGlobal("cancelIdleCallback", vi.fn());
  const oldStock = {
    ...stockDetailFixture,
    latest_price: 1500,
    captured_at: "2026-08-05T10:00:00+08:00",
  };
  vi.mocked(marketApi.getStockDetail).mockImplementation((query) => Promise.resolve(
    detailSnapshot({
      stock: oldStock,
      bars: { ...dailyBarsFixture, period: query.period },
    }),
  ));
  vi.mocked(marketApi.getStockDetailUpdates).mockResolvedValueOnce({
    stock: {
      ...stockDetailFixture,
      latest_price: 1608,
      captured_at: "2026-08-05T10:05:00+08:00",
    },
    bars: null,
    indicators: null,
    versions: {
      quote: "2026-08-05T10:05:00+08:00",
      bar: 1,
      indicator: 1,
      indicator_source_bar: 1,
    },
    status: { bars: "fresh", indicators: "fresh" },
  });

  renderDetail();
  await act(async () => Promise.resolve());
  expect(screen.getByTestId("kline-chart")).toHaveTextContent("1d:1");
  act(() => idleCallbacks.shift()?.({ didTimeout: false, timeRemaining: () => 10 }));
  await act(async () => Promise.resolve());
  expect(marketApi.getStockDetail).toHaveBeenCalledWith(
    expect.objectContaining({ period: "30m" }),
    expect.objectContaining({ intent: "prefetch" }),
  );

  await act(async () => vi.advanceTimersByTimeAsync(60_000));
  expect(within(screen.getByLabelText("核心行情")).getByText("最新价").parentElement)
    .toHaveTextContent("1,608.00");

  fireEvent.click(screen.getByRole("button", { name: "30分" }));

  expect(screen.getByTestId("kline-chart")).toHaveTextContent("30m:1");
  expect(within(screen.getByLabelText("核心行情")).getByText("最新价").parentElement)
    .toHaveTextContent("1,608.00");
});

test("首屏稳定后按日K、30分、15分、5分、60分顺序空闲预取", async () => {
  const idleCallbacks: IdleRequestCallback[] = [];
  vi.stubGlobal("requestIdleCallback", vi.fn((callback: IdleRequestCallback) => {
    idleCallbacks.push(callback);
    return idleCallbacks.length;
  }));
  vi.stubGlobal("cancelIdleCallback", vi.fn());
  vi.mocked(marketApi.getStockDetail).mockImplementation((query) => Promise.resolve(
    detailSnapshotForPeriod(query.period as "1d" | "30m" | "15m" | "5m" | "60m"),
  ));

  renderDetail();
  expect(await screen.findByTestId("kline-chart")).toHaveTextContent("1d:1");

  for (const expectedPeriod of ["30m", "15m", "5m", "60m"]) {
    await waitFor(() => expect(idleCallbacks.length).toBeGreaterThan(0));
    act(() => idleCallbacks.shift()?.({ didTimeout: false, timeRemaining: () => 10 }));
    await waitFor(() => expect(marketApi.getStockDetail).toHaveBeenCalledWith(
      expect.objectContaining({ period: expectedPeriod }),
      expect.objectContaining({ intent: "prefetch" }),
    ));
  }

  expect(vi.mocked(marketApi.getStockDetail).mock.calls.map(([query, options]) => (
    `${options.intent}:${query.period}`
  ))).toEqual([
    "active:1d",
    "prefetch:30m",
    "prefetch:15m",
    "prefetch:5m",
    "prefetch:60m",
  ]);
});

test("切换股票后旧股票的迟到聚合响应不能覆盖新股票", async () => {
  vi.useFakeTimers();
  vi.stubGlobal("requestIdleCallback", vi.fn(() => 1));
  vi.stubGlobal("cancelIdleCallback", vi.fn());
  const oldDetail = deferred<StockDetailSnapshot>();
  const newStock = {
    ...stockDetailFixture,
    market: "SZ" as const,
    code: "000001",
    name: "平安银行",
  };
  vi.mocked(marketApi.getStockDetail).mockImplementation((query) => (
    query.code === "600519"
      ? oldDetail.promise
      : Promise.resolve(detailSnapshot({ stock: newStock }))
  ));
  vi.mocked(marketApi.getStocks).mockResolvedValue({
    total: 1,
    page: 1,
    page_size: 10,
    items: [newStock],
  });

  renderDetail();
  const input = screen.getByRole("combobox", { name: "搜索其他股票" });
  fireEvent.change(input, { target: { value: "平安" } });
  act(() => vi.advanceTimersByTime(220));
  await act(async () => Promise.resolve());
  fireEvent.mouseDown(screen.getByRole("option", { name: /平安银行/ }));
  await act(async () => Promise.resolve());

  expect(screen.getByRole("heading", { name: "平安银行" })).toBeInTheDocument();
  await act(async () => oldDetail.resolve(detailSnapshot()));
  expect(screen.getByRole("heading", { name: "平安银行" })).toBeInTheDocument();
  expect(screen.queryByRole("heading", { name: "贵州茅台" })).not.toBeInTheDocument();
});

test("每 60 秒按版本增量合并行情与 K 线，并在指标滞后时保留旧结果", async () => {
  vi.useFakeTimers();
  vi.stubGlobal("requestIdleCallback", vi.fn(() => 1));
  vi.stubGlobal("cancelIdleCallback", vi.fn());
  vi.mocked(marketApi.getStockDetail).mockResolvedValue(detailSnapshot());
  const appendedBar = {
    ...dailyBarsFixture.items[0],
    bar_time: "2026-08-05T15:00:00+08:00",
    close_price: 1608,
    is_complete: false,
  };
  vi.mocked(marketApi.getStockDetailUpdates).mockResolvedValueOnce({
    stock: { ...stockDetailFixture, latest_price: 1608, captured_at: "2026-08-05T14:31:00+08:00" },
    bars: { replace_all: false, upsert: [appendedBar] },
    indicators: null,
    versions: { quote: "2026-08-05T14:31:00+08:00", bar: 2, indicator: 1, indicator_source_bar: 1 },
    status: { bars: "fresh", indicators: "refreshing" },
  }).mockResolvedValueOnce({
    stock: null,
    bars: { replace_all: false, upsert: [{ ...appendedBar, close_price: 1612 }] },
    indicators: null,
    versions: { quote: "2026-08-05T14:31:00+08:00", bar: 3, indicator: 1, indicator_source_bar: 1 },
    status: { bars: "fresh", indicators: "refreshing" },
  });

  renderDetail();
  await act(async () => Promise.resolve());
  expect(screen.getByTestId("kline-chart")).toHaveTextContent("1d:1:近 3 日金叉");

  act(() => vi.advanceTimersByTime(60_000));
  await act(async () => Promise.resolve());

  expect(screen.getByTestId("kline-chart")).toHaveTextContent("1d:2:近 3 日金叉");
  expect(within(screen.getByLabelText("核心行情")).getByText("最新价").parentElement).toHaveTextContent("1,608.00");
  expect(screen.getAllByText("正在更新")).toHaveLength(6);
  expect(marketApi.getStockDetailUpdates).toHaveBeenLastCalledWith(
    expect.objectContaining({ period: "1d" }),
    expect.objectContaining({ bar: 1, indicator: 1 }),
    expect.objectContaining({ signal: expect.any(AbortSignal) }),
  );

  act(() => vi.advanceTimersByTime(60_000));
  await act(async () => Promise.resolve());

  expect(screen.getByTestId("kline-chart")).toHaveTextContent("1d:2:近 3 日金叉");
  expect(screen.getByLabelText("最新一根 K 线")).toHaveTextContent("收 1,612.00");
  expect(marketApi.getStockDetailUpdates).toHaveBeenLastCalledWith(
    expect.anything(),
    expect.objectContaining({ bar: 2 }),
    expect.anything(),
  );
});

test("增量接口要求 replace_all 时完整替换旧 K 线序列", async () => {
  vi.useFakeTimers();
  vi.stubGlobal("requestIdleCallback", vi.fn(() => 1));
  vi.stubGlobal("cancelIdleCallback", vi.fn());
  vi.mocked(marketApi.getStockDetail).mockResolvedValue(detailSnapshot());
  const replacementBars = [
    { ...dailyBarsFixture.items[0], bar_time: "2026-08-06T15:00:00+08:00" },
    { ...dailyBarsFixture.items[0], bar_time: "2026-08-07T15:00:00+08:00" },
  ];
  vi.mocked(marketApi.getStockDetailUpdates).mockResolvedValueOnce({
    stock: null,
    bars: { replace_all: true, upsert: replacementBars },
    indicators: null,
    versions: { quote: stockDetailFixture.captured_at, bar: 2, indicator: 1, indicator_source_bar: 1 },
    status: { bars: "fresh", indicators: "refreshing" },
  });
  renderDetail();
  await act(async () => Promise.resolve());

  act(() => vi.advanceTimersByTime(60_000));
  await act(async () => Promise.resolve());

  expect(screen.getByTestId("kline-chart")).toHaveTextContent("1d:2");
  expect(screen.getByTestId("kline-chart")).toHaveAttribute(
    "data-first-bar-time",
    "2026-08-06T15:00:00+08:00",
  );
});

test("卸载详情页会取消空闲预取、轮询定时器和在途预取请求", async () => {
  const idleCallbacks: IdleRequestCallback[] = [];
  const cancelIdle = vi.fn();
  const clearIntervalSpy = vi.spyOn(window, "clearInterval");
  vi.stubGlobal("requestIdleCallback", vi.fn((callback: IdleRequestCallback) => {
    idleCallbacks.push(callback);
    return 42;
  }));
  vi.stubGlobal("cancelIdleCallback", cancelIdle);
  vi.mocked(marketApi.getStockDetail).mockResolvedValue(detailSnapshot());

  const firstRender = renderDetail();
  expect(await screen.findByTestId("kline-chart")).toBeInTheDocument();
  firstRender.unmount();

  expect(cancelIdle).toHaveBeenCalledWith(42);
  expect(clearIntervalSpy).toHaveBeenCalled();

  let prefetchSignal: AbortSignal | undefined;
  vi.mocked(marketApi.getStockDetail).mockImplementation((query, options) => {
    if (query.period === "30m") {
      prefetchSignal = options.signal;
      return new Promise<StockDetailSnapshot>(() => undefined);
    }
    return Promise.resolve(detailSnapshot());
  });
  const secondRender = renderDetail();
  expect(await screen.findByTestId("kline-chart")).toBeInTheDocument();
  act(() => idleCallbacks.at(-1)?.({ didTimeout: false, timeRemaining: () => 10 }));
  await act(async () => Promise.resolve());
  secondRender.unmount();

  expect(prefetchSignal?.aborted).toBe(true);
  clearIntervalSpy.mockRestore();
});

test("默认请求最近 60 个交易日的前复权日 K", async () => {
  renderDetail();

  expect(await screen.findByRole("heading", { name: /贵州茅台/ })).toBeInTheDocument();
  expect(marketApi.getStock).toHaveBeenCalledWith(
    "SH",
    "600519",
    expect.objectContaining({ signal: expect.any(AbortSignal) }),
  );
  expect(marketApi.getBars).toHaveBeenCalledWith(
    {
      market: "SH",
      code: "600519",
      period: "1d",
      range: "60d",
      adjustment: "qfq",
    },
    expect.objectContaining({ signal: expect.any(AbortSignal) }),
  );
  expect(screen.getByRole("button", { name: "日K" })).toHaveAttribute("aria-pressed", "true");
});

test("详情页展示 MACD 结果并把日线指标传给 K 线副图", async () => {
  renderDetail();

  expect(await screen.findByText("MACD 指标 · 日K")).toBeInTheDocument();
  expect(screen.getByText("近 3 日金叉")).toBeInTheDocument();
  expect(screen.getByText("零轴线上")).toBeInTheDocument();
  expect(screen.getByText("MACD 交叉")).toBeInTheDocument();
  expect(screen.getByText("近 3 日金叉")).toHaveAttribute(
    "title",
    expect.stringContaining("DIFF 上穿 DEA"),
  );
  expect(screen.getByText("零轴线上")).toHaveAttribute(
    "title",
    expect.stringContaining("DIFF 当前大于 0"),
  );
  expect(screen.queryByText("DIFF 0.18")).not.toBeInTheDocument();
  expect(screen.queryByText("DEA 0.11")).not.toBeInTheDocument();
  expect(screen.queryByText("红绿柱")).not.toBeInTheDocument();
  expect(screen.queryByText(/信号日期/)).not.toBeInTheDocument();
  expect(screen.queryByText(/计算时间/)).not.toBeInTheDocument();
  expect(screen.getByTestId("kline-chart")).toHaveTextContent("近 3 日金叉");
  expect(marketApi.getMacdIndicator).toHaveBeenCalledWith(
    "SH",
    "600519",
    "1d",
    expect.objectContaining({ signal: expect.any(AbortSignal) }),
  );
});

test("详情页根据 DMI 四线计算强趋势标签并提供完整 hover 说明", async () => {
  vi.mocked(marketApi.getDmiIndicator).mockResolvedValue({
    ...dmiIndicatorFixture,
    summary: {
      ...dmiIndicatorFixture.summary,
      pdi: 62.4,
      mdi: 4.6,
      adx: 56.8,
      adxr: 49.2,
    },
    items: [
      {
        ...dmiIndicatorFixture.items[0],
        bar_time: "2026-08-01T15:00:00+08:00",
        pdi: 50.1,
        mdi: 5.2,
        adx: 48.8,
        adxr: 46.1,
      },
      {
        ...dmiIndicatorFixture.items[0],
        bar_time: "2026-08-03T15:00:00+08:00",
        pdi: 56.6,
        mdi: 4.9,
        adx: 52.6,
        adxr: 47.3,
      },
      {
        ...dmiIndicatorFixture.items[1],
        bar_time: "2026-08-04T15:00:00+08:00",
        pdi: 62.4,
        mdi: 4.6,
        adx: 56.8,
        adxr: 49.2,
      },
    ],
  });
  renderDetail();

  expect(await screen.findByText("DMI 指标 · 日K")).toBeInTheDocument();
  const group = screen.getByRole("region", { name: "DMI 标签" });
  expect(within(group).getByText("上涨趋势增强")).toHaveAttribute(
    "title",
    expect.stringContaining("业务含义："),
  );
  expect(within(group).getByText("上涨趋势增强")).toHaveAttribute(
    "title",
    expect.stringContaining("走势提示："),
  );
  expect(within(group).getByText("上涨趋势增强")).toHaveAttribute(
    "title",
    expect.stringContaining("计算规则：PDI > MDI"),
  );
  expect(within(group).getByText("上涨趋势增强")).toHaveAttribute(
    "title",
    expect.stringContaining("ADX ≥ 50"),
  );
  expect(within(group).getByText("上涨趋势增强")).toHaveAttribute(
    "title",
    expect.stringContaining("ADX > ADXR"),
  );
  expect(within(group).getByText("空方动能极弱")).toHaveAttribute(
    "title",
    expect.stringContaining("计算规则：当前 MDI ≤ 5"),
  );
  expect(screen.getByTestId("kline-chart")).toHaveTextContent("ready");
  expect(marketApi.getDmiIndicator).toHaveBeenCalledWith(
    "SH",
    "600519",
    "1d",
    expect.objectContaining({ signal: expect.any(AbortSignal) }),
  );
});

test("DMI 低于 50 时不展示强趋势增强", async () => {
  vi.mocked(marketApi.getDmiIndicator).mockResolvedValue({
    ...dmiIndicatorFixture,
    summary: {
      ...dmiIndicatorFixture.summary,
      pdi: 31.2,
      mdi: 4.6,
      adx: 24.4,
      adxr: 22.8,
    },
    items: [
      {
        ...dmiIndicatorFixture.items[0],
        bar_time: "2026-08-01T15:00:00+08:00",
        pdi: 25.1,
        mdi: 5.2,
        adx: 19.8,
        adxr: 19.1,
      },
      {
        ...dmiIndicatorFixture.items[0],
        bar_time: "2026-08-03T15:00:00+08:00",
        pdi: 28.6,
        mdi: 4.9,
        adx: 21.6,
        adxr: 20.3,
      },
      {
        ...dmiIndicatorFixture.items[1],
        bar_time: "2026-08-04T15:00:00+08:00",
        pdi: 31.2,
        mdi: 4.6,
        adx: 24.4,
        adxr: 22.8,
      },
    ],
  });
  renderDetail();

  const group = await screen.findByRole("region", { name: "DMI 标签" });
  expect(within(group).queryByText("上涨趋势增强")).not.toBeInTheDocument();
  expect(within(group).getByText("空方动能极弱")).toBeInTheDocument();
});

test("DMI 最新一根出现金叉时展示向上转势观察", async () => {
  vi.mocked(marketApi.getDmiIndicator).mockResolvedValue({
    ...dmiIndicatorFixture,
    summary: {
      ...dmiIndicatorFixture.summary,
      pdi: 28.4,
      mdi: 25.1,
      adx: 32.2,
      adxr: 31.7,
    },
    items: [
      {
        ...dmiIndicatorFixture.items[0],
        bar_time: "2026-08-01T15:00:00+08:00",
        pdi: 21.2,
        mdi: 26.4,
        adx: 28.1,
        adxr: 30.2,
      },
      {
        ...dmiIndicatorFixture.items[1],
        bar_time: "2026-08-04T15:00:00+08:00",
        pdi: 28.4,
        mdi: 25.1,
        adx: 32.2,
        adxr: 31.7,
      },
    ],
  });
  renderDetail();

  const group = await screen.findByRole("region", { name: "DMI 标签" });
  expect(within(group).getByText("向上转势观察")).toHaveAttribute(
    "title",
    expect.stringContaining("业务含义：PDI 刚上穿 MDI"),
  );
  expect(within(group).getByText("向上转势观察")).toHaveAttribute(
    "title",
    expect.stringContaining("走势提示：多方开始接管方向"),
  );
  expect(within(group).getByText("向上转势观察")).toHaveAttribute(
    "title",
    expect.stringContaining("计算规则：当前 PDI > MDI，且上一根 PDI ≤ MDI"),
  );
});

test("DMI 最新一根出现死叉时展示向下转势观察", async () => {
  vi.mocked(marketApi.getDmiIndicator).mockResolvedValue({
    ...dmiIndicatorFixture,
    summary: {
      ...dmiIndicatorFixture.summary,
      pdi: 23.6,
      mdi: 29.2,
      adx: 33.4,
      adxr: 31.9,
    },
    items: [
      {
        ...dmiIndicatorFixture.items[0],
        bar_time: "2026-08-01T15:00:00+08:00",
        pdi: 30.5,
        mdi: 24.3,
        adx: 29.6,
        adxr: 28.8,
      },
      {
        ...dmiIndicatorFixture.items[1],
        bar_time: "2026-08-04T15:00:00+08:00",
        pdi: 23.6,
        mdi: 29.2,
        adx: 33.4,
        adxr: 31.9,
      },
    ],
  });
  renderDetail();

  const group = await screen.findByRole("region", { name: "DMI 标签" });
  expect(within(group).getByText("向下转势观察")).toHaveAttribute(
    "title",
    expect.stringContaining("计算规则：当前 MDI > PDI，且上一根 MDI ≤ PDI"),
  );
});

test("DMI 当前上涨极端时提示单边极强", async () => {
  vi.mocked(marketApi.getDmiIndicator).mockResolvedValue({
    ...dmiIndicatorFixture,
    summary: {
      ...dmiIndicatorFixture.summary,
      pdi: 82.4,
      mdi: 8.6,
      adx: 72.3,
      adxr: 64.8,
    },
    items: [
      {
        ...dmiIndicatorFixture.items[0],
        bar_time: "2026-08-01T15:00:00+08:00",
        pdi: 70.2,
        mdi: 12.1,
        adx: 66.8,
        adxr: 58.2,
      },
      {
        ...dmiIndicatorFixture.items[0],
        bar_time: "2026-08-03T15:00:00+08:00",
        pdi: 76.5,
        mdi: 9.8,
        adx: 69.5,
        adxr: 61.4,
      },
      {
        ...dmiIndicatorFixture.items[1],
        bar_time: "2026-08-04T15:00:00+08:00",
        pdi: 82.4,
        mdi: 8.6,
        adx: 72.3,
        adxr: 64.8,
      },
    ],
  });
  renderDetail();

  const group = await screen.findByRole("region", { name: "DMI 标签" });
  expect(within(group).getByText("上涨单边极强")).toHaveAttribute(
    "title",
    expect.stringContaining("当前 ADX ≥ 70"),
  );
  expect(within(group).getByText("上涨单边极强")).toHaveAttribute(
    "title",
    expect.stringContaining("MDI ≤ 10"),
  );
  expect(within(group).queryByText("上涨趋势衰减")).not.toBeInTheDocument();
});

test("DMI 当前下跌极端时提示单边极强", async () => {
  vi.mocked(marketApi.getDmiIndicator).mockResolvedValue({
    ...dmiIndicatorFixture,
    summary: {
      ...dmiIndicatorFixture.summary,
      pdi: 7.4,
      mdi: 80.8,
      adx: 73.1,
      adxr: 63.6,
    },
    items: [
      {
        ...dmiIndicatorFixture.items[0],
        bar_time: "2026-08-01T15:00:00+08:00",
        pdi: 11.6,
        mdi: 70.5,
        adx: 68.2,
        adxr: 59.1,
      },
      {
        ...dmiIndicatorFixture.items[0],
        bar_time: "2026-08-03T15:00:00+08:00",
        pdi: 9.5,
        mdi: 75.7,
        adx: 70.6,
        adxr: 61.8,
      },
      {
        ...dmiIndicatorFixture.items[1],
        bar_time: "2026-08-04T15:00:00+08:00",
        pdi: 7.4,
        mdi: 80.8,
        adx: 73.1,
        adxr: 63.6,
      },
    ],
  });
  renderDetail();

  const group = await screen.findByRole("region", { name: "DMI 标签" });
  expect(within(group).getByText("下跌单边极强")).toHaveAttribute(
    "title",
    expect.stringContaining("当前 ADX ≥ 70"),
  );
  expect(within(group).getByText("下跌单边极强")).toHaveAttribute(
    "title",
    expect.stringContaining("PDI ≤ 10"),
  );
  expect(within(group).queryByText("下跌趋势衰减")).not.toBeInTheDocument();
});

test("DMI 与 PSY 同时极弱下行减弱时展示超跌反弹观察但不再展示趋势衰减", async () => {
  vi.mocked(marketApi.getPsyIndicator).mockResolvedValue({
    ...psyIndicatorFixture,
    summary: {
      ...psyIndicatorFixture.summary,
      zone: "below_25",
      signal_type: "below_25",
      recent_signal_label: "今日PSY≤25",
    },
  });
  vi.mocked(marketApi.getDmiIndicator).mockResolvedValue({
    ...dmiIndicatorFixture,
    summary: {
      ...dmiIndicatorFixture.summary,
      pdi: 4.2,
      mdi: 28.1,
      adx: 21.3,
      adxr: 24.8,
    },
    items: [
      {
        ...dmiIndicatorFixture.items[0],
        bar_time: "2026-08-01T15:00:00+08:00",
        pdi: 5.1,
        mdi: 33.8,
        adx: 27.4,
        adxr: 25.2,
      },
      {
        ...dmiIndicatorFixture.items[0],
        bar_time: "2026-08-03T15:00:00+08:00",
        pdi: 4.8,
        mdi: 30.6,
        adx: 24.6,
        adxr: 25.1,
      },
      {
        ...dmiIndicatorFixture.items[1],
        bar_time: "2026-08-04T15:00:00+08:00",
        pdi: 4.2,
        mdi: 28.1,
        adx: 21.3,
        adxr: 24.8,
      },
    ],
  });

  renderDetail();

  const group = await screen.findByRole("region", { name: "DMI 标签" });
  expect(within(group).getByText("多方动能极弱")).toBeInTheDocument();
  expect(within(group).queryByText("下跌趋势衰减")).not.toBeInTheDocument();
  expect(within(group).getByText("超跌反弹观察")).toHaveAttribute(
    "title",
    expect.stringContaining("PSY ≤ 25"),
  );
});

test("详情页加载两类布林指标，主图可互斥切换且右侧分别展示标签", async () => {
  vi.mocked(marketApi.getBollIndicator).mockResolvedValue({
    ...bollIndicatorFixture,
    tags: [
      { tag_type: "lower_reclaim", tag_time: "2026-07-30T15:00:00+08:00", is_intraday: false, recent_days: 3, quality: "ok" },
      { tag_type: "walk_upper", tag_time: "2026-08-02T15:00:00+08:00", is_intraday: false, recent_days: 2, quality: "ok" },
      { tag_type: "upward_expansion", tag_time: "2026-08-03T15:00:00+08:00", is_intraday: false, recent_days: 1, quality: "ok" },
      { tag_type: "upper_breakout", tag_time: "2026-08-04T15:00:00+08:00", is_intraday: false, recent_days: 0, quality: "ok" },
    ],
  });
  vi.mocked(marketApi.getBbiBollIndicator).mockResolvedValue({
    ...bbiBollIndicatorFixture,
    tags: [
      ...bbiBollIndicatorFixture.tags,
      { tag_type: "low_squeeze", tag_time: "2026-08-04T15:00:00+08:00", is_intraday: false, recent_days: 0, quality: "ok" },
      { tag_type: "walk_upper", tag_time: "2026-08-04T15:00:00+08:00", is_intraday: false, recent_days: 0, quality: "ok" },
    ],
  });
  renderDetail();

  expect(await screen.findByText("BOLL 指标 · 日K")).toBeInTheDocument();
  expect(screen.getByText("BBIBOLL 指标 · 日K")).toBeInTheDocument();
  expect(screen.getByText("MACD 指标 · 日K")).toBeInTheDocument();
  expect(screen.getByText("KDJ 指标 · 日K")).toBeInTheDocument();
  expect(
    within(screen.getByLabelText("技术指标结果"))
      .getAllByRole("heading", { level: 2 })
      .map((heading) => heading.textContent),
  ).toEqual([
    "MACD 指标 · 日K",
    "KDJ 指标 · 日K",
    "BOLL 指标 · 日K",
    "BBIBOLL 指标 · 日K",
    "PSY 指标 · 日K",
    "DMI 指标 · 日K",
  ]);
  expect(screen.queryAllByText(/^INDICATOR \/ /)).toHaveLength(0);
  expect(screen.getByRole("button", { name: "显示 BOLL" })).toHaveAttribute("aria-pressed", "true");
  const bollLegend = screen.getByRole("group", { name: "BOLL 三轨图例" });
  expect(bollLegend).toHaveTextContent("上轨");
  expect(bollLegend).toHaveTextContent("中轨");
  expect(bollLegend).toHaveTextContent("下轨");
  expect(screen.getByTestId("kline-chart")).toHaveTextContent("boll:above_upper:bullish");
  const bollGroup = screen.getByRole("group", { name: "BOLL 标签" });
  expect(bollGroup).toHaveTextContent("上轨突破");
  expect(within(bollGroup).getByText("上轨突破")).toHaveClass("is-golden");
  expect(within(bollGroup).getByText("上轨突破")).toHaveAttribute(
    "title",
    expect.stringContaining("收盘价突破上轨"),
  );
  expect(within(bollGroup).getByText("收盘价在上轨外")).toHaveClass("is-neutral");
  expect(within(bollGroup).getAllByText("向上扩张")).toHaveLength(1);
  expect(within(bollGroup).getAllByText("沿上轨运行")).toHaveLength(1);
  expect(within(bollGroup).getByText("沿上轨运行").closest(".indicator-event-tag")).not.toBeNull();
  expect(bollGroup).toHaveTextContent("已确认");
  expect(bollGroup).not.toHaveTextContent("收回下轨内");
  expect(bollGroup.querySelectorAll(".indicator-event-tag")).toHaveLength(3);
  const bbiBollGroup = screen.getByRole("group", { name: "BBIBOLL 标签" });
  expect(bbiBollGroup).toHaveTextContent("收口中轨上阳线");
  expect(within(bbiBollGroup).getByText("BBI 中轨向上")).toHaveClass("is-golden");
  expect(within(bbiBollGroup).getByText("BBI 中轨向上")).toHaveAttribute(
    "title",
    expect.stringContaining("BBI 中轨连续抬高"),
  );
  expect(within(bbiBollGroup).getByText("多头结构")).toHaveClass("is-golden");
  expect(within(bbiBollGroup).getAllByText("低波动收口")).toHaveLength(1);
  expect(within(bbiBollGroup).getAllByText("沿上轨运行")).toHaveLength(1);

  fireEvent.click(screen.getByRole("button", { name: "显示 BBIBOLL" }));
  expect(screen.getByRole("group", { name: "BBIBOLL 三轨图例" })).toBeInTheDocument();
  expect(screen.queryByRole("group", { name: "BOLL 三轨图例" })).not.toBeInTheDocument();
  expect(screen.getByTestId("kline-chart")).toHaveTextContent("bbiboll:above_upper:bullish");
  fireEvent.click(screen.getByRole("button", { name: "关闭布林线" }));
  expect(screen.queryByRole("group", { name: /三轨图例/ })).not.toBeInTheDocument();
  expect(screen.getByTestId("kline-chart")).toHaveTextContent("none:above_upper:bullish");
  expect(marketApi.getBollIndicator).toHaveBeenCalledWith("SH", "600519", "1d", expect.any(Object));
  expect(marketApi.getBbiBollIndicator).toHaveBeenCalledWith("SH", "600519", "1d", expect.any(Object));
});

test("BOLL 与 BBIBOLL 明确看跌标签使用绿色，矛盾状态保持灰色", async () => {
  vi.mocked(marketApi.getBollIndicator).mockResolvedValue({
    ...bollIndicatorFixture,
    summary: { ...bollIndicatorFixture.summary, volatility: "downward_expansion", run_state: "lower" },
    tags: [{ tag_type: "lower_breakdown", tag_time: "2026-08-04T15:00:00+08:00", is_intraday: false, recent_days: 0, quality: "ok" }],
  });
  vi.mocked(marketApi.getBbiBollIndicator).mockResolvedValue({
    ...bbiBollIndicatorFixture,
    summary: { ...bbiBollIndicatorFixture.summary, middle_direction: "falling", structure: "rising_below", run_state: "lower" },
    tags: [{ tag_type: "squeeze_bearish_below", tag_time: "2026-08-04T15:00:00+08:00", is_intraday: false, recent_days: 0, quality: "ok" }],
  });
  renderDetail();

  const bollGroup = await screen.findByRole("group", { name: "BOLL 标签" });
  expect(within(bollGroup).getByText("向下扩张")).toHaveClass("is-death");
  expect(within(bollGroup).getByText("沿下轨运行")).toHaveClass("is-death");
  expect(within(bollGroup).getByText("下轨跌破")).toHaveClass("is-death");

  const bbiBollGroup = screen.getByRole("group", { name: "BBIBOLL 标签" });
  expect(within(bbiBollGroup).getByText("BBI 中轨向下")).toHaveClass("is-death");
  expect(within(bbiBollGroup).getByText("中轨向上但价在中轨下")).toHaveClass("is-neutral");
  expect(within(bbiBollGroup).getByText("收口中轨下阴线")).toHaveClass("is-death");
});

test("5 日内 KDJ 先金叉且 MACD 随后金叉时展示关键提示", async () => {
  vi.mocked(marketApi.getMacdIndicator).mockResolvedValue({
    ...macdIndicatorFixture,
    summary: {
      ...macdIndicatorFixture.summary,
      signal_type: "golden_cross",
      signal_date: "2026-08-04",
      recent_signal_days: 1,
      recent_signal_label: "近 3 日金叉",
    },
  });
  vi.mocked(marketApi.getKdjIndicator).mockResolvedValue({
    ...kdjIndicatorFixture,
    summary: {
      ...kdjIndicatorFixture.summary,
      signal_type: "golden_cross",
      signal_time: "2026-08-02T15:00:00+08:00",
      recent_signal_days: 3,
      recent_signal_label: "近 5 日金叉",
    },
  });

  renderDetail();

  const insight = await screen.findByLabelText("关键提示");
  expect(insight).toHaveTextContent("关键提示");
  expect(insight).toHaveTextContent("MACD+KDJ 双金叉");
  expect(insight).toHaveTextContent("5 日内 KDJ 先金叉，MACD 随后金叉");
});

test("KDJ 晚于 MACD 金叉时不展示双金叉关键提示", async () => {
  vi.mocked(marketApi.getMacdIndicator).mockResolvedValue({
    ...macdIndicatorFixture,
    summary: {
      ...macdIndicatorFixture.summary,
      signal_type: "golden_cross",
      signal_date: "2026-08-02",
      recent_signal_days: 3,
    },
  });
  vi.mocked(marketApi.getKdjIndicator).mockResolvedValue({
    ...kdjIndicatorFixture,
    summary: {
      ...kdjIndicatorFixture.summary,
      signal_type: "golden_cross",
      signal_time: "2026-08-04T15:00:00+08:00",
      recent_signal_days: 1,
    },
  });

  renderDetail();

  expect(await screen.findByText("KDJ 指标 · 日K")).toBeInTheDocument();
  expect(screen.queryByLabelText("关键提示")).not.toBeInTheDocument();
});

test("详情页用紧凑交互样式展示 KDJ 标签和信号时间", async () => {
  renderDetail();

  expect(await screen.findByText("KDJ 指标 · 日K")).toBeInTheDocument();
  expect(screen.getByText("KDJ 标签")).toBeInTheDocument();
  expect(screen.queryByText("KDJ 交叉")).not.toBeInTheDocument();
  expect(screen.queryByText("KDJ 区域")).not.toBeInTheDocument();
  expect(screen.queryByText("K 18.20")).not.toBeInTheDocument();
  expect(screen.queryByText("D 17.10")).not.toBeInTheDocument();
  expect(screen.queryByText("J 20.40")).not.toBeInTheDocument();
  expect(screen.getByText("超卖区")).toBeInTheDocument();
  expect(screen.getByText("超卖区")).toHaveAttribute(
    "title",
    expect.stringContaining("K、D 当前低于 20"),
  );
  expect(screen.getByText("低位")).toBeInTheDocument();
  expect(screen.getAllByText("盘中动态").length).toBeGreaterThanOrEqual(1);
  expect(screen.getAllByText("2026-08-04 10:26:00").length).toBeGreaterThanOrEqual(1);
  expect(screen.getByTestId("kline-chart")).toHaveTextContent("盘中金叉");
  expect(screen.getByText("技术指标仅用于辅助分析，不构成投资建议。")).toBeInTheDocument();
  expect(marketApi.getKdjIndicator).toHaveBeenCalledWith(
    "SH",
    "600519",
    "1d",
    expect.objectContaining({ signal: expect.any(AbortSignal) }),
  );
});

test("详情页右侧展示 PSY 四类标签的数值口径", async () => {
  renderDetail();

  expect(await screen.findByText("PSY 指标 · 日K")).toBeInTheDocument();
  const region = screen.getByLabelText("PSY 标签");
  expect(within(region).getByText("PSY ≥ 75 短期偏热")).toBeInTheDocument();
  expect(within(region).getByText("PSY ≥ 75 短期偏热")).toHaveClass("is-death");
  expect(within(region).getByText("PSY ≥ 75 短期偏热")).toHaveAttribute(
    "title",
    expect.stringContaining("PSY ≥ 75"),
  );
  expect(region).not.toHaveTextContent("PSY 上穿 50 情绪转强");
  expect(region).not.toHaveTextContent("高位");
  expect(region).not.toHaveTextContent("低位");
  expect(marketApi.getPsyIndicator).toHaveBeenCalledWith(
    "SH",
    "600519",
    "1d",
    expect.objectContaining({ signal: expect.any(AbortSignal) }),
  );
});

test("KDJ 近期中位交叉隐藏中位但保留当前状态", async () => {
  vi.mocked(marketApi.getKdjIndicator).mockResolvedValue({
    ...kdjIndicatorFixture,
    summary: {
      ...kdjIndicatorFixture.summary,
      signal_zone: "middle",
      recent_signal_days: 4,
    },
  });

  renderDetail();

  const group = await screen.findByLabelText("KDJ 标签");
  expect(within(group).getByText("盘中金叉")).toBeInTheDocument();
  expect(within(group).queryByText("中位")).not.toBeInTheDocument();
  expect(within(group).getByText("超卖区")).toBeInTheDocument();
});

test("KDJ J 值大于 100 时展示短期偏热标签", async () => {
  vi.mocked(marketApi.getKdjIndicator).mockResolvedValue({
    ...kdjIndicatorFixture,
    summary: {
      ...kdjIndicatorFixture.summary,
      current_zone: "neutral",
      j_value: 108.6,
    },
  });

  renderDetail();

  expect(await screen.findByText("KDJ 指标 · 日K")).toBeInTheDocument();
  const region = screen.getByLabelText("KDJ 标签");
  expect(within(region).queryByText("普通区")).not.toBeInTheDocument();
  expect(within(region).getByText("J>100 短期偏热")).toBeInTheDocument();
  expect(screen.queryByText("短期动能极端")).not.toBeInTheDocument();
});

test("KDJ J 值小于 0 时展示短期偏冷标签", async () => {
  vi.mocked(marketApi.getKdjIndicator).mockResolvedValue({
    ...kdjIndicatorFixture,
    summary: {
      ...kdjIndicatorFixture.summary,
      current_zone: "neutral",
      j_value: -3.2,
    },
  });

  renderDetail();

  expect(await screen.findByText("KDJ 指标 · 日K")).toBeInTheDocument();
  const region = screen.getByLabelText("KDJ 标签");
  expect(within(region).queryByText("普通区")).not.toBeInTheDocument();
  expect(within(region).getByText("J<0 短期偏冷")).toBeInTheDocument();
  expect(screen.queryByText("短期动能极端")).not.toBeInTheDocument();
});

test("KDJ 信号状态跟随交叉柱，不被后续动态柱误标为盘中信号", async () => {
  vi.mocked(marketApi.getKdjIndicator).mockResolvedValue({
    ...kdjIndicatorFixture,
    summary: {
      ...kdjIndicatorFixture.summary,
      signal_time: "2026-08-01T15:00:00+08:00",
      recent_signal_label: "近 3 日金叉",
      is_intraday: true,
    },
    items: [
      {
        ...kdjIndicatorFixture.items[0],
        signal_type: "golden_cross",
        signal_zone: "low",
      },
      {
        ...kdjIndicatorFixture.items[1],
        signal_type: "none",
        signal_zone: "unknown",
      },
    ],
  });

  renderDetail();

  expect(await screen.findByText("KDJ 指标 · 日K")).toBeInTheDocument();
  expect(screen.getByText("已确认")).toBeInTheDocument();
});

test("KDJ 没有交叉时不会误显示为已确认信号", async () => {
  vi.mocked(marketApi.getKdjIndicator).mockResolvedValue({
    ...kdjIndicatorFixture,
    summary: {
      ...kdjIndicatorFixture.summary,
      signal_type: "none",
      signal_time: null,
      signal_zone: "unknown",
      recent_signal_days: null,
      recent_signal_label: "暂无",
    },
    items: kdjIndicatorFixture.items.map((item) => ({
      ...item,
      signal_type: "none",
      signal_zone: "unknown",
    })),
  });

  renderDetail();

  expect(await screen.findByText("KDJ 指标 · 日K")).toBeInTheDocument();
  expect(screen.getByText("近 5 日暂无交叉")).toBeInTheDocument();
  expect(screen.queryByText("暂无信号")).not.toBeInTheDocument();
  expect(screen.queryByText("已确认")).not.toBeInTheDocument();
});

test("切换到 30 分钟会同步请求 K 线、MACD、KDJ 与 PSY", async () => {
  vi.mocked(marketApi.getBars).mockResolvedValueOnce(dailyBarsFixture).mockResolvedValueOnce({
    ...dailyBarsFixture,
    period: "30m",
  });
  vi.mocked(marketApi.getMacdIndicator)
    .mockResolvedValueOnce(macdIndicatorFixture)
    .mockResolvedValueOnce({ ...macdIndicatorFixture, period: "30m" });
  vi.mocked(marketApi.getKdjIndicator)
    .mockResolvedValueOnce(kdjIndicatorFixture)
    .mockResolvedValueOnce({ ...kdjIndicatorFixture, period: "30m" });
  vi.mocked(marketApi.getPsyIndicator)
    .mockResolvedValueOnce(psyIndicatorFixture)
    .mockResolvedValueOnce({ ...psyIndicatorFixture, period: "30m" });
  renderDetail();

  fireEvent.click(await screen.findByRole("button", { name: "30分" }));

  await waitFor(() => expect(marketApi.getKdjIndicator).toHaveBeenLastCalledWith(
    "SH",
    "600519",
    "30m",
    expect.objectContaining({ signal: expect.any(AbortSignal) }),
  ));
  expect(await screen.findByText("KDJ 指标 · 30分")).toBeInTheDocument();
  expect(await screen.findByText("PSY 指标 · 30分")).toBeInTheDocument();
  expect(marketApi.getPsyIndicator).toHaveBeenLastCalledWith(
    "SH",
    "600519",
    "30m",
    expect.objectContaining({ signal: expect.any(AbortSignal) }),
  );
  expect(screen.getByTestId("kline-chart")).toHaveTextContent("30m");
});

test("30 分钟每 60 秒只请求一次详情增量接口", async () => {
  vi.useFakeTimers();
  vi.mocked(marketApi.getSummary).mockResolvedValue({ ...summaryFixture, market_status: "open" });
  vi.mocked(marketApi.getBars).mockResolvedValue({ ...dailyBarsFixture, period: "30m" });
  vi.mocked(marketApi.getMacdIndicator).mockResolvedValue({ ...macdIndicatorFixture, period: "30m" });
  vi.mocked(marketApi.getKdjIndicator).mockResolvedValue({ ...kdjIndicatorFixture, period: "30m" });
  vi.mocked(marketApi.getPsyIndicator).mockResolvedValue({ ...psyIndicatorFixture, period: "30m" });
  vi.mocked(marketApi.getBollIndicator).mockResolvedValue({ ...bollIndicatorFixture, period: "30m" });
  vi.mocked(marketApi.getBbiBollIndicator).mockResolvedValue({ ...bbiBollIndicatorFixture, period: "30m" });
  renderDetail();
  fireEvent.click(screen.getByRole("button", { name: "30分" }));
  await act(async () => Promise.resolve());

  const updatesBefore = vi.mocked(marketApi.getStockDetailUpdates).mock.calls.length;
  await act(async () => vi.advanceTimersByTimeAsync(60_000));

  expect(marketApi.getStockDetailUpdates).toHaveBeenCalledTimes(updatesBefore + 1);
  expect(marketApi.getStockDetailUpdates).toHaveBeenLastCalledWith(
    expect.objectContaining({ period: "30m" }),
    expect.anything(),
    expect.objectContaining({ signal: expect.any(AbortSignal) }),
  );
  expect(screen.queryByText("正在计算 KDJ…")).not.toBeInTheDocument();
});

test("详情增量刷新失败时保留上次成功的 KDJ 结果", async () => {
  vi.useFakeTimers();
  vi.mocked(marketApi.getSummary).mockResolvedValue({ ...summaryFixture, market_status: "open" });
  vi.mocked(marketApi.getStockDetailUpdates).mockRejectedValueOnce(new Error("指标临时失败"));
  renderDetail();
  await act(async () => Promise.resolve());
  expect(screen.getByText("KDJ 标签")).toBeInTheDocument();
  expect(screen.getByText("盘中金叉")).toBeInTheDocument();

  await act(async () => vi.advanceTimersByTimeAsync(60_000));

  expect(screen.getByText("盘中金叉")).toBeInTheDocument();
  expect(screen.getByText(/自动刷新失败/)).toBeInTheDocument();
});

test("详情顶部用最新日K补齐今日开盘最高最低", async () => {
  vi.mocked(marketApi.getStock).mockResolvedValue({
    ...stockDetailFixture,
    open_price: null,
    high_price: null,
    low_price: null,
  });
  vi.mocked(marketApi.getBars).mockResolvedValue({
    ...dailyBarsFixture,
    items: [{
      ...dailyBarsFixture.items[0],
      open_price: 41.02,
      high_price: 42.09,
      low_price: 40.2,
      close_price: 42.09,
    }],
  });

  renderDetail();

  await waitFor(() => {
    const quoteGrid = screen.getByLabelText("核心行情");
    expect(within(quoteGrid).getByText("今日开盘").parentElement).toHaveTextContent("41.02");
    expect(within(quoteGrid).getByText("今日最高").parentElement).toHaveTextContent("42.09");
    expect(within(quoteGrid).getByText("今日最低").parentElement).toHaveTextContent("40.20");
    expect(screen.getByTestId("kline-chart")).toHaveTextContent("1d:1");
  });
});

test("普通金叉与多个背离状态分区展示", async () => {
  renderDetail();

  expect(await screen.findByText("MACD 交叉")).toBeInTheDocument();
  expect(screen.getByText("近 3 日金叉")).toBeInTheDocument();
  expect(screen.getByText("MACD 背离")).toBeInTheDocument();
  expect(screen.getByText("底背离形成中")).toHaveClass("is-bullish-forming");
  expect(screen.getByText("顶背离已确认")).toHaveClass("is-bearish-confirmed");
  expect(screen.getByText("已出现金叉")).toBeInTheDocument();
});

test("右侧事件只提示近 5 个交易日且完整背离历史仍传给图表", async () => {
  vi.mocked(marketApi.getMacdIndicator).mockResolvedValue({
    ...macdIndicatorFixture,
    summary: {
      ...macdIndicatorFixture.summary,
      recent_signal_days: 5,
      recent_signal_label: "2026-07-28 金叉",
    },
    divergences: [
      { ...macdIndicatorFixture.divergences[0], recent_days: 4 },
      { ...macdIndicatorFixture.divergences[1], recent_days: 5 },
    ],
  });
  vi.mocked(marketApi.getKdjIndicator).mockResolvedValue({
    ...kdjIndicatorFixture,
    summary: {
      ...kdjIndicatorFixture.summary,
      recent_signal_days: 5,
      recent_signal_label: "2026-07-28 金叉",
      signal_zone: "middle",
    },
  });
  vi.mocked(marketApi.getBollIndicator).mockResolvedValue({
    ...bollIndicatorFixture,
    tags: [
      { ...bollIndicatorFixture.tags[0], recent_days: 4 },
      {
        ...bollIndicatorFixture.tags[1],
        tag_type: "lower_breakdown",
        recent_days: 5,
      },
    ],
  });
  vi.mocked(marketApi.getBbiBollIndicator).mockResolvedValue({
    ...bbiBollIndicatorFixture,
    tags: [
      { ...bbiBollIndicatorFixture.tags[0], recent_days: 4 },
      {
        ...bbiBollIndicatorFixture.tags[0],
        tag_type: "squeeze_bearish_below",
        recent_days: null,
      },
    ],
  });

  renderDetail();

  expect(await screen.findAllByText("近 5 日暂无交叉")).toHaveLength(2);
  expect(screen.queryByText("2026-07-28 金叉")).not.toBeInTheDocument();
  expect(screen.getByText("底背离形成中")).toBeInTheDocument();
  expect(screen.queryByText("顶背离已确认")).not.toBeInTheDocument();
  expect(screen.getByTestId("kline-chart")).toHaveAttribute(
    "data-macd-divergence-count",
    "2",
  );
  expect(screen.queryByText("下轨跌破")).not.toBeInTheDocument();
  expect(screen.queryByText("收口中轨下阴线")).not.toBeInTheDocument();
  expect(screen.queryByText("中位")).not.toBeInTheDocument();
  expect(screen.queryByText("2026-08-04 10:26:00")).not.toBeInTheDocument();
});

test("非日K周期只展示普通交叉", async () => {
  vi.mocked(marketApi.getStockDetail).mockImplementation((query) => {
    const snapshot = query.period === "5m" ? detailSnapshotForPeriod("5m") : detailSnapshot();
    return Promise.resolve(query.period === "5m" ? {
      ...snapshot,
      indicators: {
        ...snapshot.indicators,
        macd: {
          ...snapshot.indicators.macd!,
          summary: { ...snapshot.indicators.macd!.summary, recent_signal_label: "5分金叉" },
        },
      },
    } : snapshot);
  });
  renderDetail();
  fireEvent.click(await screen.findByRole("button", { name: "5分" }));

  expect(await screen.findByText("5分金叉")).toBeInTheDocument();
  expect(screen.getByText("MACD 交叉")).toBeInTheDocument();
  expect(screen.queryByText("MACD 背离")).not.toBeInTheDocument();
});

test("切换 K 线周期后请求并展示同周期 MACD", async () => {
  vi.mocked(marketApi.getBars)
    .mockResolvedValueOnce(dailyBarsFixture)
    .mockResolvedValueOnce({ ...dailyBarsFixture, period: "5m", items: dailyBarsFixture.items });
  vi.mocked(marketApi.getMacdIndicator)
    .mockResolvedValueOnce(macdIndicatorFixture)
    .mockResolvedValueOnce({
      ...macdIndicatorFixture,
      period: "5m",
      summary: { ...macdIndicatorFixture.summary, recent_signal_label: "5分金叉" },
    });

  renderDetail();
  expect(await screen.findByTestId("kline-chart")).toHaveTextContent("1d:1:近 3 日金叉");

  fireEvent.click(screen.getByRole("button", { name: "5分" }));

  await waitFor(() => expect(marketApi.getMacdIndicator).toHaveBeenLastCalledWith(
    "SH",
    "600519",
    "5m",
    expect.objectContaining({ signal: expect.any(AbortSignal) }),
  ));
  expect(await screen.findByTestId("kline-chart")).toHaveTextContent("5m:1:5分金叉");
  expect(screen.getByText("MACD 指标 · 5分")).toBeInTheDocument();
});

test("新周期聚合未完成前不会把旧 MACD 与新 K 线混用", async () => {
  const pendingFiveMinute = deferred<StockDetailSnapshot>();
  vi.stubGlobal("requestIdleCallback", vi.fn(() => 1));
  vi.stubGlobal("cancelIdleCallback", vi.fn());
  vi.mocked(marketApi.getStockDetail).mockImplementation((query) => (
    query.period === "5m" ? pendingFiveMinute.promise : Promise.resolve(detailSnapshot())
  ));

  renderDetail();
  expect(await screen.findByTestId("kline-chart")).toHaveTextContent("1d:1:近 3 日金叉");

  fireEvent.click(screen.getByRole("button", { name: "5分" }));
  expect(screen.getByTestId("kline-chart")).toHaveTextContent("1d:1:近 3 日金叉");
  expect(screen.getByText("MACD 指标 · 日K")).toBeInTheDocument();

  const fiveMinute = detailSnapshotForPeriod("5m");
  await act(async () => pendingFiveMinute.resolve({
    ...fiveMinute,
    indicators: {
      ...fiveMinute.indicators,
      macd: {
        ...fiveMinute.indicators.macd!,
        summary: { ...fiveMinute.indicators.macd!.summary, recent_signal_label: "5分金叉" },
      },
    },
  }));
  expect(screen.getByTestId("kline-chart")).toHaveTextContent("5m:1:5分金叉");
});

test("今日按钮请求当天原生一分钟 K 并解释颗粒度", async () => {
  vi.mocked(marketApi.getBars)
    .mockResolvedValueOnce(dailyBarsFixture)
    .mockResolvedValueOnce(todayBarsFixture);
  renderDetail();

  fireEvent.click(await screen.findByRole("button", { name: "今日" }));
  await waitFor(() =>
    expect(marketApi.getBars).toHaveBeenLastCalledWith(
      expect.objectContaining({ period: "1m", range: "today", adjustment: "none" }),
      expect.objectContaining({ signal: expect.any(AbortSignal) }),
    ),
  );
  expect(screen.getByText("一分钟一根")).toBeInTheDocument();
});

test("较早周期响应不会覆盖较新的周期数据", async () => {
  let resolveDaily: ((value: typeof dailyBarsFixture) => void) | undefined;
  vi.mocked(marketApi.getBars)
    .mockReturnValueOnce(new Promise((resolve) => { resolveDaily = resolve; }))
    .mockResolvedValueOnce(todayBarsFixture);
  renderDetail();

  fireEvent.click(screen.getByRole("button", { name: "今日" }));
  expect(await screen.findByTestId("kline-chart")).toHaveTextContent("1m:1");
  await act(async () => resolveDaily?.(dailyBarsFixture));
  await waitFor(() => expect(screen.getByTestId("kline-chart")).toHaveTextContent("1m:1"));
});

test("换周期时不把旧图表误标为新周期", async () => {
  let resolveToday: ((value: typeof todayBarsFixture) => void) | undefined;
  vi.mocked(marketApi.getBars)
    .mockResolvedValueOnce(dailyBarsFixture)
    .mockReturnValueOnce(new Promise((resolve) => { resolveToday = resolve; }));
  renderDetail();
  expect(await screen.findByTestId("kline-chart")).toHaveTextContent("1d:1");

  fireEvent.click(screen.getByRole("button", { name: "今日" }));
  expect(screen.getByTestId("kline-chart")).toHaveTextContent("1d:1");
  expect(screen.getByText("正在刷新 K 线…")).toBeInTheDocument();
  await act(async () => resolveToday?.(todayBarsFixture));
  expect(await screen.findByTestId("kline-chart")).toHaveTextContent("1m:1");
});

test("切回已加载周期时立即展示缓存且不重复请求", async () => {
  const fiveMinuteBars = { ...dailyBarsFixture, period: "5m" as const };
  const fiveMinuteMacd = {
    ...macdIndicatorFixture,
    period: "5m" as const,
    summary: { ...macdIndicatorFixture.summary, recent_signal_label: "5分金叉" },
  };
  vi.mocked(marketApi.getBars)
    .mockResolvedValueOnce(dailyBarsFixture)
    .mockResolvedValueOnce(fiveMinuteBars);
  vi.mocked(marketApi.getMacdIndicator)
    .mockResolvedValueOnce(macdIndicatorFixture)
    .mockResolvedValueOnce(fiveMinuteMacd);
  renderDetail();
  expect(await screen.findByTestId("kline-chart")).toHaveTextContent("1d:1:近 3 日金叉");

  fireEvent.click(screen.getByRole("button", { name: "5分" }));
  expect(await screen.findByTestId("kline-chart")).toHaveTextContent("5m:1:5分金叉");

  fireEvent.click(screen.getByRole("button", { name: "日K" }));

  expect(screen.getByTestId("kline-chart")).toHaveTextContent("1d:1:近 3 日金叉");
  expect(marketApi.getBars).toHaveBeenCalledTimes(2);
  expect(screen.queryByText("正在刷新 K 线…")).not.toBeInTheDocument();
});

test("非法市场参数显示中文错误且不发送行情请求", async () => {
  renderDetail("/stocks/XX/600519");

  expect(await screen.findByRole("alert")).toHaveTextContent("股票市场参数无效");
  expect(marketApi.getStock).not.toHaveBeenCalled();
  expect(marketApi.getBars).not.toHaveBeenCalled();
});

test("接口失败显示互斥中文错误并可重试", async () => {
  vi.mocked(marketApi.getStockDetail)
    .mockRejectedValueOnce(new Error("网络错误"))
    .mockResolvedValueOnce(detailSnapshot());
  renderDetail();

  expect(await screen.findByText("K 线加载失败：网络错误")).toBeInTheDocument();
  expect(screen.queryByTestId("kline-chart")).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "重新加载 K 线" }));
  expect(await screen.findByTestId("kline-chart")).toBeInTheDocument();
});

test("空 K 线只显示空状态而不渲染图表", async () => {
  vi.mocked(marketApi.getBars).mockResolvedValue({ ...dailyBarsFixture, items: [] });
  renderDetail();

  expect(await screen.findByText("当前周期暂无 K 线数据")).toBeInTheDocument();
  expect(screen.queryByTestId("kline-chart")).not.toBeInTheDocument();
});

test("同周期后台刷新保留图表，失败后显示非遮挡提示", async () => {
  vi.useFakeTimers();
  let rejectRefresh: ((error: Error) => void) | undefined;
  vi.mocked(marketApi.getBars)
    .mockResolvedValueOnce(dailyBarsFixture)
    .mockResolvedValueOnce(todayBarsFixture)
    .mockReturnValueOnce(new Promise((_, reject) => { rejectRefresh = reject; }));
  renderDetail();
  await act(async () => Promise.resolve());
  fireEvent.click(screen.getByRole("button", { name: "今日" }));
  await act(async () => Promise.resolve());
  expect(screen.getByTestId("kline-chart")).toHaveTextContent("1m:1");
  vi.mocked(marketApi.getStockDetailUpdates).mockReturnValueOnce(
    new Promise((_, reject) => { rejectRefresh = reject; }),
  );

  await act(async () => vi.advanceTimersByTime(60_000));
  expect(screen.getByTestId("kline-chart")).toHaveTextContent("1m:1");
  await act(async () => rejectRefresh?.(new Error("临时网络错误")));
  expect(screen.getByTestId("kline-chart")).toHaveTextContent("1m:1");
  expect(screen.getByRole("alert")).toHaveTextContent("自动刷新失败");
});

test("闭市时仍以轻量增量接口保持当前周期版本同步", async () => {
  vi.useFakeTimers();
  vi.mocked(marketApi.getSummary).mockResolvedValue({ ...summaryFixture, market_status: "closed" });
  vi.mocked(marketApi.getBars)
    .mockResolvedValueOnce(dailyBarsFixture)
    .mockResolvedValueOnce(todayBarsFixture);
  renderDetail();
  await act(async () => Promise.resolve());
  fireEvent.click(screen.getByRole("button", { name: "今日" }));
  await act(async () => Promise.resolve());
  const updatesBefore = vi.mocked(marketApi.getStockDetailUpdates).mock.calls.length;

  await act(async () => vi.advanceTimersByTime(60_000));
  await act(async () => vi.advanceTimersByTime(60_000));
  expect(marketApi.getSummary).toHaveBeenCalledTimes(1);
  expect(marketApi.getStockDetailUpdates).toHaveBeenCalledTimes(updatesBefore + 2);
});

test("行情摘要状态变化不影响详情增量轮询", async () => {
  vi.useFakeTimers();
  vi.mocked(marketApi.getSummary)
    .mockResolvedValueOnce(summaryFixture)
    .mockResolvedValue({ ...summaryFixture, market_status: "closed" });
  renderDetail();
  await act(async () => Promise.resolve());

  await act(async () => vi.advanceTimersByTimeAsync(180_000));
  expect(marketApi.getSummary).toHaveBeenCalledTimes(1);
  expect(marketApi.getStockDetailUpdates).toHaveBeenCalledTimes(3);
});

test("后端判定开市时每 60 秒刷新且不会请求重入", async () => {
  vi.useFakeTimers();
  let resolveRefresh: ((value: typeof todayBarsFixture) => void) | undefined;
  vi.mocked(marketApi.getSummary).mockResolvedValue({ ...summaryFixture, market_status: "open" });
  vi.mocked(marketApi.getBars)
    .mockResolvedValueOnce(dailyBarsFixture)
    .mockResolvedValueOnce(todayBarsFixture)
    .mockReturnValueOnce(new Promise((resolve) => { resolveRefresh = resolve; }))
    .mockResolvedValue(todayBarsFixture);
  renderDetail();
  await act(async () => Promise.resolve());
  fireEvent.click(screen.getByRole("button", { name: "今日" }));
  await act(async () => Promise.resolve());

  await act(async () => vi.advanceTimersByTime(60_000));
  expect(marketApi.getBars).toHaveBeenCalledTimes(3);
  await act(async () => vi.advanceTimersByTime(120_000));
  expect(marketApi.getBars).toHaveBeenCalledTimes(3);
  await act(async () => resolveRefresh?.(todayBarsFixture));
  await act(async () => vi.advanceTimersByTime(60_000));
  expect(marketApi.getBars).toHaveBeenCalledTimes(4);
});

test("详情增量失败后下一次成功会清除旧刷新错误", async () => {
  vi.useFakeTimers();
  vi.mocked(marketApi.getSummary).mockResolvedValueOnce(summaryFixture);
  vi.mocked(marketApi.getBars)
    .mockResolvedValueOnce(dailyBarsFixture)
    .mockResolvedValueOnce(todayBarsFixture)
    .mockResolvedValue(dailyBarsFixture);
  renderDetail();
  await act(async () => Promise.resolve());
  fireEvent.click(screen.getByRole("button", { name: "今日" }));
  await act(async () => Promise.resolve());
  vi.mocked(marketApi.getStockDetailUpdates)
    .mockRejectedValueOnce(new Error("增量服务暂不可用"))
    .mockResolvedValueOnce({
      stock: null,
      bars: null,
      indicators: null,
      versions: { quote: stockDetailFixture.captured_at, bar: 1, indicator: 1, indicator_source_bar: 1 },
      status: { bars: "fresh", indicators: "fresh" },
    });

  await act(async () => vi.advanceTimersByTime(60_000));
  expect(screen.getByRole("alert")).toHaveTextContent("自动刷新失败");
  await act(async () => vi.advanceTimersByTime(60_000));
  expect(screen.queryByText(/自动刷新失败/)).not.toBeInTheDocument();
});

test("首次市场摘要请求失败也不阻止详情增量刷新", async () => {
  vi.useFakeTimers();
  vi.mocked(marketApi.getSummary).mockRejectedValueOnce(new Error("状态服务暂不可用"));
  renderDetail();
  await act(async () => Promise.resolve());

  expect(marketApi.getSummary).toHaveBeenCalledTimes(1);
  const updatesBefore = vi.mocked(marketApi.getStockDetailUpdates).mock.calls.length;
  await act(async () => vi.advanceTimersByTimeAsync(60_000));

  expect(marketApi.getSummary).toHaveBeenCalledTimes(1);
  expect(marketApi.getStockDetailUpdates).toHaveBeenCalledTimes(updatesBefore + 1);
  expect(screen.getByText("市场状态确认中")).toBeInTheDocument();
});

test("显示上海时间与质量状态但不展示 K 线来源元信息，非法时间使用占位", async () => {
  vi.mocked(marketApi.getStock).mockResolvedValue({
    ...stockDetailFixture,
    quality_status: "stale",
    captured_at: "非法时间",
    latest_price: Number.NaN,
    change_amount: Number.POSITIVE_INFINITY,
    change_percent: null,
  });
  vi.mocked(marketApi.getBars).mockResolvedValue({
    ...dailyBarsFixture,
    source: "akshare",
    last_updated_at: "2026-08-04T07:00:00Z",
    items: [{ ...dailyBarsFixture.items[0], is_complete: false }],
  });
  renderDetail();

  expect(await screen.findByText("数据已过期")).toBeInTheDocument();
  expect(screen.getByText(/股票快照 时间未知/)).toBeInTheDocument();
  expect(screen.queryByText(/K 线来源/)).not.toBeInTheDocument();
  expect(screen.queryByText(/最后更新 2026-08-04 15:00:00/)).not.toBeInTheDocument();
  expect(screen.getByText("动态柱")).toBeInTheDocument();
  expect(screen.getByText("SH.600519 · 未知")).toBeInTheDocument();
  expect(screen.getAllByText("—").length).toBeGreaterThanOrEqual(3);
});

test("涨跌额与涨跌幅分别按自身数值显示方向和正负号", async () => {
  vi.mocked(marketApi.getStock).mockResolvedValue({
    ...stockDetailFixture,
    change_amount: -0.18,
    change_percent: 1.25,
  });
  renderDetail();

  const amount = await screen.findByText("-0.18");
  const percent = screen.getByText("+1.25%");
  expect(amount).toHaveClass("down");
  expect(percent).toHaveClass("up");
  expect(amount.parentElement).toHaveTextContent("下跌");
  expect(percent.parentElement).toHaveTextContent("上涨");
});

test("详情展示完整快照字段和来自统一摘要的开闭市状态", async () => {
  renderDetail();

  expect(await screen.findByText("昨收")).toBeInTheDocument();
  expect(screen.getByText("1,552.32")).toBeInTheDocument();
  expect(screen.getByText("换手率")).toBeInTheDocument();
  expect(screen.getByText("0.30%")).toBeInTheDocument();
  expect(screen.getByText("总市值")).toBeInTheDocument();
  expect(screen.getByText("1.995 万亿")).toBeInTheDocument();
  expect(screen.getByText("开市（交易中）")).toBeInTheDocument();

  vi.mocked(marketApi.getSummary).mockResolvedValue({
    ...summaryFixture,
    market_status: "closed",
  });
  const { unmount } = renderDetail("/stocks/SZ/000001");
  expect(await screen.findByText("闭市（已收盘）")).toBeInTheDocument();
  unmount();
});

test("搜索其他股票支持键盘选择并切换详情", async () => {
  vi.mocked(marketApi.getStocks).mockResolvedValue({
    total: 1,
    page: 1,
    page_size: 10,
    items: [{ ...stockDetailFixture, market: "SZ", code: "000001", name: "平安银行" }],
  });
  renderDetail();
  const input = screen.getByRole("combobox", { name: "搜索其他股票" });

  fireEvent.change(input, { target: { value: "平安" } });
  const option = await screen.findByRole("option", { name: /平安银行 000001/ });
  expect(option).toBeInTheDocument();
  fireEvent.keyDown(input, { key: "ArrowDown" });
  fireEvent.keyDown(input, { key: "Enter" });

  await waitFor(() => expect(marketApi.getStock).toHaveBeenLastCalledWith(
    "SZ",
    "000001",
    expect.objectContaining({ signal: expect.any(AbortSignal) }),
  ));
});

test("关键词改变后立即隐藏旧候选且新响应前不能选择旧股票", async () => {
  vi.useFakeTimers();
  let resolveSecond: ((value: {
    total: number;
    page: number;
    page_size: number;
    items: typeof stockDetailFixture[];
  }) => void) | undefined;
  vi.mocked(marketApi.getStocks)
    .mockResolvedValueOnce({
      total: 1,
      page: 1,
      page_size: 10,
      items: [stockDetailFixture],
    })
    .mockReturnValueOnce(new Promise((resolve) => { resolveSecond = resolve; }));
  renderDetail();
  const input = screen.getByRole("combobox", { name: "搜索其他股票" });

  fireEvent.change(input, { target: { value: "茅台" } });
  await act(async () => vi.advanceTimersByTimeAsync(220));
  const staleOption = screen.getByRole("option", { name: /贵州茅台 600519/ });

  fireEvent.change(input, { target: { value: "平安" } });
  expect(screen.queryByRole("option", { name: /贵州茅台 600519/ })).not.toBeInTheDocument();
  expect(screen.getByRole("status")).toHaveTextContent("正在搜索股票");
  const activeDetailCallsBefore = vi.mocked(marketApi.getStockDetail).mock.calls.filter(
    ([query, options]) => query.code !== "600519" && options.intent === "active",
  ).length;
  fireEvent.keyDown(input, { key: "Enter" });
  fireEvent.mouseDown(staleOption);
  expect(vi.mocked(marketApi.getStockDetail).mock.calls.filter(
    ([query, options]) => query.code !== "600519" && options.intent === "active",
  )).toHaveLength(activeDetailCallsBefore);

  await act(async () => vi.advanceTimersByTimeAsync(220));
  fireEvent.keyDown(input, { key: "Enter" });
  fireEvent.mouseDown(staleOption);
  expect(vi.mocked(marketApi.getStockDetail).mock.calls.filter(
    ([query, options]) => query.code !== "600519" && options.intent === "active",
  )).toHaveLength(activeDetailCallsBefore);

  await act(async () => resolveSecond?.({
    total: 1,
    page: 1,
    page_size: 10,
    items: [{ ...stockDetailFixture, market: "SZ", code: "000001", name: "平安银行" }],
  }));
  expect(screen.getByRole("option", { name: /平安银行 000001/ })).toBeInTheDocument();
});

test("切股搜索会取消旧请求并忽略迟到结果，卸载时也清理在途请求", async () => {
  let resolveFirst: ((value: { total: number; page: number; page_size: number; items: typeof stockDetailFixture[] }) => void) | undefined;
  vi.mocked(marketApi.getStocks)
    .mockReturnValueOnce(new Promise((resolve) => { resolveFirst = resolve; }))
    .mockResolvedValueOnce({
      total: 1,
      page: 1,
      page_size: 10,
      items: [{ ...stockDetailFixture, market: "SZ", code: "000001", name: "平安银行" }],
    });
  const { unmount } = renderDetail();
  const input = screen.getByRole("combobox", { name: "搜索其他股票" });

  fireEvent.change(input, { target: { value: "茅" } });
  await waitFor(() => expect(marketApi.getStocks).toHaveBeenCalledTimes(1));
  const firstSignal = vi.mocked(marketApi.getStocks).mock.calls[0][1]?.signal;
  fireEvent.change(input, { target: { value: "平安" } });
  await waitFor(() => expect(marketApi.getStocks).toHaveBeenCalledTimes(2));
  expect(firstSignal?.aborted).toBe(true);
  resolveFirst?.({
    total: 1,
    page: 1,
    page_size: 10,
    items: [stockDetailFixture],
  });
  expect(await screen.findByRole("option", { name: /平安银行/ })).toBeInTheDocument();

  const secondSignal = vi.mocked(marketApi.getStocks).mock.calls[1][1]?.signal;
  unmount();
  expect(secondSignal?.aborted).toBe(true);
});
