/** 状态芯片（G2 收口）：一个组件管所有「这条东西现在是什么状态」。
 *
 *  四态 = success / warning / error / info，统一「圆角 999 · 11px · 软底 + 同族文字色」。
 *  五处都用它：音色 QC（四态）、概览过期/失败（warning/error）、提示词已改（info）、
 *  人物未命名（warning）、成片自检（success/error/none）。**不要另起红条或绿块**。
 *
 *  variant 只有三种，各自只服务一处语义，别随手加第四种：
 *  - soft（默认）：软底四态，用于「附在内容旁的一句状态」；
 *  - solid：实底，只给自检绿勾——列表上要一眼看见「这条过了」，软底在缩略图上会糊；
 *  - outline：空心描边灰，只给「未测 / 量不到」——不许让它看起来像通过。
 */
import type { CSSProperties, ReactElement, ReactNode } from 'react';
import { Tooltip } from 'antd';
import { tokens } from '../styles/theme';

export type StatusTone = 'success' | 'warning' | 'error' | 'info' | 'none';
export type StatusVariant = 'soft' | 'solid' | 'outline';

/** 同族文字色：软底芯片的字色与点色同源，不另配一套。 */
const TONE_COLOR: Record<StatusTone, string> = {
  success: tokens.colorSuccess,
  warning: tokens.colorWarning,
  error: tokens.colorError,
  info: tokens.colorInfo,
  none: tokens.textTertiary,
};

/** 软底：与文字色同族，透明度 12%（DSS 状态色映射的唯一写法）。 */
const TONE_SOFT: Record<StatusTone, string> = {
  success: tokens.successSoft,
  warning: tokens.warningSoft,
  error: tokens.errorSoft,
  info: tokens.accentSoft,
  none: 'transparent',
};

function chipStyle(tone: StatusTone, variant: StatusVariant): CSSProperties {
  const base: CSSProperties = {
    display: 'inline-flex',
    alignItems: 'center',
    flexShrink: 0,
    fontSize: tokens.text.badge.size,
    lineHeight: tokens.text.badge.leading,
    padding: `${tokens.spaceXs} ${tokens.spaceSm}`,
    borderRadius: tokens.radiusChip,
    whiteSpace: 'nowrap',
  };
  if (variant === 'solid') {
    // 实底只给「通过」；实底红留给删除这类不可逆动作，状态不用它
    return { ...base, background: TONE_COLOR[tone], color: tokens.bgSidebar };
  }
  if (variant === 'outline') {
    return {
      ...base,
      background: 'transparent',
      color: TONE_COLOR[tone],
      border: `1px solid ${tokens.borderSecondary}`,
    };
  }
  return { ...base, background: TONE_SOFT[tone], color: TONE_COLOR[tone] };
}

export function StatusChip({
  tone,
  children,
  variant = 'soft',
  hint,
}: {
  tone: StatusTone;
  children: ReactNode;
  variant?: StatusVariant;
  /** 悬停解释（为什么是这个状态、缺什么）。空串就是没有解释，不挂空 tooltip。 */
  hint?: string;
}): ReactElement {
  const chip = <span style={chipStyle(tone, variant)}>{children}</span>;
  if (hint === undefined || hint === '') {
    return chip;
  }
  return <Tooltip title={hint}>{chip}</Tooltip>;
}
