/** 首页专用面板：对齐高保真原型的标题、说明、操作槽与紧凑正文节奏。 */
import type { ReactElement, ReactNode } from 'react';

export function HomePanel({
  title,
  subtitle,
  extra,
  children,
}: {
  title: string;
  subtitle?: string;
  extra?: ReactNode;
  children: ReactNode;
}): ReactElement {
  return (
    <section className="dc-panel">
      <header className="dc-panel-head">
        <div className="dc-panel-heading">
          <div className="dc-panel-title">{title}</div>
          {subtitle !== undefined && subtitle !== '' && <div className="dc-panel-sub">{subtitle}</div>}
        </div>
        {extra !== undefined && <div className="dc-panel-extra">{extra}</div>}
      </header>
      <div className="dc-panel-body">{children}</div>
    </section>
  );
}
