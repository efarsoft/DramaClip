/** 剧库卡/行唯一的主动作按钮：有卡点按 tone 着色，无卡点走中性描边。
 *
 * 海报卡底部行动槽与列表行右侧共用同一枚按钮，避免两处各写一套配色；
 * 颜色全部取 theme token，不在组件内写字面色值。
 */
import type { MouseEvent, ReactElement, ReactNode } from 'react';
import { tokens } from '../../styles/theme';
import type { BlockTone } from '../stages/stageState';

export type DramaActionTone = BlockTone | 'default';

function paletteFor(tone: DramaActionTone): { color: string; background: string } {
  switch (tone) {
    case 'error':
      return { color: tokens.colorError, background: tokens.errorSoft };
    case 'warning':
      return { color: tokens.colorWarning, background: tokens.warningSoft };
    case 'action':
      return { color: tokens.colorInfo, background: tokens.accentSoft };
    default:
      return { color: tokens.textSecondary, background: tokens.bgElevated };
  }
}

export function DramaActionButton({
  tone = 'default',
  children,
  onClick,
}: {
  readonly tone?: DramaActionTone;
  readonly children: ReactNode;
  readonly onClick?: (event: MouseEvent<HTMLButtonElement>) => void;
}): ReactElement {
  const palette = paletteFor(tone);
  return (
    <button
      type="button"
      onClick={onClick}
      style={{
        flexShrink: 0,
        padding: '5px 13px',
        borderRadius: tokens.radiusControl,
        border: `1px solid ${tokens.borderSecondary}`,
        background: palette.background,
        color: palette.color,
        fontSize: tokens.text.meta.size,
        lineHeight: tokens.text.meta.leading,
        fontWeight: 600,
        whiteSpace: 'nowrap',
        cursor: 'pointer',
      }}
    >
      {children}
    </button>
  );
}
