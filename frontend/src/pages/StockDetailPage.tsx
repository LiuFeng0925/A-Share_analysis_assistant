import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { isAbortError, marketApi } from "../api/client";
import type {
  Adjustment,
  BarPeriod,
  BarRange,
  BarSeries,
  BbiBollIndicator,
  BollIndicator,
  DmiIndicator,
  KdjIndicator,
  MacdIndicator,
  Market,
  MarketSummary,
  PsyIndicator,
  QualityStatus,
  StockQuote,
  StockDetailSnapshot,
  StockDetailUpdate,
} from "../api/types";
import { KlineChart, type BandOverlay } from "../components/KlineChart";
import { usePolling } from "../hooks/usePolling";
import { formatMarketNumber, formatShanghaiDateTime, isFiniteNumber } from "../utils/marketFormat";

interface PeriodOption {
  label: string;
  period: BarPeriod;
  range: BarRange;
  adjustment: Adjustment;
}

const PERIODS = [
  { label: "今日", period: "1m", range: "today", adjustment: "none" },
  { label: "1分", period: "1m", range: "5d", adjustment: "none" },
  { label: "5分", period: "5m", range: "60d", adjustment: "qfq" },
  { label: "15分", period: "15m", range: "60d", adjustment: "qfq" },
  { label: "30分", period: "30m", range: "60d", adjustment: "qfq" },
  { label: "60分", period: "60m", range: "60d", adjustment: "qfq" },
  { label: "日K", period: "1d", range: "60d", adjustment: "qfq" },
  { label: "周K", period: "1w", range: "1y", adjustment: "qfq" },
  { label: "月K", period: "1mo", range: "5y", adjustment: "qfq" },
] as const satisfies readonly PeriodOption[];

const DEFAULT_PERIOD = PERIODS[6];
const MARKETS = new Set<Market>(["SH", "SZ", "BJ"]);
const BAND_OVERLAY_STORAGE_KEY = "stock-detail-band-overlay";
const RECENT_INDICATOR_EVENT_MAX_DAYS = 4;

const BOLL_TAG_LABELS: Record<string, string> = {
  low_squeeze: "低波动收口",
  extreme_squeeze: "极端收口",
  upward_expansion: "向上扩张",
  downward_expansion: "向下扩张",
  upper_breakout: "上轨突破",
  lower_breakdown: "下轨跌破",
  upper_reentry: "回到上轨内",
  lower_reclaim: "收回下轨内",
  walk_upper: "沿上轨运行",
  walk_lower: "沿下轨运行",
  upper_touch_reject: "触及上轨后回落",
  lower_touch_reclaim: "触及下轨后收回",
  squeeze_bullish_above: "收口中轨上阳线",
  squeeze_bearish_below: "收口中轨下阴线",
  uptrend_upper_breakout: "上升趋势突破上轨",
  downtrend_lower_breakdown: "下降趋势跌破下轨",
  uptrend_upper_reentry: "上升趋势回到轨内",
  downtrend_lower_reclaim: "下降趋势收回轨内",
  continue_above_upper: "连续站上上轨",
  continue_below_lower: "连续处于下轨外",
};

const BOLL_TAG_RULES: Record<string, string> = {
  low_squeeze: "触发：BOLL 带宽处于历史低位，说明波动收缩，后续可能等待方向选择。",
  extreme_squeeze: "触发：BOLL 带宽处于极端低位，说明波动极度收缩，但不直接判断方向。",
  upward_expansion: "触发：BOLL 带宽扩大，且中轨/价格结构偏上，说明波动向上扩张。",
  downward_expansion: "触发：BOLL 带宽扩大，且中轨/价格结构偏下，说明波动向下扩张。",
  upper_breakout: "触发：收盘价突破上轨，说明价格短期强于正常波动通道。",
  lower_breakdown: "触发：收盘价跌破下轨，说明价格短期弱于正常波动通道。",
  upper_reentry: "触发：前一周期在上轨外，本周期收回上轨内，说明上方偏离开始收敛。",
  lower_reclaim: "触发：前一周期在下轨外，本周期收回下轨内，说明下方偏离开始收敛。",
  walk_upper: "触发：价格连续贴近或运行在上轨附近，说明强势沿上轨推进。",
  walk_lower: "触发：价格连续贴近或运行在下轨附近，说明弱势沿下轨推进。",
  upper_touch_reject: "触发：触及上轨后收回，说明上轨附近存在短期压制。",
  lower_touch_reclaim: "触发：触及下轨后收回，说明下轨附近存在短期承接。",
  squeeze_bullish_above: "触发：收口阶段，阳线实体完整位于中轨上方，说明收缩后偏多观察。",
  squeeze_bearish_below: "触发：收口阶段，阴线实体完整位于中轨下方，说明收缩后偏空观察。",
  uptrend_upper_breakout: "触发：多头结构中突破上轨，说明趋势上沿继续被打开。",
  downtrend_lower_breakdown: "触发：空头结构中跌破下轨，说明趋势下沿继续被打开。",
  uptrend_upper_reentry: "触发：多头结构中冲出上轨后回到轨内，说明上攻短期降温。",
  downtrend_lower_reclaim: "触发：空头结构中跌出下轨后收回轨内，说明下跌短期降温。",
  continue_above_upper: "触发：连续收盘在上轨外，说明轨外强势延续。",
  continue_below_lower: "触发：连续收盘在下轨外，说明轨外弱势延续。",
};

const BULLISH_BAND_VALUES = new Set([
  "upward_expansion", "upper", "bullish", "rising",
  "upper_breakout", "lower_reclaim", "walk_upper", "lower_touch_reclaim",
  "squeeze_bullish_above", "uptrend_upper_breakout", "downtrend_lower_reclaim", "continue_above_upper",
]);
const BEARISH_BAND_VALUES = new Set([
  "downward_expansion", "lower", "bearish", "falling",
  "lower_breakdown", "upper_reentry", "walk_lower", "upper_touch_reject",
  "squeeze_bearish_below", "downtrend_lower_breakdown", "uptrend_upper_reentry", "continue_below_lower",
]);

function bandTone(value: string | null | undefined) {
  if (value && BULLISH_BAND_VALUES.has(value)) return "is-golden";
  if (value && BEARISH_BAND_VALUES.has(value)) return "is-death";
  return "is-neutral";
}

function asMarket(value: string | undefined): Market | null {
  return value && MARKETS.has(value as Market) ? (value as Market) : null;
}

function formatCompact(value: number | null | undefined) {
  if (!isFiniteNumber(value)) return "—";
  if (Math.abs(value) >= 1_000_000_000_000) return `${formatMarketNumber(value / 1_000_000_000_000, 3)} 万亿`;
  if (Math.abs(value) >= 100_000_000) return `${formatMarketNumber(value / 100_000_000)} 亿`;
  if (Math.abs(value) >= 10_000) return `${formatMarketNumber(value / 10_000)} 万`;
  return formatMarketNumber(value, 0);
}

function movement(value: number | null | undefined) {
  if (!isFiniteNumber(value)) return { className: "", label: "未知", prefix: "" };
  if (value === 0) return { className: "", label: "平盘", prefix: "" };
  return value > 0
    ? { className: "up", label: "上涨", prefix: "+" }
    : { className: "down", label: "下跌", prefix: "" };
}

function IndicatorTag({ label, tone, rule }: { label: string; tone: string; rule: string }) {
  return (
    <strong
      className={`indicator-tag ${tone}`}
      title={rule}
      data-rule-tip={rule}
      tabIndex={0}
    >
      {label}
    </strong>
  );
}

interface IndicatorTagView {
  label: string;
  tone: string;
  rule: string;
}

function formatSigned(value: number | null | undefined, suffix = "") {
  const direction = movement(value);
  return isFiniteNumber(value)
    ? `${direction.prefix}${formatMarketNumber(value)}${suffix}`
    : "—";
}

function qualityMeta(status: QualityStatus | null) {
  const values: Record<QualityStatus, { label: string; className: string }> = {
    ok: { label: "质量正常", className: "is-ok" },
    partial: { label: "数据不完整", className: "is-warning" },
    stale: { label: "数据已过期", className: "is-warning" },
    error: { label: "数据异常", className: "is-error" },
  };
  return status ? values[status] : { label: "质量未知", className: "is-warning" };
}

function zeroAxisLabel(value: MacdIndicator["summary"]["zero_axis"] | undefined) {
  if (value === "above") return "零轴线上";
  if (value === "below") return "零轴线下";
  return "零轴未知";
}

function zeroAxisRule(value: MacdIndicator["summary"]["zero_axis"] | undefined) {
  if (value === "above") return "触发：DIFF 当前大于 0，MACD 运行在零轴线上方，整体动能偏强。";
  if (value === "below") return "触发：DIFF 当前小于 0，MACD 运行在零轴线下方，整体动能偏弱。";
  return "触发：当前 DIFF 与零轴关系暂时无法判断。";
}

function macdSignalTone(value: MacdIndicator["summary"]["signal_type"] | undefined) {
  if (value === "golden_cross") return "is-golden";
  if (value === "death_cross") return "is-death";
  return "is-muted";
}

function macdSignalRule(
  value: MacdIndicator["summary"]["signal_type"] | undefined,
  isRecent: boolean,
) {
  if (!isRecent || value === "none") return "触发：最近 5 个交易日内未出现 DIFF 与 DEA 的有效交叉。";
  if (value === "golden_cross") return "触发：DIFF 上穿 DEA，形成 MACD 金叉，通常代表短期动能转强。";
  if (value === "death_cross") return "触发：DIFF 下穿 DEA，形成 MACD 死叉，通常代表短期动能转弱。";
  return "触发：MACD 交叉信号暂时无法判断。";
}

function divergenceLabel(divergence: MacdIndicator["divergences"][number]) {
  const direction = divergence.direction === "bottom" ? "底背离" : "顶背离";
  const status = divergence.status === "forming" ? "形成中" : "已确认";
  return `${direction}${status}`;
}

function macdDivergenceRule(divergence: MacdIndicator["divergences"][number]) {
  const directionText = divergence.direction === "bottom"
    ? "价格创新低或接近新低，但 DIFF/MACD 动能没有同步走弱，属于偏看涨观察。"
    : "价格创新高或接近新高，但 DIFF/MACD 动能没有同步走强，属于偏看跌观察。";
  const statusText = divergence.status === "forming"
    ? "形成中表示当前背离条件已经出现，但右侧确认柱还未完全走完。"
    : "已确认表示背离点右侧已经完成确认，未再破坏该背离结构。";
  return `触发：${directionText}${statusText}`;
}

