/** 业务 tab 的统一运行环境落点：只给状态与入口，不重复放安装/修复按钮。 */
import type { ReactElement } from 'react';
import { tokens } from '../../styles/theme';

export function RuntimeNotice({ domain }: { domain: string }): ReactElement {
  return (
    <div
      style={{
        display: 'flex', alignItems: 'center', gap: tokens.spaceSm, flexWrap: 'wrap',
        padding: `${tokens.spaceSm} ${tokens.spaceMd}`, borderRadius: tokens.radiusControl,
        border: `1px solid ${tokens.borderSecondary}`, background: tokens.bgContainer,
        fontSize: tokens.text.meta.size, lineHeight: tokens.text.meta.leading, color: tokens.textTertiary,
      }}
    >
      <span>{domain}运行环境已统一到「运行环境」页签。</span>
      <a href="#/engines/runtime">查看状态 / 安装 / 修复</a>
    </div>
  );
}
