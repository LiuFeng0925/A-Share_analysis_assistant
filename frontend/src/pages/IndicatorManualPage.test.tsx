import { render, screen } from "@testing-library/react";
import { IndicatorManualPage } from "./IndicatorManualPage";

test("手册解释 MACD、KDJ 和布林线三类关键指标", () => {
  render(<IndicatorManualPage />);

  expect(screen.getByRole("heading", { name: "关键指标介绍手册" })).toBeInTheDocument();
  expect(screen.getByRole("heading", { name: /MACD/ })).toBeInTheDocument();
  expect(screen.getByRole("heading", { name: /KDJ/ })).toBeInTheDocument();
  expect(screen.getByRole("heading", { name: /布林线/ })).toBeInTheDocument();
  expect(screen.getAllByText("指标本质")).toHaveLength(3);
  expect(screen.getAllByText("为什么能说明问题")).toHaveLength(3);
  expect(screen.getAllByText("常见误区")).toHaveLength(3);
});

test("每个指标都有可识别的图示和系统使用说明", () => {
  render(<IndicatorManualPage />);

  expect(screen.getByRole("img", { name: "MACD 指标图示" })).toBeInTheDocument();
  expect(screen.getByRole("img", { name: "KDJ 指标图示" })).toBeInTheDocument();
  expect(screen.getByRole("img", { name: "布林线指标图示" })).toBeInTheDocument();
  expect(screen.getAllByText("系统中怎么用")).toHaveLength(3);
  expect(screen.getByText(/即将接入/)).toBeInTheDocument();
  expect(screen.getByText(/技术指标仅用于辅助分析/)).toBeInTheDocument();
});
