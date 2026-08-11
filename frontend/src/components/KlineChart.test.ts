import { act, fireEvent, render, screen } from "@testing-library/react";
import * as echarts from "echarts";
import { createElement } from "react";
import { afterEach, describe, expect, test, vi } from "vitest";
import {
  bbiBollIndicatorFixture,
  bollIndicatorFixture,
  dailyBarsFixture,
  dmiIndicatorFixture,
  kdjIndicatorFixture,
  macdIndicatorFixture,
  psyIndicatorFixture,
  todayBarsFixture,
} from "../test/fixtures";
import { buildKlineOption, KlineChart } from "./KlineChart";

vi.mock("echarts", () => ({ init: vi.fn() }));

function makeBars(count: number) {
  return {
    ...dailyBarsFixture,
    items: Array.from({ length: count }, (_, index) => ({
      ...dailyBarsFixture.items[0],
      bar_time: `2026-${String(Math.floor(index / 28) + 1).padStart(2, "0")}-${String((index % 28) + 1).padStart(2, "0")}T15:00:00+08:00`,
      close_price: dailyBarsFixture.items[0].close_price + index,
    })),
  };
}

function percentTop(value: number | string | undefined) {
  if (typeof value === "number") {
    return value;
  }
  return Number.parseFloat(value ?? "0");
}

