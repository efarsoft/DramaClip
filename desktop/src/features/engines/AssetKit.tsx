/** 引擎中心共用小件：状态点/徽标、评级点、分区标题、总览卡壳——生效卡与资产库共用，保证三域同构。 */
import type { ReactElement, ReactNode } from 'react';
import { Button, Card } from 'antd';
import { mixins } from '../../styles/mixins';
import { tokens } from '../../styles/theme';
import { type AssetState, stateLabel } from './assetState';

/** 状态配色：绿只在「校验过 + 自检过」上出现，其余一律不假装（§10.1 就绪口径）。 */
const STATE_TONE: Record<AssetState, string> = {
  ready: tokens.colorSuccess,
  untested: tokens.colorInfo,
  unverified: tokens.colorInfo,
  incomplete: tokens.colorError,
  missing: tokens.colorWarning,
  reserve: tokens.textTertiary,
  unsupported: tokens.textTertiary,
  failed: tokens.colorWarning,
};

export function StateDot({ state }: { state: AssetState }): ReactNode {
  return <span style={mixins.statusDot(STATE_TONE[state])} />;
}

export function StateBadge({
  state,
  note,
  progress,
}: {
  state: AssetState;
  note?: string;
  progress?: number;
}): ReactNode {
  const tone = STATE_TONE[state];
  return (
    <span style={{ display: 'inline-flex', alignItems: 'center', gap: tokens.spaceXs, minWidth: 0 }}>
      <StateDot state={state} />
      <span style={{ fontSize: tokens.text.meta.size, lineHeight: tokens.text.meta.leading, color: tone, flexShrink: 0 }}>
        {progress !== undefined ? `下载中 ${String(Math.floor(progress))}%` : stateLabel(state)}
      </span>
      {note !== undefined && (
        <span
          title={note}
          style={{
            fontSize: tokens.text.badge.size,
            lineHeight: tokens.text.badge.leading,
            color: tokens.textTertiary,
            whiteSpace: 'nowrap',
            overflow: 'hidden',
            textOverflow: 'ellipsis',
          }}
        >
          {note}
        </span>
      )}
    </span>
  );
}

export type PillTone = 'ok' | 'warn' | 'bad' | 'accent' | 'neutral';

const PILL_COLOR: Record<PillTone, { bg: string; fg: string }> = {
  ok: { bg: tokens.successSoft, fg: tokens.colorSuccess },
  warn: { bg: tokens.warningSoft, fg: tokens.colorWarning },
  bad: { bg: tokens.errorSoft, fg: tokens.colorError },
  accent: { bg: tokens.accentSoft, fg: tokens.colorPrimary },
  neutral: { bg: tokens.bgElevated, fg: tokens.textTertiary },
};

/** 标题旁的药丸状态：软底 + 语义字色，可选同色圆点；与原型 .badge 同构。 */
export function TonePill({
  tone,
  dot = false,
  children,
}: {
  tone: PillTone;
  dot?: boolean;
  children: ReactNode;
}): ReactElement {
  const color = PILL_COLOR[tone];
  return (
    <span
      style={{
        display: 'inline-flex',
        alignItems: 'center',
        gap: tokens.spaceXs,
        padding: `2px ${tokens.spaceSm}`,
        borderRadius: tokens.radiusThumb,
        background: color.bg,
        color: color.fg,
        fontSize: tokens.text.badge.size,
        lineHeight: tokens.text.badge.leading,
        whiteSpace: 'nowrap',
        flexShrink: 0,
      }}
    >
      {dot && (
        <span
          aria-hidden
          style={{ width: 6, height: 6, borderRadius: tokens.radiusChip, background: 'currentColor' }}
        />
      )}
      {children}
    </span>
  );
}

export function RatingDots({ label, level }: { label: string; level: number }): ReactNode {  return (
    <span
      style={{ display: 'inline-flex', alignItems: 'center', gap: tokens.spaceXs }}
      title={`${label} ${String(level)}/5`}
    >
      <span style={{ fontSize: tokens.text.badge.size, lineHeight: tokens.text.badge.leading, color: tokens.textTertiary }}>{label}</span>
      {[1, 2, 3, 4, 5].map((i) => (
        <span
          key={i}
          style={{
            width: 5,
            height: 5,
            borderRadius: tokens.radiusDot,
            background: i <= level ? tokens.colorPrimary : tokens.border,
          }}
        />
      ))}
    </span>
  );
}

/** 资产库的分区标题：几件、凭什么这么分、要不要收起，三个分区共用一个摆法。 */
export function GroupHead({
  title,
  count,
  hint,
  collapsible = false,
  open = true,
  onToggle,
}: {
  title: string;
  count: number;
  hint?: string;
  collapsible?: boolean;
  open?: boolean;
  onToggle?: () => void;
}): ReactElement {
  return (
    <div
      style={{
        display: 'flex',
        alignItems: 'baseline',
        gap: tokens.spaceSm,
        marginBottom: tokens.spaceSm,
      }}
    >
      <span style={{ fontSize: tokens.text.meta.size, lineHeight: tokens.text.meta.leading, fontWeight: 600, color: tokens.textSecondary }}>
        {`${title}（${String(count)}）`}
      </span>
      {hint !== undefined && <span style={{ fontSize: tokens.text.badge.size, lineHeight: tokens.text.badge.leading, color: tokens.textTertiary }}>{hint}</span>}
      {collapsible && (
        <Button
          type="text"
          size="small"
          style={{ marginLeft: 'auto', fontSize: tokens.text.badge.size, lineHeight: tokens.text.badge.leading }}
          onClick={onToggle}
        >
          {open ? '收起' : '展开'}
        </Button>
      )}
    </div>
  );
}

/** 总览用的浅色卡壳：可选整卡点击（点对卡即跳对应域）。
 *  `label` 给整卡一个可朗读的动作名；键盘 Enter / Space 与鼠标点击同路。 */
export function SectionCard({
  onClick,
  label,
  children,
}: {
  onClick?: () => void;
  label?: string;
  children: ReactNode;
}): React.ReactElement {
  const interactive = onClick !== undefined;
  return (
    <Card
      size="small"
      hoverable={interactive}
      role={interactive ? 'button' : undefined}
      tabIndex={interactive ? 0 : undefined}
      aria-label={interactive ? label : undefined}
      style={interactive ? { cursor: 'pointer' } : undefined}
      onClick={onClick}
      onKeyDown={
        onClick === undefined
          ? undefined
          : (event) => {
              if (event.key !== 'Enter' && event.key !== ' ') return;
              event.preventDefault();
              onClick();
            }
      }
      styles={{ body: { padding: `${tokens.spaceMd} ${tokens.spaceLg}`, height: '100%' } }}
    >
      {children}
    </Card>
  );
}