function divergenceTone(divergence: MacdIndicator["divergences"][number]) {
  const direction = divergence.direction === "bottom" ? "bullish" : "bearish";
  return `is-${direction}-${divergence.status}`;
}

function divergenceSignalLabel(divergence: MacdIndicator["divergences"][number]) {
  if (divergence.corresponding_signal === "golden_cross") return "已出现金叉";
  if (divergence.corresponding_signal === "death_cross") return "已出现死叉";
  return "尚未出现对应交叉";
}

function divergenceSignalRule(divergence: MacdIndicator["divergences"][number]) {
  if (divergence.corresponding_signal === "golden_cross") return "触发：该背离之后已经出现 DIFF 上穿 DEA 的金叉确认信号。";
  if (divergence.corresponding_signal === "death_cross") return "触发：该背离之后已经出现 DIFF 下穿 DEA 的死叉确认信号。";
  return "触发：该背离之后尚未出现对应的 MACD 交叉信号。";
}

function macdQualityLabel(value: MacdIndicator["summary"]["quality"] | undefined) {
  const labels = {
    ok: "计算正常",
    partial: "盘中动态",
    insufficient: "数据不足",
    error: "计算异常",
  } as const;
  return value ? labels[value] : "等待计算";
}

function kdjZoneLabel(value: KdjIndicator["summary"]["current_zone"] | undefined) {
  if (value === "oversold") return "超卖区";
  if (value === "overbought") return "超买区";
  return null;
}

function kdjZoneRule(value: KdjIndicator["summary"]["current_zone"] | undefined) {
  if (value === "oversold") return "触发：K、D 当前低于 20，进入超卖区，代表短期情绪偏冷。";
  if (value === "overbought") return "触发：K、D 当前高于 80，进入超买区，代表短期情绪偏热。";
  return "触发：K、D 当前未进入超买或超卖区。";
}

function kdjExtremeJLabel(value: number | null | undefined) {
  if (!isFiniteNumber(value)) return null;
  if (value > 100) return "J>100 短期偏热";
  if (value < 0) return "J<0 短期偏冷";
  return null;
}

function kdjExtremeJRule(value: number | null | undefined) {
  if (!isFiniteNumber(value)) return "触发：J 值暂时无法计算。";
  if (value > 100) return "触发：J > 100，短期动能偏热，容易进入冲高后的波动区。";
  if (value < 0) return "触发：J < 0，短期动能偏冷，容易进入杀跌后的修复观察区。";
  return "触发：J 值未进入极端区间。";
}

function kdjSignalZoneLabel(value: KdjIndicator["summary"]["signal_zone"] | undefined) {
  if (value === "low") return "低位";
  if (value === "high") return "高位";
  return null;
}

function kdjSignalRule(
  value: KdjIndicator["summary"]["signal_type"] | undefined,
  isRecent: boolean,
) {
  if (!isRecent || value === "none") return "触发：最近 5 个交易日内未出现 K 线与 D 线的有效交叉。";
  if (value === "golden_cross") return "触发：K 线上穿 D 线，形成 KDJ 金叉，短期动能转强。";
  if (value === "death_cross") return "触发：K 线下穿 D 线，形成 KDJ 死叉，短期动能转弱。";
  return "触发：KDJ 交叉信号暂时无法判断。";
}

function kdjSignalZoneRule(value: KdjIndicator["summary"]["signal_zone"] | undefined) {
  if (value === "low") return "触发：KDJ 交叉发生在低位区，更偏底部修复观察。";
  if (value === "high") return "触发：KDJ 交叉发生在高位区，更偏高位风险观察。";
  return "触发：KDJ 交叉不在明显高位或低位区。";
}

function kdjQualityLabel(value: KdjIndicator["summary"]["quality"] | undefined) {
  const labels = {
    ok: "计算正常",
    partial: "盘中动态",
    insufficient: "数据不足",
    error: "计算异常",
  } as const;
  return value ? labels[value] : "等待计算";
}

function psyQualityLabel(value: PsyIndicator["summary"]["quality"] | undefined) {
  const labels = {
    ok: "计算正常",
    partial: "盘中动态",
    insufficient: "数据不足",
    error: "计算异常",
  } as const;
  return value ? labels[value] : "等待计算";
}

function dmiQualityLabel(value: DmiIndicator["summary"]["quality"] | undefined) {
  const labels = {
    ok: "计算正常",
    partial: "盘中动态",
    insufficient: "数据不足",
    error: "计算异常",
  } as const;
  return value ? labels[value] : "等待计算";
}

function psyZoneLabel(value: PsyIndicator["summary"]["zone"] | undefined) {
  if (value === "above_75") return "PSY ≥ 75 短期偏热";
  if (value === "below_25") return "PSY ≤ 25 短期偏冷";
  return null;
}

function psySignalLabel(value: PsyIndicator["summary"]["signal_type"] | undefined) {
  if (value === "above_75") return "PSY ≥ 75 短期偏热";
  if (value === "below_25") return "PSY ≤ 25 短期偏冷";
  if (value === "cross_up_50") return "PSY 上穿 50 情绪转强";
  if (value === "cross_down_50") return "PSY 下穿 50 情绪转弱";
  return null;
}

function psySignalRule(value: PsyIndicator["summary"]["signal_type"] | undefined) {
  if (value === "above_75") return "触发：PSY ≥ 75，且 PSY 线与 PSYMA 完成交叉，说明短期上涨情绪偏热。";
  if (value === "below_25") return "触发：PSY ≤ 25，且 PSY 线与 PSYMA 完成交叉，说明短期下跌情绪偏冷。";
  if (value === "cross_up_50") return "触发：PSY 上穿 50，多数周期由下跌转为上涨，市场情绪转强。";
  if (value === "cross_down_50") return "触发：PSY 下穿 50，多数周期由上涨转为下跌，市场情绪转弱。";
  return "触发：最近 5 个交易日内未出现 PSY 的有效情绪信号。";
}

function psySignalTone(value: PsyIndicator["summary"]["signal_type"] | undefined) {
  if (value === "above_75") return "is-death";
  if (value === "below_25") return "is-golden";
  if (value === "cross_up_50") return "is-golden";
  if (value === "cross_down_50") return "is-death";
  return "is-muted";
}

function bandPositionLabel(value: BollIndicator["summary"]["position"] | undefined) {
  if (value === "above_upper") return "收盘价在上轨外";
  if (value === "middle_to_upper") return "收盘价在中上轨间";
  if (value === "lower_to_middle") return "收盘价在中下轨间";
  if (value === "below_lower") return "收盘价在下轨外";
  return "位置未知";
}

function bandPositionRule(value: BollIndicator["summary"]["position"] | undefined) {
  if (value === "above_upper") return "触发：收盘价位于上轨上方，说明价格短期强于正常波动通道。";
  if (value === "middle_to_upper") return "触发：收盘价位于中轨与上轨之间，说明价格处于通道偏强区域。";
  if (value === "lower_to_middle") return "触发：收盘价位于下轨与中轨之间，说明价格处于通道偏弱区域。";
  if (value === "below_lower") return "触发：收盘价位于下轨下方，说明价格短期弱于正常波动通道。";
  return "触发：当前收盘价与轨道位置暂时无法判断。";
}

function bandVolatilityLabel(value: BollIndicator["summary"]["volatility"] | undefined) {
  if (value === "low_squeeze") return "低波动收口";
  if (value === "extreme_squeeze") return "极端收口";
  if (value === "upward_expansion") return "向上扩张";
  if (value === "downward_expansion") return "向下扩张";
  return "波动常态";
}

function bandVolatilityRule(value: BollIndicator["summary"]["volatility"] | undefined) {
  if (value && BOLL_TAG_RULES[value]) return BOLL_TAG_RULES[value];
  return "触发：BOLL/BBIBOLL 带宽未进入明显收口或扩张，波动处于常态。";
}

function bbiStructureLabel(value: BbiBollIndicator["summary"]["structure"] | undefined) {
  if (value === "bullish") return "多头结构";
  if (value === "bearish") return "空头结构";
  if (value === "rising_below") return "中轨向上但价在中轨下";
  if (value === "falling_above") return "中轨向下但价在中轨上";
  return "结构不明确";
}

function bbiStructureRule(value: BbiBollIndicator["summary"]["structure"] | undefined) {
  if (value === "bullish") return "触发：价格位于 BBI 中轨上方，且中轨方向向上，说明多头结构占优。";
  if (value === "bearish") return "触发：价格位于 BBI 中轨下方，且中轨方向向下，说明空头结构占优。";
  if (value === "rising_below") return "触发：BBI 中轨向上但收盘价仍在中轨下方，趋势和价格位置存在分歧。";
  if (value === "falling_above") return "触发：BBI 中轨向下但收盘价仍在中轨上方，趋势和价格位置存在分歧。";
  return "触发：BBI 结构暂时不明确。";
}

function bandRunStateLabel(value: BollIndicator["summary"]["run_state"] | undefined) {
  if (value === "upper") return "沿上轨运行";
  if (value === "lower") return "沿下轨运行";
  return "普通运行";
}

function bandRunStateRule(value: BollIndicator["summary"]["run_state"] | undefined) {
  if (value === "upper") return BOLL_TAG_RULES.walk_upper;
  if (value === "lower") return BOLL_TAG_RULES.walk_lower;
  return "触发：价格未持续贴近上轨或下轨，当前属于普通运行。";
}

function bbiDirectionLabel(value: BbiBollIndicator["summary"]["middle_direction"] | undefined) {
  if (value === "rising") return "BBI 中轨向上";
  if (value === "falling") return "BBI 中轨向下";
  return "BBI 中轨方向不明确";
}

function bbiDirectionRule(value: BbiBollIndicator["summary"]["middle_direction"] | undefined) {
  if (value === "rising") return "触发：BBI 中轨连续抬高，说明多周期价格重心上移。";
  if (value === "falling") return "触发：BBI 中轨连续走低，说明多周期价格重心下移。";
  return "触发：BBI 中轨方向暂时不明确。";
}

function latestDistinctBandTags<T extends BollIndicator["tags"][number]>(tags: T[]) {
  const latestByType = new Map<string, T>();
  [...tags]
    .sort((left, right) => right.tag_time.localeCompare(left.tag_time))
    .forEach((tag) => {
      if (!latestByType.has(tag.tag_type)) latestByType.set(tag.tag_type, tag);
    });
  return [...latestByType.values()].slice(0, 3);
}

function bandEventLabel(tagType: string) {
  return BOLL_TAG_LABELS[tagType] ?? tagType;
}

function bandEventRule(tagType: string) {
  return BOLL_TAG_RULES[tagType] ?? "触发：该布林事件来自最近 5 个交易日内的轨道位置或波动变化。";
}