describe("KlineChart", () => {
  afterEach(() => {
    vi.mocked(echarts.init).mockReset();
  });

  test("K 线按开收低高顺序传给 ECharts 并开启双缩放", () => {
    const option = buildKlineOption(todayBarsFixture);
    const candleSeries = (option.series as Array<{ data: unknown[] }>)[0];

    expect(candleSeries.data[0]).toEqual([1334.2, 1330.06, 1330.04, 1335.08]);
    expect(option.dataZoom).toEqual(
      expect.arrayContaining([
        expect.objectContaining({ type: "inside" }),
        expect.objectContaining({ type: "slider" }),
      ]),
    );
    const yAxes = option.yAxis as Array<{ min?: number; scale?: boolean }>;
    expect(yAxes[0]).toEqual(expect.objectContaining({ scale: true }));
    expect(yAxes[1]).toEqual(expect.objectContaining({ min: 0 }));
  });

  test("BOLL 与 BBIBOLL 只会按当前选择叠加在 K 线主图", () => {
    const bollOption = buildKlineOption(
      dailyBarsFixture,
      undefined,
      macdIndicatorFixture,
      kdjIndicatorFixture,
      bollIndicatorFixture,
      bbiBollIndicatorFixture,
      "boll",
    );
    type BandSeries = {
      name: string;
      yAxisIndex?: number;
      lineStyle?: { color?: string };
    };
    const bandColors = (items: BandSeries[], prefix: "BOLL" | "BBIBOLL") => [
      items.find((item) => item.name === `${prefix} 上轨`)?.lineStyle?.color,
      items.find((item) => item.name === `${prefix} 中轨`)?.lineStyle?.color,
      items.find((item) => item.name === `${prefix} 下轨`)?.lineStyle?.color,
    ];
    const bollSeries = bollOption.series as BandSeries[];
    expect(bollSeries.map((item) => item.name)).toEqual(expect.arrayContaining([
      "BOLL 上轨", "BOLL 中轨", "BOLL 下轨",
    ]));
    expect(bollSeries.map((item) => item.name)).not.toContain("BBIBOLL 中轨");
    expect(bollSeries.find((item) => item.name === "BOLL 中轨")?.yAxisIndex).toBe(0);
    expect(bandColors(bollSeries, "BOLL")).toEqual(["#e5484d", "#3157d5", "#16a36f"]);
    const bollTooltip = (bollOption.tooltip as {
      formatter: (params: Array<{ dataIndex: number }>) => string;
    }).formatter([{ dataIndex: 0 }]);
    expect(bollTooltip).toContain("BOLL UP 1,338.00");
    expect(bollTooltip).toContain("MID 1,318.00");
    expect(bollTooltip).toContain("%B 1.20");

    const bbiBollOption = buildKlineOption(
      dailyBarsFixture,
      undefined,
      macdIndicatorFixture,
      kdjIndicatorFixture,
      bollIndicatorFixture,
      bbiBollIndicatorFixture,
      "bbiboll",
    );
    const bbiBollSeries = bbiBollOption.series as BandSeries[];
    expect(bbiBollSeries.map((item) => item.name)).toEqual(expect.arrayContaining([
      "BBIBOLL 上轨", "BBIBOLL 中轨", "BBIBOLL 下轨",
    ]));
    expect(bbiBollSeries.map((item) => item.name)).not.toContain("BOLL 中轨");
    expect(bandColors(bbiBollSeries, "BBIBOLL")).toEqual(["#e5484d", "#3157d5", "#16a36f"]);
  });

  test("传入 MACD 时在 K 线下方绘制 DIFF、DEA 与红绿柱", () => {
    const option = buildKlineOption(dailyBarsFixture, undefined, macdIndicatorFixture);
    const grids = option.grid as unknown[];
    const zoom = option.dataZoom as Array<{ xAxisIndex?: number[] }>;
    const series = option.series as Array<{ name: string; type: string; data: unknown[] }>;
    const title = option.title as { text: string; left: number; top: string };
    const legend = option.legend as {
      data: string[];
      formatter: (name: string) => string;
      left: number;
      top: string;
    };

    expect(grids).toHaveLength(3);
    expect(zoom[0].xAxisIndex).toEqual([0, 1, 2]);
    expect(title).toEqual(expect.objectContaining({ text: "MACD（12,26,9）", left: 56 }));
    expect(legend).toEqual(expect.objectContaining({
      data: ["DIFF", "DEA", "MACD 柱"],
      left: 148,
    }));
    expect(legend.formatter("DIFF")).toBe("DIFF 蓝线");
    expect(legend.formatter("DEA")).toBe("DEA 黄线");
    expect(legend.formatter("MACD 柱")).toBe("MACD 红绿柱");
    expect(series.map((item) => item.name)).toEqual([
      "K 线",
      "成交量",
      "DIFF",
      "DEA",
      "MACD 柱",
    ]);
    expect(series[2]).toEqual(expect.objectContaining({ type: "line" }));
    expect(series[4]).toEqual(expect.objectContaining({ type: "bar" }));
  });

  test("传入 PSY 时绘制 PSY 快线、PSYMA 平滑线并只标记 25/75 极值区交叉", () => {
    const bars = {
      ...dailyBarsFixture,
      items: [
        { ...dailyBarsFixture.items[0], bar_time: "2026-08-01T15:00:00+08:00" },
        { ...dailyBarsFixture.items[0], bar_time: "2026-08-02T15:00:00+08:00" },
        { ...dailyBarsFixture.items[0], bar_time: "2026-08-03T15:00:00+08:00" },
        { ...dailyBarsFixture.items[0], bar_time: "2026-08-04T15:00:00+08:00" },
      ],
    };
    const psy = {
      ...psyIndicatorFixture,
      items: [
        {
          ...psyIndicatorFixture.items[0],
          bar_time: "2026-08-01T15:00:00+08:00",
          value: 55,
          ma_value: 50,
          zone: "neutral" as const,
          signal_type: "cross_up_50" as const,
          ma_signal_type: "golden_cross" as const,
        },
        {
          ...psyIndicatorFixture.items[0],
          bar_time: "2026-08-02T15:00:00+08:00",
          value: 20,
          ma_value: 18,
          zone: "below_25" as const,
          signal_type: "below_25" as const,
          ma_signal_type: "golden_cross" as const,
        },
        {
          ...psyIndicatorFixture.items[0],
          bar_time: "2026-08-03T15:00:00+08:00",
          value: 52,
          ma_value: 54,
          zone: "neutral" as const,
          signal_type: "cross_down_50" as const,
          ma_signal_type: "death_cross" as const,
        },
        {
          ...psyIndicatorFixture.items[1],
          bar_time: "2026-08-04T15:00:00+08:00",
          value: 83.33,
          ma_value: 86.11,
          zone: "above_75" as const,
          signal_type: "above_75" as const,
          ma_signal_type: "death_cross" as const,
        },
      ],
    };
    const option = buildKlineOption(
      bars,
      undefined,
      undefined,
      undefined,
      undefined,
      undefined,
      "none",
      psy,
    );
    const series = option.series as Array<{
      name: string;
      type: string;
      data: unknown[];
      markLine?: { data: Array<{ name: string; yAxis?: number; label?: { formatter: string } }> };
    }>;
    const legend = option.legend as { data: string[] };
    const psyLine = series.find((item) => item.name === "PSY");
    const psyMaLine = series.find((item) => item.name === "PSYMA");

    expect(legend.data).toEqual(["PSY", "PSYMA"]);
    expect(series.map((item) => item.name)).toEqual([
      "K 线",
      "成交量",
      "PSY",
      "PSYMA",
    ]);
    expect(psyLine).toEqual(expect.objectContaining({
      type: "line",
      data: [55, 20, 52, 83.33],
    }));
    expect(psyMaLine).toEqual(expect.objectContaining({
      type: "line",
      data: [50, 18, 54, 86.11],
    }));
    const lineNames = psyLine?.markLine?.data.map((line) => line.name) ?? [];
    expect(psyLine?.markLine?.data).toEqual(expect.arrayContaining([
      expect.objectContaining({ name: "75 线", yAxis: 75 }),
      expect.objectContaining({ name: "50 线", yAxis: 50 }),
      expect.objectContaining({ name: "25 线", yAxis: 25 }),
      expect.objectContaining({
        name: "PSY≤25 金叉",
        label: expect.objectContaining({ formatter: "≤25金叉\n08-02" }),
      }),
      expect.objectContaining({
        name: "PSY≥75 死叉",
        label: expect.objectContaining({ formatter: "≥75死叉\n08-04" }),
      }),
    ]));
    expect(lineNames).not.toEqual(expect.arrayContaining(["PSY 金叉", "PSY 死叉"]));
  });

  test("传入 DMI 时绘制四条副图线、三段强度区间并标出 DI 交叉点", () => {
    const bars = {
      ...dailyBarsFixture,
      items: [
        { ...dailyBarsFixture.items[0], bar_time: "2026-08-01T15:00:00+08:00" },
        { ...dailyBarsFixture.items[0], bar_time: "2026-08-02T15:00:00+08:00" },
        { ...dailyBarsFixture.items[0], bar_time: "2026-08-03T15:00:00+08:00" },
        { ...dailyBarsFixture.items[0], bar_time: "2026-08-04T15:00:00+08:00" },
      ],
    };
    const dmiWithCrosses = {
      ...dmiIndicatorFixture,
      items: [
        {
          ...dmiIndicatorFixture.items[0],
          bar_time: "2026-08-01T15:00:00+08:00",
          pdi: 20,
          mdi: 25,
          adx: 18,
          adxr: 17,
        },
        {
          ...dmiIndicatorFixture.items[0],
          bar_time: "2026-08-02T15:00:00+08:00",
          pdi: 30,
          mdi: 24,
          adx: 22,
          adxr: 19,
        },
        {
          ...dmiIndicatorFixture.items[0],
          bar_time: "2026-08-03T15:00:00+08:00",
          pdi: 28,
          mdi: 26,
          adx: 24,
          adxr: 21,
        },
        {
          ...dmiIndicatorFixture.items[1],
          bar_time: "2026-08-04T15:00:00+08:00",
          pdi: 22,
          mdi: 30,
          adx: 27,
          adxr: 23,
        },
      ],
    };
    const option = buildKlineOption(
      bars,
      undefined,
      undefined,
      undefined,
      undefined,
      undefined,
      "none",
      undefined,
      dmiWithCrosses,
    );
    const series = option.series as Array<{
      name: string;
      type: string;
      data: unknown[];
      markLine?: {
        data: Array<{
          name: string;
          yAxis?: number;
          xAxis?: string;
          label?: { formatter?: string };
        }>;
      };
      markArea?: { data: Array<Array<{ name?: string; yAxis: number }>> };
    }>;
    const legend = option.legend as { data: string[] };
    const title = option.title as { text: string };
    const zoom = option.dataZoom as Array<{ xAxisIndex?: number[] }>;
    const adxLine = series.find((item) => item.name === "ADX");

    expect(title.text).toBe("DMI（14,6）");
    expect(legend.data).toEqual(["PDI", "MDI", "ADX", "ADXR"]);
    expect(zoom[0].xAxisIndex).toEqual([0, 1, 2]);
    expect(series.map((item) => item.name)).toEqual([
      "K 线",
      "成交量",
      "PDI",
      "MDI",
      "ADX",
      "ADXR",
    ]);
    expect(series.find((item) => item.name === "PDI")).toEqual(expect.objectContaining({
      type: "line",
      data: [20, 30, 28, 22],
    }));
    expect(series.find((item) => item.name === "ADXR")).toEqual(expect.objectContaining({
      type: "line",
      data: [17, 19, 21, 23],
    }));
    const pdiLine = series.find((item) => item.name === "PDI");
    expect(pdiLine?.markLine?.data).toEqual(expect.arrayContaining([
      expect.objectContaining({
        name: "DMI 向上转势观察",
        xAxis: "2026-08-02T15:00:00+08:00",
        label: expect.objectContaining({ formatter: "向上\n08-02" }),
      }),
      expect.objectContaining({
        name: "DMI 向下转势观察",
        xAxis: "2026-08-04T15:00:00+08:00",
        label: expect.objectContaining({ formatter: "向下\n08-04" }),
      }),
    ]));
    expect(adxLine?.markLine?.data).toEqual(expect.arrayContaining([
      expect.objectContaining({ name: "DMI 20 弱趋势线", yAxis: 20 }),
      expect.objectContaining({ name: "DMI 50 强趋势线", yAxis: 50 }),
    ]));
    expect(adxLine?.markArea?.data).toEqual([
      [expect.objectContaining({ name: "弱趋势区", yAxis: 0 }), { yAxis: 20 }],
      [expect.objectContaining({ name: "趋势形成区", yAxis: 20 }), { yAxis: 50 }],
      [expect.objectContaining({ name: "强趋势区", yAxis: 50 }), { yAxis: 100 }],
    ]);
  });

  test("多个副图标题放在面板顶部标题带，不压住绘图区", () => {
    const option = buildKlineOption(
      dailyBarsFixture,
      undefined,
      macdIndicatorFixture,
      kdjIndicatorFixture,
      undefined,
      undefined,
      "none",
      psyIndicatorFixture,
      dmiIndicatorFixture,
    );
    const grids = option.grid as Array<{ top: number | string }>;
    const titles = option.title as Array<{ text: string; top: number | string }>;
    const indicatorTitles = ["MACD（12,26,9）", "KDJ（9,3,3）", "PSY（12,6）", "DMI（14,6）"];

    indicatorTitles.forEach((text, index) => {
      const title = titles.find((item) => item.text === text);
      const grid = grids[2 + index];
      expect(percentTop(title?.top)).toBeLessThanOrEqual(percentTop(grid.top) - 2);
    });
  });

  test("MACD 与 KDJ 共存时背离只在 MACD 副图标记且 K 线主图只保留普通高低点", () => {
    const dailyBarsWithBothPivots = {
      ...dailyBarsFixture,
      items: [
        ...dailyBarsFixture.items,
        {
          ...dailyBarsFixture.items[0],
          bar_time: "2026-08-04T15:00:00+08:00",
          close_price: 1330.06,
        },
      ],
    };
    const [bottomDivergence, topDivergence] = macdIndicatorFixture.divergences;
    const macdWithEquivalentTimezone = {
      ...macdIndicatorFixture,
      divergences: [
        {
          ...bottomDivergence,
          status: "confirmed" as const,
          pivot_time: "2026-08-04T07:00:00Z",
          confirmed_at: "2026-08-04T07:00:00Z",
        },
        { ...topDivergence, pivot_time: "2026-08-04T07:00:00Z" },
      ],
    };
    const option = buildKlineOption(
      dailyBarsWithBothPivots,
      undefined,
      macdWithEquivalentTimezone,
      kdjIndicatorFixture,
    );
    const series = option.series as Array<{
      name: string;
      markPoint?: {
        data: Array<{
          coord: [string, number];
          name: string;
          value: string;
          symbol: string;
          symbolSize: number;
          symbolRotate: number;
          label: { show: boolean };
          itemStyle: { color: string };
        }>;
      };
      markLine?: {
        data: Array<{
          xAxis: string;
          name: string;
          label: { formatter: string; position: string };
          lineStyle: { type: string; opacity: number };
        }>;
      };
    }>;

    const priceMarks = series.find((item) => item.name === "K 线")?.markPoint?.data;
    const priceLines = series.find((item) => item.name === "K 线")?.markLine?.data;
    const diffSeries = series.find((item) => item.name === "DIFF");
    const diffMarks = diffSeries?.markPoint?.data;
    const diffLines = diffSeries?.markLine?.data;

    expect(priceLines).toBeUndefined();
    expect(diffMarks).toBeUndefined();
    expect(diffLines?.map((line) => line.label.formatter)).toEqual(expect.arrayContaining([
      "前低1/前高1\n08-01",
      "前低2/背离低点/底背离确认/前高2/背离高点/顶背离确认/金叉\n08-04",
    ]));
    const priceMarkNames = priceMarks?.map((mark) => mark.name) ?? [];
    expect(priceMarkNames).not.toEqual(expect.arrayContaining([
      "底背离前低",
      "底背离新低",
      "顶背离前高",
      "顶背离新高",
    ]));
  });

  test("提示框解释背离状态、锚点和对应交叉", () => {
    const option = buildKlineOption(dailyBarsFixture, undefined, {
      ...macdIndicatorFixture,
      divergences: [
        {
          ...macdIndicatorFixture.divergences[0],
          pivot_price: 1315.04,
          pivot_diff: -0.37,
        },
        macdIndicatorFixture.divergences[1],
      ],
    });
    const formatter = (option.tooltip as {
      formatter: (params: Array<{ dataIndex: number }>) => string;
    }).formatter;
    const content = formatter([{ dataIndex: 0 }]);

    expect(content).toContain("底背离形成中");
    expect(content).not.toContain("发现时间");
    expect(content).toContain("后续创新低或创新高时可能更新或失效");
    expect(content).toContain("前低1");
    expect(content).toContain("2026-08-01 15:00:00");
    expect(content).toContain("价格 1,315.04　DIFF -0.02");
    expect(content).toContain("前低2");
    expect(content).toContain("2026-08-04 15:00:00");
    expect(content).toContain("价格 1,330.06　DIFF 0.18");
    expect(content).toContain("背离低点价格 1,315.04　DIFF -0.37");
    expect(content).not.toContain("当前价格 1,346.06");
    expect(content).not.toContain("当前 DIFF -0.02");
    expect(content).toContain("已出现金叉");
  });

  test("非日K保留当前周期普通 MACD 交叉但不显示日K背离标记", () => {
    const intradayMacd = {
      ...macdIndicatorFixture,
      period: "1m" as const,
      items: [{
        ...macdIndicatorFixture.items[1],
        bar_time: todayBarsFixture.items[0].bar_time,
        signal_type: "golden_cross" as const,
      }],
    };
    const option = buildKlineOption(todayBarsFixture, undefined, intradayMacd);
    const series = option.series as Array<{
      name: string;
      markPoint?: { data: unknown[] };
      markLine?: {
        data: Array<{
          name: string;
          label: { formatter: string };
        }>;
      };
    }>;

    expect(series.find((item) => item.name === "K 线")?.markPoint).toBeUndefined();
    expect(series.find((item) => item.name === "DIFF")?.markPoint).toBeUndefined();
    const diffLines = series.find((item) => item.name === "DIFF")?.markLine?.data ?? [];
    expect(diffLines.map((line) => line.name)).toContain("MACD 金叉");
    expect(diffLines.map((line) => line.label.formatter).join(" ")).not.toMatch(
      /前低|前高|背离|确认/,
    );
  });

  test("日K没有背离时用弱标记展示普通局部高低点", () => {
    const barsWithPivots = {
      ...dailyBarsFixture,
      items: [
        { ...dailyBarsFixture.items[0], bar_time: "2026-08-01T15:00:00+08:00", high_price: 10, low_price: 8, close_price: 9, open_price: 9 },
        { ...dailyBarsFixture.items[0], bar_time: "2026-08-02T15:00:00+08:00", high_price: 11, low_price: 7, close_price: 8, open_price: 8 },
        { ...dailyBarsFixture.items[0], bar_time: "2026-08-03T15:00:00+08:00", high_price: 12, low_price: 6, close_price: 7, open_price: 7 },
        { ...dailyBarsFixture.items[0], bar_time: "2026-08-04T15:00:00+08:00", high_price: 15, low_price: 5, close_price: 10, open_price: 10 },
        { ...dailyBarsFixture.items[0], bar_time: "2026-08-05T15:00:00+08:00", high_price: 12, low_price: 6, close_price: 8, open_price: 8 },
        { ...dailyBarsFixture.items[0], bar_time: "2026-08-06T15:00:00+08:00", high_price: 11, low_price: 7, close_price: 9, open_price: 9 },
        { ...dailyBarsFixture.items[0], bar_time: "2026-08-07T15:00:00+08:00", high_price: 10, low_price: 8, close_price: 9, open_price: 9 },
      ],
    };

    const option = buildKlineOption(barsWithPivots, undefined, {
      ...macdIndicatorFixture,
      divergences: [],
    });
    const series = option.series as Array<{
      name: string;
      markPoint?: {
        data: Array<{
          coord: [string, number];
          name: string;
          symbolSize: number;
          itemStyle: { color: string };
          label: {
            show: boolean;
            formatter: string;
            position: string;
            distance: number;
          };
        }>;
      };
      markLine?: { data: unknown[] };
    }>;
    const kline = series.find((item) => item.name === "K 线");

    expect(kline?.markLine).toBeUndefined();
    expect(kline?.markPoint?.data).toEqual(expect.arrayContaining([
      expect.objectContaining({
        coord: ["2026-08-04T15:00:00+08:00", 5],
        name: "普通低点",
        symbolSize: 4,
        label: expect.objectContaining({
          show: true,
          formatter: "低",
          position: "bottom",
          distance: 8,
        }),
      }),
      expect.objectContaining({
        coord: ["2026-08-04T15:00:00+08:00", 15],
        name: "普通高点",
        symbolSize: 4,
        label: expect.objectContaining({
          show: true,
          formatter: "高",
          position: "top",
          distance: 8,
        }),
      }),
    ]));
  });

  test("副图标题显示指标计算参数，不再显示 K 线周期", () => {
    const option = buildKlineOption(
      { ...dailyBarsFixture, period: "5m" },
      undefined,
      { ...macdIndicatorFixture, period: "5m" },
    );
    const title = option.title as { text: string };

    expect(title.text).toBe("MACD（12,26,9）");
  });

  test("多个副图标题分别展示对应计算参数", () => {
    const option = buildKlineOption(
      dailyBarsFixture,
      undefined,
      macdIndicatorFixture,
      kdjIndicatorFixture,
      undefined,
      undefined,
      "none",
      psyIndicatorFixture,
      dmiIndicatorFixture,
    );
    const titles = option.title as Array<{ text: string }>;

    expect(titles.map((item) => item.text)).toEqual([
      "MACD（12,26,9）",
      "KDJ（9,3,3）",
      "PSY（12,6）",
      "DMI（14,6）",
    ]);
  });

  test("MACD 下方绘制 KDJ 并让四个横轴共享缩放", () => {
    const kdjWithBothCrosses = {
      ...kdjIndicatorFixture,
      items: kdjIndicatorFixture.items.map((item, index) => index === 0
        ? {
            ...item,
            k_value: 84.2,
            d_value: 81.1,
            j_value: 90.4,
            signal_type: "death_cross" as const,
            signal_zone: "high" as const,
            current_zone: "overbought" as const,
          }
        : item),
    };
    const option = buildKlineOption(
      dailyBarsFixture,
      undefined,
      macdIndicatorFixture,
      kdjWithBothCrosses,
    );
    const grids = option.grid as unknown[];
    const axes = option.xAxis as unknown[];
    const yAxes = option.yAxis as Array<{ position?: string }>;
    const zoom = option.dataZoom as Array<{ xAxisIndex?: number[] }>;
    const chartSeries = option.series as Array<{
      name: string;
      markLine?: {
        label?: { show?: boolean };
        data: Array<{
          name: string;
          yAxis?: number;
          xAxis?: string;
          lineStyle: { color: string; type: string; opacity?: number };
          label?: { show?: boolean; formatter?: string; position: string };
        }>;
      };
      markArea?: {
        label?: { show?: boolean };
        data: Array<Array<{ name?: string; yAxis: number }>>;
      };
      markPoint?: { data: Array<{ name: string; coord: [string, number] }> };
    }>;
    const kLine = chartSeries.find((item) => item.name === "K");
    const diffLine = chartSeries.find((item) => item.name === "DIFF");

    expect(grids).toHaveLength(4);
    expect(axes).toHaveLength(4);
    expect(yAxes[3].position).toBe("left");
    expect(zoom[0].xAxisIndex).toEqual([0, 1, 2, 3]);
    expect(chartSeries.map((item) => item.name)).toEqual([
      "K 线",
      "成交量",
      "DIFF",
      "DEA",
      "MACD 柱",
      "K",
      "D",
      "J",
    ]);
    expect(kLine?.markLine?.data).toEqual(expect.arrayContaining([
      expect.objectContaining({
        name: "20 超卖线",
        yAxis: 20,
        lineStyle: expect.objectContaining({ color: "#16a36f", type: "dashed" }),
      }),
      expect.objectContaining({
        name: "80 超买线",
        yAxis: 80,
        lineStyle: expect.objectContaining({ color: "#e5484d", type: "dashed" }),
      }),
    ]));
    expect(kLine?.markLine?.label).toEqual(expect.objectContaining({ show: false }));
    expect(kLine?.markArea?.data).toEqual([
      [expect.objectContaining({ name: "超卖区", yAxis: 0 }), { yAxis: 20 }],
      [expect.objectContaining({ name: "普通区", yAxis: 20 }), { yAxis: 80 }],
      [expect.objectContaining({ name: "超买区", yAxis: 80 }), { yAxis: 100 }],
    ]);
    expect(kLine?.markArea?.label).toEqual(expect.objectContaining({ show: false }));
    expect(kLine?.markPoint).toBeUndefined();
    const kdjGoldenLine = kLine?.markLine?.data.find((item) => item.name === "KDJ 金叉");
    const kdjDeathLine = kLine?.markLine?.data.find((item) => item.name === "KDJ 死叉");
    const macdGoldenLine = diffLine?.markLine?.data.find((item) => item.name.includes("MACD 金叉"));
    expect(kdjGoldenLine).toEqual(expect.objectContaining({
      xAxis: "2026-08-04T15:00:00+08:00",
      label: expect.objectContaining({
        show: true,
        formatter: "金叉\n08-04",
        position: "end",
      }),
      lineStyle: expect.objectContaining({ color: "#e5484d", type: "dashed" }),
    }));
    expect(kdjDeathLine).toEqual(expect.objectContaining({
      xAxis: "2026-08-01T15:00:00+08:00",
      label: expect.objectContaining({
        show: true,
        formatter: "死叉\n08-01",
        position: "end",
      }),
      lineStyle: expect.objectContaining({ color: "#16a36f", type: "dashed" }),
    }));
    expect(kdjGoldenLine?.lineStyle).toEqual(macdGoldenLine?.lineStyle);
  });

  test("KDJ 纵轴允许 J 超出 0 到 100 且提示框显示信号区域", () => {
    const extremeKdj = {
      ...kdjIndicatorFixture,
      items: kdjIndicatorFixture.items.map((item, index) => ({
        ...item,
        j_value: index === 0 ? -12 : 118,
      })),
    };
    const option = buildKlineOption(
      dailyBarsFixture,
      undefined,
      macdIndicatorFixture,
      extremeKdj,
    );
    const yAxes = option.yAxis as Array<{
      min?: (extent: { min: number; max: number }) => number;
      max?: (extent: { min: number; max: number }) => number;
    }>;
    const tooltip = option.tooltip as {
      formatter: (params: Array<{ dataIndex: number }>) => string;
    };

    expect(yAxes[3].min?.({ min: -12, max: 118 })).toBeLessThanOrEqual(-12);
    expect(yAxes[3].max?.({ min: -12, max: 118 })).toBeGreaterThanOrEqual(118);
    expect(tooltip.formatter([{ dataIndex: 0 }])).toContain("J -12.00");
    expect(tooltip.formatter([{ dataIndex: 0 }])).toContain("超卖区");
  });

  test("默认显示最近 60 根 K 线，数据不足 60 根时显示全部", () => {
    const longOption = buildKlineOption(makeBars(120));
    const shortOption = buildKlineOption(makeBars(30));

    expect(longOption.dataZoom).toEqual(
      expect.arrayContaining([
        expect.objectContaining({ start: 50, end: 100 }),
      ]),
    );
    expect(shortOption.dataZoom).toEqual(
      expect.arrayContaining([
        expect.objectContaining({ start: 0, end: 100 }),
      ]),
    );
  });

  test("上涨与下跌使用 A 股红涨绿跌并同时保留数值含义", () => {
    const option = buildKlineOption(todayBarsFixture);
    const [candles, volumes] = option.series as Array<{
      itemStyle?: Record<string, string>;
      data: Array<{ value: number; itemStyle: { color: string } }>;
    }>;

    expect(candles.itemStyle).toEqual(
      expect.objectContaining({ color: "#e5484d", color0: "#16a36f" }),
    );
    expect(volumes.data[0]).toEqual(
      expect.objectContaining({ value: 82_100, itemStyle: { color: "#16a36f" } }),
    );
  });

  test("提示框显示上海时间、完整行情和动态柱状态", () => {
    const dynamicSeries = {
      ...todayBarsFixture,
      items: [{ ...todayBarsFixture.items[0], is_complete: false }],
    };
    const option = buildKlineOption(dynamicSeries);
    const formatter = (option.tooltip as { formatter: (params: Array<{ dataIndex: number }>) => string }).formatter;
    const content = formatter([{ dataIndex: 0 }]);

    expect(content).toContain("2026-08-04 10:31:00");
    expect(content).toContain("开 1,334.20");
    expect(content).toContain("高 1,335.08");
    expect(content).toContain("低 1,330.04");
    expect(content).toContain("收 1,330.06");
    expect(content).toContain("成交量 82,100");
    expect(content).toContain("成交额 109,400,000.00");
    expect(content).toContain("动态柱");
  });

  test("两个横轴把非东八区时间统一显示为上海时间标签", () => {
    const utcSeries = {
      ...todayBarsFixture,
      items: [{ ...todayBarsFixture.items[0], bar_time: "2026-08-04T02:31:00Z" }],
    };
    const option = buildKlineOption(utcSeries);
    const axes = option.xAxis as Array<{
      data: string[];
      axisLabel: { formatter: (value: string) => string };
    }>;

    expect(axes[0].data[0]).toBe("2026-08-04T02:31:00Z");
    expect(axes[0].axisLabel.formatter(axes[0].data[0])).toBe("10:31");
    expect(axes[1].axisLabel.formatter(axes[1].data[0])).toBe("10:31");
    expect(axes[0].axisLabel.formatter("非法时间")).toBe("时间未知");

    const dailyOption = buildKlineOption({
      ...dailyBarsFixture,
      items: [{ ...dailyBarsFixture.items[0], bar_time: "2026-08-03T16:30:00Z" }],
    });
    const dailyAxis = (dailyOption.xAxis as typeof axes)[0];
    expect(dailyAxis.axisLabel.formatter(dailyAxis.data[0])).toBe("2026-08-04");
  });

  test("创建图表、响应容器尺寸、支持按钮缩放并在卸载时释放", async () => {
    const chart = {
      setOption: vi.fn(),
      dispatchAction: vi.fn(),
      resize: vi.fn(),
      dispose: vi.fn(),
      on: vi.fn(),
      off: vi.fn(),
    };
    let resizeCallback: (() => void) | undefined;
    const observe = vi.fn();
    const disconnect = vi.fn();
    const previousResizeObserver = globalThis.ResizeObserver;
    globalThis.ResizeObserver = class {
      constructor(callback: ResizeObserverCallback) {
        resizeCallback = () => callback([], this as unknown as ResizeObserver);
      }
      observe = observe;
      unobserve = vi.fn();
      disconnect = disconnect;
    } as unknown as typeof ResizeObserver;
    vi.mocked(echarts.init).mockReturnValue(chart as never);

    let dataZoomHandler: ((event: { start: number; end: number }) => void) | undefined;
    chart.on.mockImplementation((event, handler) => {
      if (event === "datazoom") dataZoomHandler = handler;
    });
    chart.dispatchAction.mockImplementation((action) => {
      dataZoomHandler?.({ start: action.start, end: action.end });
    });
    const { rerender, unmount } = render(createElement(KlineChart, { series: makeBars(120) }));
    expect(chart.setOption).toHaveBeenCalledWith(expect.any(Object), true);
    expect(observe).toHaveBeenCalledTimes(1);
    const visibleRange = screen.getByLabelText("K 线当前可见区间");
    expect(visibleRange).toHaveAttribute("data-start", "50");
    expect(visibleRange).toHaveAttribute("data-end", "100");
    expect(visibleRange).toHaveAttribute("data-window", "50");

    act(() => dataZoomHandler?.({ start: 20, end: 80 }));
    fireEvent.click(screen.getByRole("button", { name: "放大 K 线" }));
    expect(chart.dispatchAction).toHaveBeenLastCalledWith(
      expect.objectContaining({ type: "dataZoom", start: 30, end: 70 }),
    );
    expect(visibleRange).toHaveAttribute("data-start", "30");
    expect(visibleRange).toHaveAttribute("data-end", "70");
    expect(visibleRange).toHaveAttribute("data-window", "40");

    rerender(createElement(KlineChart, {
      series: makeBars(121),
    }));
    const refreshedOption = chart.setOption.mock.calls.at(-1)?.[0] as {
      dataZoom: Array<{ start: number; end: number }>;
    };
    expect(refreshedOption.dataZoom[0]).toEqual(expect.objectContaining({ start: 30, end: 70 }));

    fireEvent.click(screen.getByRole("button", { name: "显示全部 K 线" }));
    expect(chart.dispatchAction).toHaveBeenCalledWith(
      expect.objectContaining({ type: "dataZoom", start: 0, end: 100 }),
    );
    expect(visibleRange).toHaveAttribute("data-window", "100");
    resizeCallback?.();
    expect(chart.resize).toHaveBeenCalledTimes(1);

    unmount();
    expect(chart.off).toHaveBeenCalledWith("datazoom", dataZoomHandler);
    expect(disconnect).toHaveBeenCalledTimes(1);
    expect(chart.dispose).toHaveBeenCalledTimes(1);
    globalThis.ResizeObserver = previousResizeObserver;
  });

  test("切换周期后再切回会恢复该周期自己的手动缩放视窗", () => {
    const chart = {
      setOption: vi.fn(),
      dispatchAction: vi.fn(),
      resize: vi.fn(),
      dispose: vi.fn(),
      on: vi.fn(),
      off: vi.fn(),
    };
    let dataZoomHandler: ((event: { start: number; end: number }) => void) | undefined;
    chart.on.mockImplementation((event, handler) => {
      if (event === "datazoom") dataZoomHandler = handler;
    });
    vi.mocked(echarts.init).mockReturnValue(chart as never);
    const daily = makeBars(120);
    const thirtyMinute = { ...makeBars(120), period: "30m" as const };
    const { rerender } = render(createElement(KlineChart, { series: daily }));
    act(() => dataZoomHandler?.({ start: 18, end: 72 }));

    rerender(createElement(KlineChart, { series: thirtyMinute }));
    rerender(createElement(KlineChart, { series: { ...daily, items: makeBars(121).items } }));

    const restoredOption = chart.setOption.mock.calls.at(-1)?.[0] as {
      dataZoom: Array<{ start: number; end: number }>;
    };
    expect(restoredOption.dataZoom[0]).toEqual(expect.objectContaining({ start: 18, end: 72 }));
    expect(chart.dispose).not.toHaveBeenCalled();
  });

  test("默认视窗切换周期后按当前柱数重算尾部 60 根", () => {
    const chart = {
      setOption: vi.fn(),
      dispatchAction: vi.fn(),
      resize: vi.fn(),
      dispose: vi.fn(),
      on: vi.fn(),
      off: vi.fn(),
    };
    vi.mocked(echarts.init).mockReturnValue(chart as never);
    const daily = makeBars(120);
    const thirtyMinute = { ...makeBars(120), period: "30m" as const };
    const { rerender } = render(createElement(KlineChart, { series: daily }));

    rerender(createElement(KlineChart, { series: thirtyMinute }));
    rerender(createElement(KlineChart, {
      series: { ...daily, items: makeBars(121).items },
    }));

    const restoredOption = chart.setOption.mock.calls.at(-1)?.[0] as {
      dataZoom: Array<{ start: number; end: number }>;
    };
    expect(restoredOption.dataZoom[0].start).toBeCloseTo((61 / 121) * 100, 10);
    expect(restoredOption.dataZoom[0].end).toBe(100);
  });

  test("同周期从不足 60 根补齐到 120 根时默认视窗重算到尾部 60 根", () => {
    const chart = {
      setOption: vi.fn(),
      dispatchAction: vi.fn(),
      resize: vi.fn(),
      dispose: vi.fn(),
      on: vi.fn(),
      off: vi.fn(),
    };
    vi.mocked(echarts.init).mockReturnValue(chart as never);
    const { rerender } = render(createElement(KlineChart, { series: makeBars(59) }));

    rerender(createElement(KlineChart, { series: makeBars(120) }));

    const refreshedOption = chart.setOption.mock.calls.at(-1)?.[0] as {
      dataZoom: Array<{ start: number; end: number }>;
    };
    expect(refreshedOption.dataZoom[0]).toEqual(expect.objectContaining({ start: 50, end: 100 }));
  });

  test("同周期从 59 根补齐到 120 根时保留用户手动视窗", () => {
    const chart = {
      setOption: vi.fn(),
      dispatchAction: vi.fn(),
      resize: vi.fn(),
      dispose: vi.fn(),
      on: vi.fn(),
      off: vi.fn(),
    };
    let dataZoomHandler: ((event: { start: number; end: number }) => void) | undefined;
    chart.on.mockImplementation((event, handler) => {
      if (event === "datazoom") dataZoomHandler = handler;
    });
    vi.mocked(echarts.init).mockReturnValue(chart as never);
    const { rerender } = render(createElement(KlineChart, { series: makeBars(59) }));
    act(() => dataZoomHandler?.({ start: 12, end: 88 }));

    rerender(createElement(KlineChart, { series: makeBars(120) }));

    const refreshedOption = chart.setOption.mock.calls.at(-1)?.[0] as {
      dataZoom: Array<{ start: number; end: number }>;
    };
    expect(refreshedOption.dataZoom[0]).toEqual(expect.objectContaining({ start: 12, end: 88 }));
  });

  test("同周期默认视窗新增一根柱后仍精确覆盖尾部 60 根", () => {
    const chart = {
      setOption: vi.fn(),
      dispatchAction: vi.fn(),
      resize: vi.fn(),
      dispose: vi.fn(),
      on: vi.fn(),
      off: vi.fn(),
    };
    vi.mocked(echarts.init).mockReturnValue(chart as never);
    const { rerender } = render(createElement(KlineChart, { series: makeBars(120) }));

    rerender(createElement(KlineChart, { series: makeBars(121) }));

    const refreshedOption = chart.setOption.mock.calls.at(-1)?.[0] as {
      dataZoom: Array<{ start: number; end: number }>;
    };
    expect(refreshedOption.dataZoom[0].start).toBeCloseTo((61 / 121) * 100, 10);
    expect(refreshedOption.dataZoom[0].end).toBe(100);
  });

  test("setOption 同步触发 datazoom 时不会把默认视窗误标为手动", () => {
    const chart = {
      setOption: vi.fn(),
      dispatchAction: vi.fn(),
      resize: vi.fn(),
      dispose: vi.fn(),
      on: vi.fn(),
      off: vi.fn(),
    };
    let dataZoomHandler: ((event: { start: number; end: number }) => void) | undefined;
    chart.on.mockImplementation((event, handler) => {
      if (event === "datazoom") dataZoomHandler = handler;
    });
    chart.setOption.mockImplementation((option) => {
      const dataZoom = option.dataZoom[0] as { start: number; end: number };
      dataZoomHandler?.({ start: dataZoom.start, end: dataZoom.end });
    });
    vi.mocked(echarts.init).mockReturnValue(chart as never);
    const { rerender } = render(createElement(KlineChart, { series: makeBars(59) }));

    rerender(createElement(KlineChart, { series: makeBars(120) }));

    const refreshedOption = chart.setOption.mock.calls.at(-1)?.[0] as {
      dataZoom: Array<{ start: number; end: number }>;
    };
    expect(refreshedOption.dataZoom[0]).toEqual(expect.objectContaining({ start: 50, end: 100 }));
  });

  test("按钮派发缩放后仅在 ECharts 回发事件时更新可见区间", () => {
    const chart = {
      setOption: vi.fn(),
      dispatchAction: vi.fn(),
      resize: vi.fn(),
      dispose: vi.fn(),
      on: vi.fn(),
      off: vi.fn(),
    };
    vi.mocked(echarts.init).mockReturnValue(chart as never);
    render(createElement(KlineChart, { series: makeBars(120) }));
    const visibleRange = screen.getByLabelText("K 线当前可见区间");

    fireEvent.click(screen.getByRole("button", { name: "放大 K 线" }));

    expect(chart.dispatchAction).toHaveBeenCalledWith(
      expect.objectContaining({ type: "dataZoom", start: 60, end: 90 }),
    );
    expect(visibleRange).toHaveAttribute("data-start", "50");
    expect(visibleRange).toHaveAttribute("data-end", "100");
    expect(visibleRange).toHaveAttribute("data-window", "50");
  });

  test("为每根数据柱提供屏幕阅读器可读摘要", () => {
    const chart = {
      setOption: vi.fn(),
      dispatchAction: vi.fn(),
      resize: vi.fn(),
      dispose: vi.fn(),
      on: vi.fn(),
      off: vi.fn(),
    };
    vi.mocked(echarts.init).mockReturnValue(chart as never);
    render(createElement(KlineChart, {
      series: {
        ...todayBarsFixture,
        items: [{ ...todayBarsFixture.items[0], is_complete: false }],
      },
    }));

    const table = screen.getByRole("table", { name: "K 线数据明细" });
    expect(table).toHaveTextContent("2026-08-04 10:31:00");
    expect(table).toHaveTextContent("1334.20");
    expect(table).toHaveTextContent("109400000.00");
    expect(table).toHaveTextContent("动态柱");
  });
});
