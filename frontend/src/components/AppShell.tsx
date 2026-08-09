import type { PropsWithChildren } from "react";
import { NavLink } from "react-router-dom";

export function AppShell({ children }: PropsWithChildren) {
  const navClassName = ({ isActive }: { isActive: boolean }) => `nav-item${isActive ? " is-active" : ""}`;

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="brand" aria-label="A 股雷达">
          <span className="brand-mark" aria-hidden="true">
            A
          </span>
          <span>A 股雷达</span>
        </div>

        <nav className="primary-nav" aria-label="主导航">
          <span className="nav-label">市场</span>
          <NavLink className={navClassName} end to="/">
            <svg aria-hidden="true" viewBox="0 0 20 20">
              <rect x="2.5" y="2.5" width="6" height="6" rx="1" />
              <rect x="11.5" y="2.5" width="6" height="6" rx="1" />
              <rect x="2.5" y="11.5" width="6" height="6" rx="1" />
              <rect x="11.5" y="11.5" width="6" height="6" rx="1" />
            </svg>
            <span>全部股票</span>
          </NavLink>
          <NavLink className={navClassName} to="/manual">
            <svg aria-hidden="true" viewBox="0 0 20 20">
              <path d="M4 3.8C4 2.8 4.8 2 5.8 2H16v14.2H5.8A1.8 1.8 0 0 0 4 18V3.8Z" />
              <path d="M4 16.2A1.8 1.8 0 0 1 5.8 14.4H16" />
              <path d="M7 5.5h5.8M7 8.2h4.5" />
            </svg>
            <span>关键指标手册</span>
          </NavLink>
        </nav>

        <p className="source-status">
          <span className="live-dot" aria-hidden="true" />
          行情服务状态由后端提供
        </p>
      </aside>

      <main className="workspace">{children}</main>
    </div>
  );
}
