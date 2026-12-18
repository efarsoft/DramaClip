/** 应用壳：可展开侧边栏 + 全局顶栏 + 内容区 + 底部状态栏。 */
import { useState, type ReactElement, type ReactNode } from 'react';
import { Outlet } from 'react-router-dom';
import { Rail } from './Rail';
import { StatusBar } from './StatusBar';
import { TitleBar } from './TitleBar';
import './appShell.css';

const COLLAPSE_KEY = 'dramaclip.sidebar-collapsed';

function readCollapsed(): boolean {
  try {
    return window.localStorage.getItem(COLLAPSE_KEY) === '1';
  } catch {
    return false;
  }
}

export function AppLayout({ sidebarCreate }: { sidebarCreate?: ReactNode }): ReactElement {
  const [collapsed, setCollapsed] = useState(readCollapsed);

  const toggleCollapsed = (): void => {
    setCollapsed((prev) => {
      const next = !prev;
      try {
        window.localStorage.setItem(COLLAPSE_KEY, next ? '1' : '0');
      } catch {
        // 偏好写不进本地存储时只影响下次启动，不影响本次折叠。
      }
      return next;
    });
  };

  return (
    <div className={`dc-app${collapsed ? ' is-collapsed' : ''}`}>
      <Rail collapsed={collapsed} onToggle={toggleCollapsed} createAction={sidebarCreate} />
      <div className="dc-main">
        <TitleBar />
        <main className="dc-content">
          <Outlet />
        </main>
        <StatusBar />
      </div>
    </div>
  );
}
