/** 内容骨架（G2）：首载用灰块占位，别整块 `Spin` 闪一下。
 *
 *  只给两处用（音色库列表、概览块）——这一版不为美化改五十个页面。
 *  刻意不做脉冲动画：动效只走 `global.css` 一条基线（§2.3 白名单 + reduced-motion 回即时），
 *  骨架自己再引一套 keyframes 就是第二套动效语言。
 */
import type { ReactElement } from 'react';
import { tokens } from '../styles/theme';

/** 行的宽度：最后一行收窄成 60%，读起来像「还有下文」，不像一整块灰色色块。 */
const LAST_ROW_WIDTH = '60%';

export function SkeletonLines({ rows = 3 }: { rows?: number }): ReactElement {
  return (
    <div
      role="status"
      aria-busy="true"
      style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceSm }}
    >
      {Array.from({ length: rows }, (_unused, index) => (
        <span
          key={String(index)}
          aria-hidden
          style={{
            height: 12,
            borderRadius: tokens.radiusChip,
            background: tokens.bgElevated,
            width: index === rows - 1 ? LAST_ROW_WIDTH : '100%',
          }}
        />
      ))}
    </div>
  );
}