type DmiPointLike = Pick<DmiIndicator["items"][number], "bar_time" | "pdi" | "mdi" | "adx" | "adxr">;
type DmiValueKey = Exclude<keyof DmiPointLike, "bar_time">;

function dmiLatestPoint(indicator: DmiIndicator): DmiPointLike {
  const latestItem = indicator.items.at(-1);
  return latestItem ?? {
    bar_time: indicator.summary.market_time ?? indicator.summary.calculated_at,
    pdi: indicator.summary.pdi,
    mdi: indicator.summary.mdi,
    adx: indicator.summary.adx,
    adxr: indicator.summary.adxr,
  };
}

function dmiSeries(indicator: DmiIndicator): DmiPointLike[] {
  return indicator.items.length > 0
    ? indicator.items.map((item) => ({
        bar_time: item.bar_time,
        pdi: item.pdi,
        mdi: item.mdi,
        adx: item.adx,
        adxr: item.adxr,
      }))
    : [dmiLatestPoint(indicator)];
}

function dmiValue(point: DmiPointLike | undefined, key: DmiValueKey) {
  const value = point?.[key];
  return isFiniteNumber(value) ? value : null;
}

function dmiIsRising(points: DmiPointLike[], key: DmiValueKey) {
  const [first, second, third] = points.slice(-3).map((point) => dmiValue(point, key));
  return first !== null && second !== null && third !== null && third > second && second > first;
}

function dmiIsFalling(points: DmiPointLike[], key: DmiValueKey) {
  const [first, second, third] = points.slice(-3).map((point) => dmiValue(point, key));
  return first !== null && second !== null && third !== null && third < second && second < first;
}

function dmiConsolidationCount(points: DmiPointLike[]) {
  return points.slice(-3).filter((point) => {
    const pdi = dmiValue(point, "pdi");
    const mdi = dmiValue(point, "mdi");
    const adx = dmiValue(point, "adx");
    const adxr = dmiValue(point, "adxr");
    return pdi !== null
      && mdi !== null
      && adx !== null
      && adxr !== null
      && adx < 20
      && adxr < 20
      && Math.abs(pdi - mdi) <= 5;
  }).length;
}

function pushDmiTag(tags: IndicatorTagView[], tag: IndicatorTagView) {
  if (!tags.some((item) => item.label === tag.label)) tags.push(tag);
}

function dmiRule(meaning: string, trendTip: string, calculation: string) {
  return `业务含义：${meaning}；走势提示：${trendTip}；计算规则：${calculation}`;
}

function dmiLatestCross(points: DmiPointLike[]) {
  const previous = points.at(-2);
  const current = points.at(-1);
  const previousPdi = dmiValue(previous, "pdi");
  const previousMdi = dmiValue(previous, "mdi");
  const currentPdi = dmiValue(current, "pdi");
  const currentMdi = dmiValue(current, "mdi");
  if (previousPdi === null || previousMdi === null || currentPdi === null || currentMdi === null) {
    return null;
  }
  if (currentPdi > currentMdi && previousPdi <= previousMdi) return "up";
  if (currentMdi > currentPdi && previousMdi <= previousPdi) return "down";
  return null;
}

function dmiTagsFor(
  indicator: DmiIndicator | null,
  psySummary: PsyIndicator["summary"] | undefined,
): IndicatorTagView[] {
  if (!indicator) {
    return [{ label: "等待计算", tone: "is-muted", rule: "触发：DMI 数据尚未加载完成。" }];
  }
  if (indicator.summary.status === "insufficient" || indicator.summary.quality === "insufficient") {
    return [{ label: "数据不足", tone: "is-muted", rule: "触发：DMI（N=14，M=6）需要足够 K 线周期才能计算 PDI、MDI、ADX、ADXR。" }];
  }

  const points = dmiSeries(indicator);
  const latest = dmiLatestPoint(indicator);
  const pdi = dmiValue(latest, "pdi");
  const mdi = dmiValue(latest, "mdi");
  const adx = dmiValue(latest, "adx");
  const adxr = dmiValue(latest, "adxr");
  if (pdi === null || mdi === null || adx === null || adxr === null) {
    return [{ label: "数据不足", tone: "is-muted", rule: "触发：DMI（N=14，M=6）最新值不完整，暂时无法判断趋势标签。" }];
  }

  const tags: IndicatorTagView[] = [];
  const pdiRising = dmiIsRising(points, "pdi");
  const mdiRising = dmiIsRising(points, "mdi");
  const mdiFalling = dmiIsFalling(points, "mdi");
  const adxRising = dmiIsRising(points, "adx");
  const adxFalling = dmiIsFalling(points, "adx");
  const latestCross = dmiLatestCross(points);

  if (pdi > mdi && pdiRising && adxRising && adx >= 50 && adx > adxr) {
    pushDmiTag(tags, {
      label: "上涨趋势增强",
      tone: "is-golden",
      rule: dmiRule(
        "多方方向占优，并且趋势强度已经进入较强区间。",
        "上涨趋势力量正在增强，但不等同于当前位置一定适合买入，仍需结合价格位置与其他指标。",
        "PDI > MDI；最近3根PDI连续上升2次；最近3根ADX连续上升2次；当前 ADX ≥ 50；当前 ADX > ADXR。",
      ),
    });
  }
  if (mdi > pdi && mdiRising && adxRising && adx >= 50 && adx > adxr) {
    pushDmiTag(tags, {
      label: "下跌趋势增强",
      tone: "is-death",
      rule: dmiRule(
        "空方方向占优，并且趋势强度已经进入较强区间。",
        "下跌趋势力量正在增强，走势偏弱，短线反弹可能仍容易被压制。",
        "MDI > PDI；最近3根MDI连续上升2次；最近3根ADX连续上升2次；当前 ADX ≥ 50；当前 ADX > ADXR。",
      ),
    });
  }
  if (latestCross === "up") {
    pushDmiTag(tags, {
      label: "向上转势观察",
      tone: "is-golden",
      rule: dmiRule(
        "PDI 刚上穿 MDI，多方开始接管方向。",
        "多方开始接管方向，但尚未等同于趋势确认；若后续 ADX 继续抬升并站上强趋势区，信号可信度会更高。",
        "当前 PDI > MDI，且上一根 PDI ≤ MDI。",
      ),
    });
  }
  if (latestCross === "down") {
    pushDmiTag(tags, {
      label: "向下转势观察",
      tone: "is-death",
      rule: dmiRule(
        "MDI 刚上穿 PDI，空方开始接管方向。",
        "空方开始接管方向，但尚未等同于趋势确认；若后续 ADX 继续抬升并站上强趋势区，走势转弱可信度会更高。",
        "当前 MDI > PDI，且上一根 MDI ≤ PDI。",
      ),
    });
  }
  if (dmiConsolidationCount(points) >= 2) {
    pushDmiTag(tags, {
      label: "盘整纠缠",
      tone: "is-neutral",
      rule: dmiRule(
        "多空方向线接近，且趋势强度偏弱。",
        "当前更像无明确趋势或震荡整理，DMI 趋势标签参考价值下降。",
        "最近3根中至少2根同时满足 ADX < 20、ADXR < 20、|PDI-MDI| ≤ 5。",
      ),
    });
  }
  if (adx >= 70 && pdi > mdi && mdi <= 10) {
    pushDmiTag(tags, {
      label: "上涨单边极强",
      tone: "is-golden",
      rule: dmiRule(
        "多方高度占优，空方方向线极低，行情处于非常单边的上涨状态。",
        "趋势可能继续，不代表马上反转；若后续 ADX 回落或 MDI 抬升，再重点观察回调风险。",
        "当前 ADX ≥ 70；当前 PDI > MDI；当前 MDI ≤ 10。",
      ),
    });
  }
  if (adx >= 70 && mdi > pdi && pdi <= 10) {
    pushDmiTag(tags, {
      label: "下跌单边极强",
      tone: "is-death",
      rule: dmiRule(
        "空方高度占优，多方方向线极低，行情处于非常单边的下跌状态。",
        "趋势可能继续，不代表马上反弹；若后续 ADX 回落或 PDI 抬升，再重点观察反弹机会。",
        "当前 ADX ≥ 70；当前 MDI > PDI；当前 PDI ≤ 10。",
      ),
    });
  }
  if (pdi <= 5) {
    pushDmiTag(tags, {
      label: "多方动能极弱",
      tone: "is-death",
      rule: dmiRule(
        "多方方向运动处于极低水平。",
        "不代表马上见底或反弹，只说明当前多方推动力很弱。",
        "当前 PDI ≤ 5。",
      ),
    });
  }
  if (mdi <= 5) {
    pushDmiTag(tags, {
      label: "空方动能极弱",
      tone: "is-golden",
      rule: dmiRule(
        "空方方向运动处于极低水平。",
        "不代表马上见顶或下跌，只说明当前空方推动力很弱。",
        "当前 MDI ≤ 5。",
      ),
    });
  }
  if (
    (psySummary?.zone === "below_25" || psySummary?.signal_type === "below_25")
    && pdi <= 5
    && mdiFalling
    && adxFalling
    && adx < adxr
  ) {
    pushDmiTag(tags, {
      label: "超跌反弹观察",
      tone: "is-golden",
      rule: dmiRule(
        "情绪与多方力量都处于偏弱状态，但空方力量和趋势强度正在减弱。",
        "可观察反弹条件是否继续改善，不代表已经见底或可以直接抄底。",
        "PSY ≤ 25；当前 PDI ≤ 5；最近3根MDI连续下降2次；最近3根ADX连续下降2次；当前 ADX < ADXR。",
      ),
    });
  }

  return tags.length > 0
    ? tags
    : [{ label: "无明显 DMI 标签", tone: "is-muted", rule: dmiRule(
      "当前 DMI 没有触发我们定义的重点状态。",
      "先按无明显趋势信号处理，继续观察 PDI、MDI 交叉和 ADX 强弱变化。",
      "当前 DMI（N=14，M=6）未满足趋势增强、转势观察、单边极强、盘整纠缠、动能极弱或指标联动规则。",
    ) }];
}

function isRecentIndicatorEvent(recentDays: number | null | undefined) {
  return recentDays !== null
    && recentDays !== undefined
    && recentDays >= 0
    && recentDays <= RECENT_INDICATOR_EVENT_MAX_DAYS;
}

function initialBandOverlay(): BandOverlay {
  const saved = window.sessionStorage.getItem(BAND_OVERLAY_STORAGE_KEY);
  return saved === "boll" || saved === "bbiboll" || saved === "none" ? saved : "boll";
}

