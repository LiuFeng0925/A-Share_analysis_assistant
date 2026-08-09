import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { AppShell } from "./AppShell";

test("左侧菜单在全部股票之后显示关键指标手册入口", () => {
  render(
    <MemoryRouter>
      <AppShell>
        <div>内容</div>
      </AppShell>
    </MemoryRouter>,
  );

  const links = screen.getAllByRole("link");
  expect(links).toHaveLength(2);
  expect(links[0]).toHaveTextContent("全部股票");
  expect(links[1]).toHaveTextContent("关键指标手册");
  expect(screen.queryByText("条件筛选")).not.toBeInTheDocument();
  expect(screen.queryByText("我的关注")).not.toBeInTheDocument();
});
