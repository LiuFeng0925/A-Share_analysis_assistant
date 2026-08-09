import { render, screen } from "@testing-library/react";
import { IndicatorManualPage } from "./IndicatorManualPage";

test("手册独立解释 MACD、KDJ、BOLL 和 BBIBOLL 四类关键指标", () => {
  render(<IndicatorManualPage />);

  expect(screen.getByRole("heading", { name: "关键指标介绍手册" })).toBeInTheDocument();
  expect(screen.getByRole("heading", { name: /MACD/ })).toBeInTheDocument();
  expect(screen.getByRole("heading", { name: /KDJ/ })).toBeInTheDocument();
  expect(screen.getByRole("heading", { name: "标准布林线 BOLL" })).toBeInTheDocument();
  expect(screen.getByRole("heading", { name: "多空布林线 BBIBOLL" })).toBeInTheDocument();
  expect(screen.getAllByText("指标本质")).toHaveLength(4);
  expect(screen.getAllByText("计算公式")).toHaveLength(4);
  expect(screen.getAllByText("为什么能说明问题")).toHaveLength(4);
  expect(screen.getAllByText("常见误区")).toHaveLength(4);
  expect(screen.getByText(/MID = MA\(收盘价, 20\)/)).toBeInTheDocument();
  expect(screen.getByText(/BBI = \(MA3 \+ MA6 \+ MA12 \+ MA24\) ÷ 4/)).toBeInTheDocument();
});

test("每个指标都有可识别的图示和系统使用说明", () => {
  render(<IndicatorManualPage />);

  expect(screen.getByRole("img", { name: "MACD 指标图示" })).toBeInTheDocument();
  expect(screen.getByRole("img", { name: "KDJ 指标图示" })).toBeInTheDocument();
  expect(screen.getByRole("img", { name: "布林线指标图示" })).toBeInTheDocument();
  expect(screen.getByRole("img", { name: "多空布林线指标图示" })).toBeInTheDocument();
  expect(screen.getAllByText("系统中怎么用")).toHaveLength(4);
  expect(screen.getAllByText("已接入")).toHaveLength(4);
  expect(screen.getByText(/技术指标仅用于辅助分析/)).toBeInTheDocument();
});