function periodKey(market: Market, code: string, option: PeriodOption) {
  return `${market}/${code}/${option.period}/${option.range}/${option.adjustment}`;
}

function indicatorPeriodLabel(option: PeriodOption) {
  if (option.label === "今日") return "今日 1分";
  return option.label;
}

function signalTimeValue(value: string | null | undefined, dateOnlyAsClose = false) {
  if (!value) return null;
  const normalized = dateOnlyAsClose && /^\d{4}-\d{2}-\d{2}$/.test(value)
    ? `${value}T15:00:00+08:00`
    : value;
  const timestamp = new Date(normalized).getTime();
  return Number.isNaN(timestamp) ? null : timestamp;
}

function isRecentGolden(signal: "none" | "golden_cross" | "death_cross", days: number | null | undefined) {
  return signal === "golden_cross" && isFiniteNumber(days) && days <= 5;
}

function keyInsightFor(
  option: PeriodOption,
  macdSummary: MacdIndicator["summary"] | undefined,
  kdjSummary: KdjIndicator["summary"] | undefined,
) {
  if (option.period !== "1d" || !macdSummary || !kdjSummary) return null;
  if (!isRecentGolden(macdSummary.signal_type, macdSummary.recent_signal_days)) return null;
  if (!isRecentGolden(kdjSummary.signal_type, kdjSummary.recent_signal_days)) return null;
  const macdSignalTime = signalTimeValue(macdSummary.signal_date, true);
  const kdjSignalTime = signalTimeValue(kdjSummary.signal_time);
  if (macdSignalTime === null || kdjSignalTime === null || kdjSignalTime > macdSignalTime) return null;
  return {
    title: "MACD+KDJ 双金叉",
    detail: "5 日内 KDJ 先金叉，MACD 随后金叉，留意买点形成",
  };
}

function readableError(error: unknown, scope: "股票" | "K 线") {
  const message = error instanceof Error ? error.message : "未知错误";
  return `${scope}加载失败：${message}`;
}

interface DetailCacheEntry {
  snapshot: StockDetailSnapshot;
}

interface DetailInflightEntry {
  promise: Promise<StockDetailSnapshot>;
  controller: AbortController;
  intent: "active" | "prefetch";
}

interface DetailUpdateInflightEntry {
  promise: Promise<void>;
  controller: AbortController;
}

interface LatestQuoteState {
  stock: StockQuote;
  version: string | null;
}

function quoteVersionTime(value: string | null | undefined) {
  if (!value) return Number.NEGATIVE_INFINITY;
  const timestamp = Date.parse(value);
  return Number.isNaN(timestamp) ? Number.NEGATIVE_INFINITY : timestamp;
}

function isOlderDetailUpdate(previous: StockDetailSnapshot, update: StockDetailUpdate) {
  return update.versions.bar < previous.versions.bar
    || update.versions.indicator < previous.versions.indicator
    || quoteVersionTime(update.versions.quote) < quoteVersionTime(previous.versions.quote);
}

function isUnchangedDetailUpdate(previous: StockDetailSnapshot, update: StockDetailUpdate) {
  return update.stock === null
    && update.bars === null
    && update.indicators === null
    && update.versions.quote === previous.versions.quote
    && update.versions.bar === previous.versions.bar
    && update.versions.indicator === previous.versions.indicator
    && update.versions.indicator_source_bar === previous.versions.indicator_source_bar
    && update.status.bars === previous.status.bars
    && update.status.indicators === previous.status.indicators;
}

function mergeBars(previous: BarSeries, update: NonNullable<StockDetailUpdate["bars"]>) {
  if (update.replace_all) return { ...previous, items: [...update.upsert] };
  const byTime = new Map(previous.items.map((item) => [item.bar_time, item]));
  update.upsert.forEach((item) => byTime.set(item.bar_time, item));
  return {
    ...previous,
    items: Array.from(byTime.values()).sort((left, right) => left.bar_time.localeCompare(right.bar_time)),
  };
}

function mergeDetailUpdate(
  previous: StockDetailSnapshot,
  update: StockDetailUpdate,
): StockDetailSnapshot {
  return {
    stock: update.stock ?? previous.stock,
    bars: update.bars ? mergeBars(previous.bars, update.bars) : previous.bars,
    indicators: update.indicators ?? previous.indicators,
    versions: update.versions,
    status: update.status,
  };
}

function StockSwitcher({ onSelect }: { onSelect: (stock: StockQuote) => void }) {
  const [query, setQuery] = useState("");
  const [candidates, setCandidates] = useState<StockQuote[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [activeIndex, setActiveIndex] = useState(-1);
  const [open, setOpen] = useState(false);
  const requestSequence = useRef(0);

  useEffect(() => {
    const keyword = query.trim();
    const sequence = ++requestSequence.current;
    const controller = new AbortController();
    if (!keyword) {
      setCandidates([]);
      setLoading(false);
      setError(null);
      setActiveIndex(-1);
      return () => controller.abort();
    }

    const timer = window.setTimeout(async () => {
      setLoading(true);
      setError(null);
      try {
        const result = await marketApi.getStocks({
          query: keyword,
          page: 1,
          pageSize: 10,
          sortBy: "code",
          sortOrder: "asc",
        }, { signal: controller.signal });
        if (sequence !== requestSequence.current) return;
        setCandidates(result.items);
        setActiveIndex(result.items.length > 0 ? 0 : -1);
        setOpen(true);
      } catch (searchError) {
        if (sequence !== requestSequence.current || isAbortError(searchError)) return;
        setCandidates([]);
        setActiveIndex(-1);
        setError("暂时无法搜索股票，请稍后重试");
        setOpen(true);
      } finally {
        if (sequence === requestSequence.current) setLoading(false);
      }
    }, 220);

    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [query]);

  const selectCandidate = (candidate: StockQuote) => {
    setQuery("");
    setCandidates([]);
    setOpen(false);
    onSelect(candidate);
  };

  const handleKeyDown = (event: React.KeyboardEvent<HTMLInputElement>) => {
    if (event.key === "Escape") {
      setOpen(false);
      return;
    }
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      if (candidates.length === 0) return;
      const direction = event.key === "ArrowDown" ? 1 : -1;
      setActiveIndex((current) => {
        if (current < 0) return direction > 0 ? 0 : candidates.length - 1;
        return (current + direction + candidates.length) % candidates.length;
      });
      setOpen(true);
      return;
    }
    if (event.key === "Enter" && open) {
      const candidate = candidates[activeIndex] ?? candidates[0];
      if (candidate) {
        event.preventDefault();
        selectCandidate(candidate);
      }
    }
  };

  const listboxId = "stock-switcher-options";
  return (
    <div className="stock-switcher">
      <label>
        <span className="sr-only">搜索其他股票</span>
        <input
          role="combobox"
          aria-label="搜索其他股票"
          aria-autocomplete="list"
          aria-controls={listboxId}
          aria-expanded={open && Boolean(query.trim())}
          aria-activedescendant={activeIndex >= 0 ? `stock-switch-option-${activeIndex}` : undefined}
          value={query}
          placeholder="输入代码或名称切换股票"
          onChange={(event) => {
            const nextQuery = event.target.value;
            const hasKeyword = Boolean(nextQuery.trim());
            requestSequence.current += 1;
            setQuery(nextQuery);
            setCandidates([]);
            setActiveIndex(-1);
            setError(null);
            setLoading(hasKeyword);
            setOpen(hasKeyword);
          }}
          onFocus={() => setOpen(Boolean(query.trim()))}
          onKeyDown={handleKeyDown}
        />
      </label>
      {open && query.trim() && (
        <div className="stock-switch-popover">
          {loading ? (
            <span className="stock-switch-state" role="status">正在搜索股票…</span>
          ) : error ? (
            <span className="stock-switch-state is-error" role="alert">{error}</span>
          ) : candidates.length === 0 ? (
            <span className="stock-switch-state">没有匹配的股票</span>
          ) : (
            <ul id={listboxId} role="listbox" aria-label="股票搜索结果">
              {candidates.map((candidate, index) => (
                <li
                  id={`stock-switch-option-${index}`}
                  key={`${candidate.market}-${candidate.code}`}
                  role="option"
                  aria-label={`${candidate.name} ${candidate.code} ${candidate.market}`}
                  aria-selected={activeIndex === index}
                  onMouseEnter={() => setActiveIndex(index)}
                  onMouseDown={(event) => {
                    event.preventDefault();
                    selectCandidate(candidate);
                  }}
                >
                  <strong>{candidate.name}</strong>
                  <span className="data-value">{candidate.code}</span>
                  <small>{candidate.market}</small>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}

export function StockDetailPage() {
  const params = useParams();
  const navigate = useNavigate();
  const market = useMemo(() => asMarket(params.market), [params.market]);
  const code = params.code?.trim() ?? "";
  const [selectedPeriod, setSelectedPeriod] = useState<(typeof PERIODS)[number]>(DEFAULT_PERIOD);
  const [detailSnapshot, setDetailSnapshot] = useState<StockDetailSnapshot | null>(null);
  const [displayedBarsKey, setDisplayedBarsKey] = useState<string | null>(null);
  const [marketSummary, setMarketSummary] = useState<MarketSummary | null>(null);
  const [bandOverlay, setBandOverlay] = useState<BandOverlay>(initialBandOverlay);
  const [barsLoadingKey, setBarsLoadingKey] = useState<string | null>(null);
  const [barsRefreshingKey, setBarsRefreshingKey] = useState<string | null>(null);
  const [stockError, setStockError] = useState<string | null>(null);
  const [macdError, setMacdError] = useState<string | null>(null);
  const [kdjError, setKdjError] = useState<string | null>(null);
  const [psyError, setPsyError] = useState<string | null>(null);
  const [dmiError, setDmiError] = useState<string | null>(null);
  const [bollError, setBollError] = useState<string | null>(null);
  const [bbiBollError, setBbiBollError] = useState<string | null>(null);
  const [barsError, setBarsError] = useState<{ key: string; message: string } | null>(null);
  const [barsRefreshError, setBarsRefreshError] = useState<{ key: string; message: string } | null>(null);
  const summaryRequestSequence = useRef(0);
  const detailCacheRef = useRef(new Map<string, DetailCacheEntry>());
  const detailInflightRef = useRef(new Map<string, DetailInflightEntry>());
  const detailUpdateInflightRef = useRef(new Map<string, DetailUpdateInflightEntry>());
  const detailSnapshotRef = useRef<StockDetailSnapshot | null>(null);
  const latestQuoteRef = useRef<LatestQuoteState | null>(null);
  const selectedBarsKeyRef = useRef<string | null>(null);
  const routeGenerationRef = useRef(0);
  const idleHandleRef = useRef<number | null>(null);
  const idleHandleIsNativeRef = useRef(false);
  const prefetchGenerationRef = useRef(0);
  const mounted = useRef(true);
  const selectedBarsKey = market && code ? periodKey(market, code, selectedPeriod) : null;
  selectedBarsKeyRef.current = selectedBarsKey;

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      routeGenerationRef.current += 1;
      prefetchGenerationRef.current += 1;
      detailInflightRef.current.forEach(({ controller }) => controller.abort());
      detailInflightRef.current.clear();
      detailUpdateInflightRef.current.forEach(({ controller }) => controller.abort());
      detailUpdateInflightRef.current.clear();
    };
  }, []);

  useEffect(() => {
    window.sessionStorage.setItem(BAND_OVERLAY_STORAGE_KEY, bandOverlay);
  }, [bandOverlay]);

  const loadMarketSummary = useCallback(async (signal?: AbortSignal) => {
    const sequence = ++summaryRequestSequence.current;
    try {
      const summary = await marketApi.getSummary({ signal });
      if (mounted.current && sequence === summaryRequestSequence.current) {
        setMarketSummary(summary);
      }
      return summary;
    } catch (error) {
      if (isAbortError(error)) return null;
      return null;
    }
  }, []);

  const clearIndicatorErrors = useCallback(() => {
    setMacdError(null);
    setKdjError(null);
    setPsyError(null);
    setDmiError(null);
    setBollError(null);
    setBbiBollError(null);
  }, []);

  const synchronizeQuote = useCallback((stock: StockQuote, version: string | null) => {
    const current = latestQuoteRef.current;
    const candidateVersion = version ?? stock.captured_at;
    if (!current || quoteVersionTime(candidateVersion) >= quoteVersionTime(current.version)) {
      latestQuoteRef.current = { stock, version: candidateVersion };
    }
    const latest = latestQuoteRef.current ?? { stock, version: candidateVersion };
    latestQuoteRef.current = latest;
    detailCacheRef.current.forEach((entry, key) => {
      detailCacheRef.current.set(key, {
        snapshot: {
          ...entry.snapshot,
          stock: latest.stock,
          versions: { ...entry.snapshot.versions, quote: latest.version },
        },
      });
    });
    return latest;
  }, []);

  const normalizeSnapshotQuote = useCallback((next: StockDetailSnapshot) => {
    const latest = synchronizeQuote(next.stock, next.versions.quote);
    return {
      ...next,
      stock: latest.stock,
      versions: { ...next.versions, quote: latest.version },
    };
  }, [synchronizeQuote]);

  const applyDetailSnapshot = useCallback((key: string, next: StockDetailSnapshot) => {
    const normalized = normalizeSnapshotQuote(next);
    const cached = detailCacheRef.current.get(key);
    if (cached) detailCacheRef.current.set(key, { snapshot: normalized });
    detailSnapshotRef.current = normalized;
    setDetailSnapshot(normalized);
    setDisplayedBarsKey(key);
    setStockError(null);
    setBarsError(null);
    setBarsRefreshError(null);
    clearIndicatorErrors();
  }, [clearIndicatorErrors, normalizeSnapshotQuote]);

  const requestDetail = useCallback((
    option: PeriodOption,
    intent: "active" | "prefetch",
  ) => {
    if (!market || !code) return Promise.reject(new Error("股票参数无效"));
    const key = periodKey(market, code, option);
    const currentInflight = detailInflightRef.current.get(key);
    if (currentInflight) return currentInflight.promise;
    const generation = routeGenerationRef.current;
    const controller = new AbortController();
    const promise = marketApi.getStockDetail({
      market,
      code,
      period: option.period,
      range: option.range,
      adjustment: option.adjustment,
    }, { intent, signal: controller.signal }).then((next) => {
      if (!mounted.current || generation !== routeGenerationRef.current) return next;
      const normalized = normalizeSnapshotQuote(next);
      detailCacheRef.current.set(key, { snapshot: normalized });
      return normalized;
    }).finally(() => {
      const entry = detailInflightRef.current.get(key);
      if (entry?.promise === promise) detailInflightRef.current.delete(key);
    });
    detailInflightRef.current.set(key, { promise, controller, intent });
    return promise;
  }, [code, market, normalizeSnapshotQuote]);

  const mergeUpdateIntoCache = useCallback((key: string, update: StockDetailUpdate) => {
    const current = detailCacheRef.current.get(key);
    if (!current || isOlderDetailUpdate(current.snapshot, update)) return current?.snapshot ?? null;
    if (isUnchangedDetailUpdate(current.snapshot, update)) return current.snapshot;
    const latestQuote = synchronizeQuote(
      update.stock ?? current.snapshot.stock,
      update.versions.quote,
    );
    const refreshedCurrent = detailCacheRef.current.get(key);
    if (!refreshedCurrent) return null;
    const merged = mergeDetailUpdate(refreshedCurrent.snapshot, {
      ...update,
      stock: latestQuote.stock,
      versions: { ...update.versions, quote: latestQuote.version },
    });
    detailCacheRef.current.set(key, { snapshot: merged });
    return merged;
  }, [synchronizeQuote]);

  const promotePeriod = useCallback((option: PeriodOption, key: string) => {
    if (!market || !code) return Promise.resolve();
    const currentInflight = detailUpdateInflightRef.current.get(key);
    if (currentInflight) return currentInflight.promise;
    const cached = detailCacheRef.current.get(key);
    if (!cached) return Promise.resolve();
    const generation = routeGenerationRef.current;
    const controller = new AbortController();
    const promise = marketApi.getStockDetailUpdates({
      market,
      code,
      period: option.period,
      range: option.range,
      adjustment: option.adjustment,
    }, cached.snapshot.versions, { signal: controller.signal }).then((update) => {
      if (!mounted.current || generation !== routeGenerationRef.current) return;
      const previous = detailCacheRef.current.get(key)?.snapshot;
      const merged = mergeUpdateIntoCache(key, update);
      if (selectedBarsKeyRef.current === key) {
        if (merged && merged !== previous) applyDetailSnapshot(key, merged);
      }
    }).catch((error) => {
      if (isAbortError(error) || !mounted.current || selectedBarsKeyRef.current !== key) return;
      setBarsRefreshError({
        key,
        message: `自动刷新失败：${error instanceof Error ? error.message : "未知错误"}`,
      });
    }).finally(() => {
      const entry = detailUpdateInflightRef.current.get(key);
      if (entry?.promise === promise) detailUpdateInflightRef.current.delete(key);
    });
    detailUpdateInflightRef.current.set(key, { promise, controller });
    return promise;
  }, [applyDetailSnapshot, code, market, mergeUpdateIntoCache]);

  const cancelIdleWork = useCallback(() => {
    if (idleHandleRef.current === null) return;
    const idleWindow = window as Window & {
      cancelIdleCallback?: (handle: number) => void;
      requestIdleCallback?: (callback: IdleRequestCallback) => number;
    };
    if (idleHandleIsNativeRef.current && idleWindow.cancelIdleCallback) {
      idleWindow.cancelIdleCallback(idleHandleRef.current);
    } else {
      window.clearTimeout(idleHandleRef.current);
    }
    idleHandleRef.current = null;
  }, []);

  const scheduleIdleWork = useCallback((work: () => void) => {
    cancelIdleWork();
    const idleWindow = window as Window & {
      requestIdleCallback?: (callback: IdleRequestCallback) => number;
    };
    if (idleWindow.requestIdleCallback) {
      idleHandleIsNativeRef.current = true;
      idleHandleRef.current = idleWindow.requestIdleCallback(() => {
        idleHandleRef.current = null;
        work();
      });
    } else {
      idleHandleIsNativeRef.current = false;
      idleHandleRef.current = window.setTimeout(() => {
        idleHandleRef.current = null;
        work();
      }, 250);
    }
  }, [cancelIdleWork]);

  const startPrefetch = useCallback((routeGeneration: number) => {
    const prefetchGeneration = ++prefetchGenerationRef.current;
    const queue: PeriodOption[] = [PERIODS[6], PERIODS[4], PERIODS[3], PERIODS[2], PERIODS[5]];
    let cursor = 0;
    const scheduleNext = () => {
      if (
        !mounted.current
        || routeGeneration !== routeGenerationRef.current
        || prefetchGeneration !== prefetchGenerationRef.current
        || !market
        || !code
      ) return;
      let option: PeriodOption | undefined;
      while (cursor < queue.length && !option) {
        const candidate = queue[cursor++];
        const key = periodKey(market, code, candidate);
        if (!detailCacheRef.current.has(key)) option = candidate;
      }
      if (!option) return;
      scheduleIdleWork(() => {
        void requestDetail(option!, "prefetch")
          .catch(() => undefined)
          .finally(scheduleNext);
      });
    };
    scheduleNext();
  }, [code, market, requestDetail, scheduleIdleWork]);

  const activatePeriod = useCallback((option: PeriodOption, force = false) => {
    if (!market || !code) return;
    const key = periodKey(market, code, option);
    selectedBarsKeyRef.current = key;
    setSelectedPeriod(option as (typeof PERIODS)[number]);
    setBarsError((current) => current?.key === key ? null : current);
    setBarsRefreshError((current) => current?.key === key ? null : current);
    clearIndicatorErrors();
    const cached = force ? undefined : detailCacheRef.current.get(key);
    if (cached) {
      applyDetailSnapshot(key, cached.snapshot);
      setBarsLoadingKey(null);
      setBarsRefreshingKey(null);
      void promotePeriod(option, key);
      return;
    }
    const reusingPrefetch = detailInflightRef.current.get(key)?.intent === "prefetch";
    const generation = routeGenerationRef.current;
    const keepsCurrentChart = detailSnapshotRef.current !== null;
    if (keepsCurrentChart) setBarsRefreshingKey(key);
    else setBarsLoadingKey(key);
    void requestDetail(option, "active").then((next) => {
      if (
        !mounted.current
        || generation !== routeGenerationRef.current
        || selectedBarsKeyRef.current !== key
      ) return;
      applyDetailSnapshot(key, next);
      if (reusingPrefetch) void promotePeriod(option, key);
      if (!keepsCurrentChart) startPrefetch(generation);
    }).catch((error) => {
      if (
        isAbortError(error)
        || !mounted.current
        || generation !== routeGenerationRef.current
        || selectedBarsKeyRef.current !== key
      ) return;
      const message = readableError(error, "K 线");
      if (keepsCurrentChart) {
        setBarsRefreshError({ key, message: `刷新失败：${message}` });
      } else {
        setStockError(readableError(error, "股票"));
        setBarsError({ key, message });
      }
    }).finally(() => {
      if (mounted.current && generation === routeGenerationRef.current) {
        setBarsLoadingKey((current) => current === key ? null : current);
        setBarsRefreshingKey((current) => current === key ? null : current);
      }
    });
  }, [applyDetailSnapshot, clearIndicatorErrors, code, market, promotePeriod, requestDetail, startPrefetch]);

  const loadStock = useCallback(() => {
    activatePeriod(selectedPeriod, true);
  }, [activatePeriod, selectedPeriod]);

  const loadBars = useCallback(() => {
    activatePeriod(selectedPeriod, true);
  }, [activatePeriod, selectedPeriod]);

  useEffect(() => {
    cancelIdleWork();
    prefetchGenerationRef.current += 1;
    detailInflightRef.current.forEach(({ controller }) => controller.abort());
    detailInflightRef.current.clear();
    detailUpdateInflightRef.current.forEach(({ controller }) => controller.abort());
    detailUpdateInflightRef.current.clear();
    detailCacheRef.current.clear();
    latestQuoteRef.current = null;
    const generation = ++routeGenerationRef.current;
    detailSnapshotRef.current = null;
    setDetailSnapshot(null);
    setDisplayedBarsKey(null);
    setStockError(null);
    setBarsError(null);
    setBarsRefreshError(null);
    clearIndicatorErrors();
    setSelectedPeriod(DEFAULT_PERIOD);
    if (!market || !code) return;
    const key = periodKey(market, code, DEFAULT_PERIOD);
    selectedBarsKeyRef.current = key;
    setBarsLoadingKey(key);
    const summaryController = new AbortController();
    void loadMarketSummary(summaryController.signal);
    void requestDetail(DEFAULT_PERIOD, "active").then((next) => {
      if (
        !mounted.current
        || generation !== routeGenerationRef.current
        || selectedBarsKeyRef.current !== key
      ) return;
      applyDetailSnapshot(key, next);
      startPrefetch(generation);
    }).catch((error) => {
      if (isAbortError(error) || !mounted.current || generation !== routeGenerationRef.current) return;
      setStockError(readableError(error, "股票"));
      setBarsError({ key, message: readableError(error, "K 线") });
    }).finally(() => {
      if (mounted.current && generation === routeGenerationRef.current) {
        setBarsLoadingKey((current) => current === key ? null : current);
      }
    });
    return () => {
      summaryController.abort();
      cancelIdleWork();
      prefetchGenerationRef.current += 1;
      detailInflightRef.current.forEach(({ controller }) => controller.abort());
      detailInflightRef.current.clear();
      detailUpdateInflightRef.current.forEach(({ controller }) => controller.abort());
      detailUpdateInflightRef.current.clear();
    };
  }, [applyDetailSnapshot, cancelIdleWork, clearIndicatorErrors, code, loadMarketSummary, market, requestDetail, startPrefetch]);

  const pollDetail = useCallback(async (signal: AbortSignal) => {
    if (!market || !code) return;
    const key = selectedBarsKeyRef.current;
    if (!key) return;
    const generation = routeGenerationRef.current;
    const cached = detailCacheRef.current.get(key);
    if (!cached) return;
    const option = PERIODS.find((candidate) => periodKey(market, code, candidate) === key);
    if (!option) return;
    try {
      const update = await marketApi.getStockDetailUpdates({
        market,
        code,
        period: option.period,
        range: option.range,
        adjustment: option.adjustment,
      }, cached.snapshot.versions, { signal });
      if (!mounted.current || generation !== routeGenerationRef.current) return;
      const previous = detailCacheRef.current.get(key)?.snapshot;
      const merged = mergeUpdateIntoCache(key, update);
      if (selectedBarsKeyRef.current === key) {
        setBarsRefreshError((current) => current?.key === key ? null : current);
        if (merged && merged !== previous) applyDetailSnapshot(key, merged);
      }
    } catch (error) {
      if (isAbortError(error) || !mounted.current || selectedBarsKeyRef.current !== key) return;
      setBarsRefreshError({
        key,
        message: `自动刷新失败：${error instanceof Error ? error.message : "未知错误"}`,
      });
    }
  }, [applyDetailSnapshot, code, market, mergeUpdateIntoCache]);

  usePolling(pollDetail, 60_000, {
    enabled: Boolean(market && code),
    immediate: false,
  });

  const stock = detailSnapshot?.stock ?? null;
  const bars = detailSnapshot?.bars ?? null;
  const macd = detailSnapshot?.indicators.macd ?? null;
  const kdj = detailSnapshot?.indicators.kdj ?? null;
  const psy = detailSnapshot?.indicators.psy ?? null;
  const dmi = detailSnapshot?.indicators.dmi ?? null;
  const boll = detailSnapshot?.indicators.boll ?? null;
  const bbiBoll = detailSnapshot?.indicators.bbiboll ?? null;
  const stockLoading = !detailSnapshot && barsLoadingKey === selectedBarsKey;
  const indicatorLoading = !detailSnapshot && barsLoadingKey === selectedBarsKey;
  const macdLoading = indicatorLoading;
  const kdjLoading = indicatorLoading;
  const psyLoading = indicatorLoading;
  const dmiLoading = indicatorLoading;
  const bollLoading = indicatorLoading;
  const bbiBollLoading = indicatorLoading;

  if (!market || !code) {
    return (
      <section className="stock-detail-page">
        <div className="detail-route-error" role="alert">
          <strong>股票市场参数无效</strong>
          <p>请返回全部股票，并从列表进入有效的沪、深、北市场股票。</p>
          <Link to="/">返回全部股票</Link>
        </div>
      </section>
    );
  }

  const change = movement(stock?.change_percent);
  const changeAmount = movement(stock?.change_amount);
  const changePercent = movement(stock?.change_percent);
  const quality = qualityMeta(stock?.quality_status ?? null);
  const marketStatus = marketSummary?.market_status === "open"
    ? { label: "开市（交易中）", className: "is-open" }
    : marketSummary?.market_status === "closed"
      ? { label: "闭市（已收盘）", className: "is-closed" }
      : { label: "市场状态确认中", className: "is-pending" };
  const renderedPeriod = market && displayedBarsKey
    ? PERIODS.find((option) => periodKey(market, code, option) === displayedBarsKey) ?? selectedPeriod
    : selectedPeriod;
  const visibleBars = bars;
  const matchingBarsError = barsError?.key === selectedBarsKey ? barsError.message : null;
  const matchingRefreshError = barsRefreshError?.key === selectedBarsKey
    ? barsRefreshError.message
    : null;
  const barsLoading = barsLoadingKey === selectedBarsKey
    || (!visibleBars && !matchingBarsError);
  const barsRefreshing = barsRefreshingKey === selectedBarsKey
    || detailSnapshot?.status.bars === "refreshing";
  const indicatorsAreRefreshing = detailSnapshot?.status.indicators === "refreshing";
  const indicatorSourceIsLagging = Boolean(
    detailSnapshot
    && detailSnapshot.versions.indicator_source_bar < detailSnapshot.versions.bar,
  );
  const indicatorRefreshLabel = indicatorsAreRefreshing
    ? "正在更新"
    : indicatorSourceIsLagging
      ? "来源延迟"
      : null;
  const latestBar = visibleBars?.items.at(-1);
  const latestDailyBar = visibleBars?.period === "1d" ? latestBar : undefined;
  const quoteOpenPrice = stock?.open_price ?? latestDailyBar?.open_price ?? null;
  const quoteHighPrice = stock?.high_price ?? latestDailyBar?.high_price ?? null;
  const quoteLowPrice = stock?.low_price ?? latestDailyBar?.low_price ?? null;
  const matchingMacd = macd?.period === visibleBars?.period ? macd : null;
  const chartMacd = visibleBars && matchingMacd?.period === visibleBars.period ? matchingMacd : null;
  const macdSummary = matchingMacd?.summary;
  const matchingKdj = kdj?.period === visibleBars?.period ? kdj : null;
  const chartKdj = visibleBars && matchingKdj?.period === visibleBars.period ? matchingKdj : null;
  const kdjSummary = matchingKdj?.summary;
  const matchingPsy = psy?.period === visibleBars?.period ? psy : null;
  const chartPsy = visibleBars && matchingPsy?.period === visibleBars.period ? matchingPsy : null;
  const psySummary = matchingPsy?.summary;
  const matchingDmi = dmi?.period === visibleBars?.period ? dmi : null;
  const chartDmi = visibleBars && matchingDmi?.period === visibleBars.period ? matchingDmi : null;
  const dmiSummary = matchingDmi?.summary;
  const matchingBoll = boll?.period === visibleBars?.period ? boll : null;
  const chartBoll = visibleBars && matchingBoll?.period === visibleBars.period ? matchingBoll : null;
  const bollSummary = matchingBoll?.summary;
  const matchingBbiBoll = bbiBoll?.period === visibleBars?.period ? bbiBoll : null;
  const chartBbiBoll = visibleBars && matchingBbiBoll?.period === visibleBars.period ? matchingBbiBoll : null;
  const bbiBollSummary = matchingBbiBoll?.summary;
  const macdSignalIsRecent = macdSummary?.signal_type !== "none"
    && isRecentIndicatorEvent(macdSummary?.recent_signal_days);
  const kdjSignalIsRecent = kdjSummary?.signal_type !== "none"
    && isRecentIndicatorEvent(kdjSummary?.recent_signal_days);
  const psySignalIsRecent = psySummary?.signal_type !== "none"
    && isRecentIndicatorEvent(psySummary?.recent_signal_days);
  const bollRecentTags = latestDistinctBandTags(
    (matchingBoll?.tags ?? []).filter((tag) => isRecentIndicatorEvent(tag.recent_days)),
  );
  const bbiBollRecentTags = latestDistinctBandTags(
    (matchingBbiBoll?.tags ?? []).filter((tag) => isRecentIndicatorEvent(tag.recent_days)),
  );
  const bollRecentTagLabels = new Set(bollRecentTags.map((tag) => bandEventLabel(tag.tag_type)));
  const bbiBollRecentTagLabels = new Set(
    bbiBollRecentTags.map((tag) => bandEventLabel(tag.tag_type)),
  );
  const kdjSignalPoint = matchingKdj?.items.find(
    (item) => item.bar_time === kdjSummary?.signal_time,
  );
  const kdjSignalIsIntraday = Boolean(
    kdjSummary?.signal_time && (kdjSignalPoint?.is_intraday ?? kdjSummary.is_intraday),
  );
  const extremeJLabel = kdjExtremeJLabel(kdjSummary?.j_value);
  const kdjZone = kdjZoneLabel(kdjSummary?.current_zone);
  const psySignal = psySignalIsRecent ? psySignalLabel(psySummary?.signal_type) : null;
  const dmiTags = dmiTagsFor(matchingDmi, psySummary);
  const keyInsight = keyInsightFor(renderedPeriod, macdSummary, kdjSummary);
  const kdjSignalZone = kdjSignalIsRecent
    ? kdjSignalZoneLabel(kdjSummary?.signal_zone)
    : null;
  const recentMacdDivergences = renderedPeriod.period === "1d"
    ? [...(matchingMacd?.divergences ?? [])]
        .filter((divergence) => isRecentIndicatorEvent(divergence.recent_days))
        .sort((left, right) => right.pivot_time.localeCompare(left.pivot_time))
    : [];
  const quoteFields = [
    { label: "最新价", value: formatMarketNumber(stock?.latest_price), className: change.className },
    { label: "涨跌额", value: formatSigned(stock?.change_amount), className: changeAmount.className, direction: changeAmount.label },
    { label: "涨跌幅", value: formatSigned(stock?.change_percent, "%"), className: changePercent.className, direction: changePercent.label },
    { label: "今日开盘", value: formatMarketNumber(quoteOpenPrice), className: "" },
    { label: "昨收", value: formatMarketNumber(stock?.previous_close), className: "" },
    { label: "今日最高", value: formatMarketNumber(quoteHighPrice), className: "" },
    { label: "今日最低", value: formatMarketNumber(quoteLowPrice), className: "" },
    { label: "成交量（股）", value: formatCompact(stock?.volume), className: "" },
    { label: "成交额", value: formatCompact(stock?.amount), className: "" },
    { label: "换手率", value: isFiniteNumber(stock?.turnover_rate) ? `${formatMarketNumber(stock.turnover_rate)}%` : "—", className: "" },
    { label: "总市值", value: formatCompact(stock?.total_market_cap), className: "" },
  ];

  return (
    <section className="stock-detail-page">
      <header className="detail-header">
        <div>
          <div className="detail-links">
            <Link to="/">← 返回全部股票</Link>
            <StockSwitcher onSelect={(candidate) => {
              setSelectedPeriod(DEFAULT_PERIOD);
              navigate(`/stocks/${candidate.market}/${candidate.code}`);
            }} />
          </div>
          <span className="page-kicker">STOCK / {market}.{code}</span>
          <h1>{stock?.name ?? (stockLoading ? "正在读取股票…" : `${market}.${code}`)}</h1>
          <p className="stock-code data-value">{market}.{code} · {change.label}</p>
          <div className="detail-data-meta" aria-label="股票数据状态">
            <span>股票快照 {formatShanghaiDateTime(stock?.captured_at)}</span>
            <strong className={quality.className}>{quality.label}</strong>
            <strong className={`detail-market-state ${marketStatus.className}`}>
              {marketStatus.label}
            </strong>
            {marketSummary?.stale && <strong className="is-warning">市场摘要已过期</strong>}
          </div>
        </div>
        {(keyInsight || stockError) && (
          <div className="detail-header-side">
            {keyInsight && (
              <aside className="key-insight-strip" aria-label="关键提示">
                <span>关键提示</span>
                <strong>{keyInsight.title}</strong>
                <small>{keyInsight.detail}</small>
              </aside>
            )}
            {stockError && (
              <div className="stock-error" role="alert">
                <span>{stockError}</span>
                <button type="button" onClick={() => void loadStock()}>重新加载股票</button>
              </div>
            )}
          </div>
        )}
      </header>

      <div className="quote-grid" aria-label="核心行情">
        {quoteFields.map((field) => (
          <div className="quote-item" key={field.label}>
            <span>{field.label}</span>
            <strong className={`data-value ${field.className}`}>{field.value}</strong>
            {field.direction && <small>{field.direction}</small>}
          </div>
        ))}
      </div>

      <div className="detail-workspace">
      <section className="kline-panel" aria-label="K 线行情">
        <div className="period-toolbar">
          <div className="period-tabs" aria-label="K 线周期">
            {PERIODS.map((option) => (
              <button
                type="button"
                key={option.label}
                aria-pressed={selectedPeriod.label === option.label}
                onClick={() => {
                  activatePeriod(option);
                }}
              >
                {option.label}
              </button>
            ))}
          </div>
          <div className="period-caption">
            {selectedPeriod.label === "今日" ? <strong>一分钟一根</strong> : <span>{selectedPeriod.adjustment === "qfq" ? "前复权" : "不复权"}</span>}
            {barsRefreshing && <span role="status">正在刷新 K 线…</span>}
            {matchingRefreshError && <span className="refresh-error" role="alert">{matchingRefreshError}</span>}
          </div>
        </div>
        <div className="band-overlay-toolbar" role="group" aria-label="主图布林线">
          <span>主图叠加</span>
          <button type="button" aria-label="显示 BOLL" aria-pressed={bandOverlay === "boll"} onClick={() => setBandOverlay("boll")}>BOLL</button>
          <button type="button" aria-label="显示 BBIBOLL" aria-pressed={bandOverlay === "bbiboll"} onClick={() => setBandOverlay("bbiboll")}>BBIBOLL</button>
          <button type="button" aria-label="关闭布林线" aria-pressed={bandOverlay === "none"} onClick={() => setBandOverlay("none")}>关闭</button>
          {bandOverlay !== "none" && (
            <div
              className="band-overlay-legend"
              role="group"
              aria-label={`${bandOverlay === "boll" ? "BOLL" : "BBIBOLL"} 三轨图例`}
            >
              <span className="band-legend-item is-upper"><i />上轨</span>
              <span className="band-legend-item is-middle"><i />中轨</span>
              <span className="band-legend-item is-lower"><i />下轨</span>
            </div>
          )}
        </div>

        {latestBar && !matchingBarsError && (
          <div className="ohlc-strip" aria-label="最新一根 K 线">
            <span>开 <b>{formatMarketNumber(latestBar.open_price)}</b></span>
            <span>高 <b>{formatMarketNumber(latestBar.high_price)}</b></span>
            <span>低 <b>{formatMarketNumber(latestBar.low_price)}</b></span>
            <span>收 <b>{formatMarketNumber(latestBar.close_price)}</b></span>
            <span>量 <b>{formatCompact(latestBar.volume)} 股</b></span>
            {!latestBar.is_complete && <strong className="dynamic-bar">动态柱</strong>}
          </div>
        )}

        <div className="chart-state">
          {barsLoading && !visibleBars ? (
            <div className="empty-state" role="status">正在加载 K 线数据…</div>
          ) : matchingBarsError ? (
            <div className="chart-error" role="alert">
              <strong>暂时无法读取 K 线</strong>
              <p>{matchingBarsError}</p>
              <button type="button" onClick={() => void loadBars()}>重新加载 K 线</button>
            </div>
          ) : visibleBars && visibleBars.items.length === 0 ? (
            <div className="empty-state">
              <strong>当前周期暂无 K 线数据</strong>
              <span>可尝试切换其他周期或稍后重试。</span>
            </div>
          ) : visibleBars ? (
            <KlineChart
              series={visibleBars}
              macd={chartMacd}
	              kdj={chartKdj}
	              psy={chartPsy}
	              dmi={chartDmi}
	              boll={chartBoll}
              bbiBoll={chartBbiBoll}
              bandOverlay={bandOverlay}
            />
          ) : null}
        </div>
        <footer className="chart-note">
          <span>拖动图表或底部滑块可缩放查看区间</span>
          <span>红涨绿跌；指标跟随当前周期，BOLL 与 BBIBOLL 可在主图互斥切换</span>
        </footer>
      </section>
      <aside className="indicator-panel" aria-label="技术指标结果">
        <article className="indicator-card">
          <header>
            <div>
              <h2>MACD 指标 · {indicatorPeriodLabel(renderedPeriod)}</h2>
            </div>
            <strong className={`indicator-quality ${macdSummary?.quality ?? "pending"}`}>
              {indicatorRefreshLabel ?? macdQualityLabel(macdSummary?.quality)}
            </strong>
          </header>

          {macdLoading && !matchingMacd ? (
            <div className="indicator-state" role="status">正在计算 MACD…</div>
          ) : macdError && !matchingMacd ? (
            <div className="indicator-state is-error" role="alert">{macdError}</div>
          ) : macdSummary ? (
            <>
              <section className="indicator-result-group" aria-label="MACD 交叉">
                <span>MACD 交叉</span>
                <div className="indicator-result-tags">
                  <IndicatorTag
                    label={macdSignalIsRecent ? macdSummary.recent_signal_label : "近 5 日暂无交叉"}
                    tone={macdSignalIsRecent ? macdSignalTone(macdSummary.signal_type) : "is-muted"}
                    rule={macdSignalRule(macdSummary.signal_type, macdSignalIsRecent)}
                  />
                  <IndicatorTag
                    label={zeroAxisLabel(macdSummary.zero_axis)}
                    tone="is-neutral"
                    rule={zeroAxisRule(macdSummary.zero_axis)}
                  />
                </div>
              </section>
              {recentMacdDivergences.length > 0 && (
                <section className="indicator-result-group" aria-label="MACD 背离">
                  <span>MACD 背离</span>
                  <div className="indicator-divergences">
                    {recentMacdDivergences.map((divergence) => (
                      <div
                        className="indicator-divergence-item"
                        key={`${divergence.direction}-${divergence.pivot_time}-${divergence.detected_at}`}
                      >
                        <IndicatorTag
                          label={divergenceLabel(divergence)}
                          tone={divergenceTone(divergence)}
                          rule={macdDivergenceRule(divergence)}
                        />
                        <IndicatorTag
                          label={divergenceSignalLabel(divergence)}
                          tone={macdSignalTone(divergence.corresponding_signal)}
                          rule={divergenceSignalRule(divergence)}
                        />
                      </div>
                    ))}
                  </div>
                </section>
              )}
              {macdError && <span className="indicator-refresh-note" role="alert">{macdError}</span>}
            </>
          ) : (
            <div className="indicator-state">暂无 MACD 指标</div>
          )}
        </article>
	        <article className="indicator-card kdj-card">
	          <header>
	            <div>
	              <h2>KDJ 指标 · {indicatorPeriodLabel(renderedPeriod)}</h2>
            </div>
            <strong className={`indicator-quality ${kdjSummary?.quality ?? "pending"}`}>
              {indicatorRefreshLabel ?? kdjQualityLabel(kdjSummary?.quality)}
            </strong>
          </header>

          {kdjLoading && !matchingKdj ? (
            <div className="indicator-state" role="status">正在计算 KDJ…</div>
          ) : kdjError && !matchingKdj ? (
            <div className="indicator-state is-error" role="alert">{kdjError}</div>
          ) : kdjSummary ? (
            <>
              <section className="indicator-result-group" aria-label="KDJ 标签">
                <span>KDJ 标签</span>
                <div className="indicator-result-tags">
                  <IndicatorTag
                    label={kdjSignalIsRecent ? kdjSummary.recent_signal_label : "近 5 日暂无交叉"}
                    tone={kdjSignalIsRecent ? macdSignalTone(kdjSummary.signal_type) : "is-muted"}
                    rule={kdjSignalRule(kdjSummary.signal_type, kdjSignalIsRecent)}
                  />
                  {kdjSignalZone && (
                    <IndicatorTag
                      label={kdjSignalZone}
                      tone="is-neutral"
                      rule={kdjSignalZoneRule(kdjSummary.signal_zone)}
                    />
                  )}
                  {kdjZone && (
                    <IndicatorTag
                      label={kdjZone}
                      tone="is-neutral"
                      rule={kdjZoneRule(kdjSummary.current_zone)}
                    />
                  )}
                  {extremeJLabel && (
                    <IndicatorTag
                      label={extremeJLabel}
                      tone="is-neutral"
                      rule={kdjExtremeJRule(kdjSummary.j_value)}
                    />
                  )}
                  {kdjSignalIsRecent && kdjSummary.signal_time && (
                    <>
                      <span className="indicator-meta-text">
                        {formatShanghaiDateTime(kdjSummary.signal_time)}
                      </span>
                      <span className="indicator-meta-text">
                        {kdjSignalIsIntraday ? "盘中动态" : "已确认"}
                      </span>
                    </>
                  )}
                </div>
              </section>
              {kdjError && <span className="indicator-refresh-note" role="alert">{kdjError}</span>}
            </>
          ) : (
	            <div className="indicator-state">暂无 KDJ 指标</div>
	          )}
	        </article>
	        <article className="indicator-card boll-card">
          <header>
            <div>
              <h2>BOLL 指标 · {indicatorPeriodLabel(renderedPeriod)}</h2>
            </div>
            <strong className={`indicator-quality ${bollSummary?.quality ?? "pending"}`}>
              {indicatorRefreshLabel ?? macdQualityLabel(bollSummary?.quality)}
            </strong>
          </header>
          {bollLoading && !matchingBoll ? (
            <div className="indicator-state" role="status">正在计算 BOLL…</div>
          ) : bollError && !matchingBoll ? (
            <div className="indicator-state is-error" role="alert">{bollError}</div>
          ) : bollSummary ? (
            <section className="indicator-result-group" role="group" aria-label="BOLL 标签">
              <span>BOLL 标签</span>
              <div className="indicator-result-tags">
                {!bollRecentTagLabels.has(bandPositionLabel(bollSummary.position)) && (
                  <IndicatorTag
                    label={bandPositionLabel(bollSummary.position)}
                    tone="is-neutral"
                    rule={bandPositionRule(bollSummary.position)}
                  />
                )}
                {!bollRecentTagLabels.has(bandVolatilityLabel(bollSummary.volatility)) && (
                  <IndicatorTag
                    label={bandVolatilityLabel(bollSummary.volatility)}
                    tone={bandTone(bollSummary.volatility)}
                    rule={bandVolatilityRule(bollSummary.volatility)}
                  />
                )}
                {!bollRecentTagLabels.has(bandRunStateLabel(bollSummary.run_state)) && (
                  <IndicatorTag
                    label={bandRunStateLabel(bollSummary.run_state)}
                    tone={bandTone(bollSummary.run_state)}
                    rule={bandRunStateRule(bollSummary.run_state)}
                  />
                )}
                {bollRecentTags.map((tag) => (
                  <span className="indicator-event-tag" key={`${tag.tag_type}-${tag.tag_time}`}>
                    <IndicatorTag
                      label={bandEventLabel(tag.tag_type)}
                      tone={bandTone(tag.tag_type)}
                      rule={bandEventRule(tag.tag_type)}
                    />
                    <small>{formatShanghaiDateTime(tag.tag_time)} · {tag.is_intraday ? "盘中动态" : "已确认"}</small>
                  </span>
                ))}
              </div>
              {bollError && <span className="indicator-refresh-note" role="alert">{bollError}</span>}
            </section>
          ) : (
            <div className="indicator-state">暂无 BOLL 指标</div>
          )}
        </article>
        <article className="indicator-card bbiboll-card">
          <header>
            <div>
              <h2>BBIBOLL 指标 · {indicatorPeriodLabel(renderedPeriod)}</h2>
            </div>
            <strong className={`indicator-quality ${bbiBollSummary?.quality ?? "pending"}`}>
              {indicatorRefreshLabel ?? macdQualityLabel(bbiBollSummary?.quality)}
            </strong>
          </header>
          {bbiBollLoading && !matchingBbiBoll ? (
            <div className="indicator-state" role="status">正在计算 BBIBOLL…</div>
          ) : bbiBollError && !matchingBbiBoll ? (
            <div className="indicator-state is-error" role="alert">{bbiBollError}</div>
          ) : bbiBollSummary ? (
            <section className="indicator-result-group" role="group" aria-label="BBIBOLL 标签">
              <span>BBIBOLL 标签</span>
              <div className="indicator-result-tags">
                {!bbiBollRecentTagLabels.has(bandPositionLabel(bbiBollSummary.position)) && (
                  <IndicatorTag
                    label={bandPositionLabel(bbiBollSummary.position)}
                    tone="is-neutral"
                    rule={bandPositionRule(bbiBollSummary.position)}
                  />
                )}
                {!bbiBollRecentTagLabels.has(bbiDirectionLabel(bbiBollSummary.middle_direction)) && (
                  <IndicatorTag
                    label={bbiDirectionLabel(bbiBollSummary.middle_direction)}
                    tone={bandTone(bbiBollSummary.middle_direction)}
                    rule={bbiDirectionRule(bbiBollSummary.middle_direction)}
                  />
                )}
                {!bbiBollRecentTagLabels.has(bbiStructureLabel(bbiBollSummary.structure)) && (
                  <IndicatorTag
                    label={bbiStructureLabel(bbiBollSummary.structure)}
                    tone={bandTone(bbiBollSummary.structure)}
                    rule={bbiStructureRule(bbiBollSummary.structure)}
                  />
                )}
                {!bbiBollRecentTagLabels.has(bandVolatilityLabel(bbiBollSummary.volatility)) && (
                  <IndicatorTag
                    label={bandVolatilityLabel(bbiBollSummary.volatility)}
                    tone={bandTone(bbiBollSummary.volatility)}
                    rule={bandVolatilityRule(bbiBollSummary.volatility)}
                  />
                )}
                {!bbiBollRecentTagLabels.has(bandRunStateLabel(bbiBollSummary.run_state)) && (
                  <IndicatorTag
                    label={bandRunStateLabel(bbiBollSummary.run_state)}
                    tone={bandTone(bbiBollSummary.run_state)}
                    rule={bandRunStateRule(bbiBollSummary.run_state)}
                  />
                )}
                {bbiBollRecentTags.map((tag) => (
                  <span className="indicator-event-tag" key={`${tag.tag_type}-${tag.tag_time}`}>
                    <IndicatorTag
                      label={bandEventLabel(tag.tag_type)}
                      tone={bandTone(tag.tag_type)}
                      rule={bandEventRule(tag.tag_type)}
                    />
                    <small>{formatShanghaiDateTime(tag.tag_time)} · {tag.is_intraday ? "盘中动态" : "已确认"}</small>
                  </span>
                ))}
              </div>
              {bbiBollError && <span className="indicator-refresh-note" role="alert">{bbiBollError}</span>}
            </section>
          ) : (
            <div className="indicator-state">暂无 BBIBOLL 指标</div>
          )}
        </article>
        <article className="indicator-card psy-card">
          <header>
            <div>
              <h2>PSY 指标 · {indicatorPeriodLabel(renderedPeriod)}</h2>
            </div>
            <strong className={`indicator-quality ${psySummary?.quality ?? "pending"}`}>
              {indicatorRefreshLabel ?? psyQualityLabel(psySummary?.quality)}
            </strong>
          </header>

          {psyLoading && !matchingPsy ? (
            <div className="indicator-state" role="status">正在计算 PSY…</div>
          ) : psyError && !matchingPsy ? (
            <div className="indicator-state is-error" role="alert">{psyError}</div>
          ) : psySummary ? (
            <>
              <section className="indicator-result-group" aria-label="PSY 标签">
                <span>PSY 标签</span>
                <div className="indicator-result-tags">
                  <IndicatorTag
                    label={psySignal ?? "近 5 日暂无穿越 50"}
                    tone={psySignal ? psySignalTone(psySummary.signal_type) : "is-muted"}
                    rule={psySignalRule(psySummary.signal_type)}
                  />
                </div>
              </section>
              {psyError && <span className="indicator-refresh-note" role="alert">{psyError}</span>}
            </>
          ) : (
            <div className="indicator-state">暂无 PSY 指标</div>
          )}
        </article>
        <article className="indicator-card dmi-card">
          <header>
            <div>
              <h2>DMI 指标 · {indicatorPeriodLabel(renderedPeriod)}</h2>
            </div>
            <strong className={`indicator-quality ${dmiSummary?.quality ?? "pending"}`}>
              {indicatorRefreshLabel ?? dmiQualityLabel(dmiSummary?.quality)}
            </strong>
          </header>

          {dmiLoading && !matchingDmi ? (
            <div className="indicator-state" role="status">正在计算 DMI…</div>
          ) : dmiError && !matchingDmi ? (
            <div className="indicator-state is-error" role="alert">{dmiError}</div>
          ) : dmiSummary ? (
            <>
              <section className="indicator-result-group" aria-label="DMI 标签">
                <span>DMI 标签</span>
                <div className="indicator-result-tags">
                  {dmiTags.map((tag) => (
                    <IndicatorTag
                      key={tag.label}
                      label={tag.label}
                      tone={tag.tone}
                      rule={tag.rule}
                    />
                  ))}
                </div>
              </section>
              {dmiError && <span className="indicator-refresh-note" role="alert">{dmiError}</span>}
            </>
          ) : (
            <div className="indicator-state">暂无 DMI 指标</div>
          )}
        </article>
        <p className="indicator-disclaimer">
          技术指标仅用于辅助分析，不构成投资建议。
        </p>
      </aside>
      </div>
    </section>
  );
}
