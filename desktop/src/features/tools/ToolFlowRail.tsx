/** 工具箱流程轨：取材 → 转写/校对 → 配音 → 导出。
 * 仅表达当前稿件所处阶段并可点击跳转，不做强制向导——三个工具仍可独立使用。 */
import { Fragment, type ReactElement } from 'react';
import { tokens } from '../../styles/theme';

export type ToolFlowStage = 0 | 1 | 2 | 3;

const STEPS: readonly { title: string; sub: string }[] = [
  { title: '提取 / 转写', sub: '本地音视频' },
  { title: '校对改写', sub: '逐句核对 · 改文风' },
  { title: '配音合成', sub: '选音色 · 长文分块' },
  { title: '导出 / 复用', sub: 'SRT · 音频 · 再配音' },
];

export function ToolFlowRail({
  current,
  onSelect,
}: {
  readonly current: ToolFlowStage;
  readonly onSelect: (index: number) => void;
}): ReactElement {
  return (
    <div
      role="group"
      aria-label="文案生产流程"
      style={{
        display: 'flex',
        alignItems: 'center',
        gap: 0,
        border: `1px solid ${tokens.borderSecondary}`,
        borderRadius: tokens.radiusCard,
        background: `linear-gradient(180deg, ${tokens.bgContainer}, ${tokens.bgInput})`,
        padding: `${tokens.spaceMd} ${tokens.spaceLg}`,
      }}
    >
      {STEPS.map((step, index) => {
        const done = index < current;
        const active = index === current;
        return (
          <Fragment key={step.title}>
            <button
              type="button"
              onClick={() => { onSelect(index); }}
              aria-current={active ? 'step' : undefined}
              style={{
                display: 'inline-flex',
                alignItems: 'center',
                gap: 10,
                padding: '2px 4px',
                background: 'transparent',
                border: 0,
                cursor: 'pointer',
                textAlign: 'left',
              }}
            >
              <span
                style={{
                  width: 24,
                  height: 24,
                  borderRadius: tokens.radiusChip,
                  flex: 'none',
                  display: 'grid',
                  placeItems: 'center',
                  fontFamily: tokens.fontFamilyMono,
                  fontSize: tokens.text.badge.size,
                  fontWeight: 700,
                  color: active ? tokens.colorPrimary : done ? tokens.colorSuccess : tokens.textTertiary,
                  background: active
                    ? tokens.accentSoft
                    : done
                      ? tokens.successSoft
                      : tokens.bgInput,
                  border: `1.5px solid ${active ? tokens.colorPrimary : done ? tokens.colorSuccess : tokens.borderSecondary}`,
                }}
              >
                {done ? '✓' : index + 1}
              </span>
              <span style={{ display: 'flex', flexDirection: 'column', lineHeight: 1.25 }}>
                <span
                  style={{
                    fontSize: tokens.text.control.size,
                    fontWeight: active ? 700 : 600,
                    color: active ? tokens.colorPrimary : done ? tokens.textSecondary : tokens.textTertiary,
                  }}
                >
                  {step.title}
                </span>
                <span style={{ fontSize: tokens.text.badge.size, color: tokens.textTertiary }}>{step.sub}</span>
              </span>
            </button>
            {index < STEPS.length - 1 && (
              <span
                style={{
                  flex: 1,
                  minWidth: 24,
                  height: 1.5,
                  margin: `0 ${tokens.spaceMd}`,
                  borderRadius: tokens.radiusDot,
                  background: index < current ? tokens.colorSuccess : tokens.borderSecondary,
                  opacity: index < current ? 0.55 : 1,
                }}
              />
            )}
          </Fragment>
        );
      })}
      <span
        style={{
          marginLeft: tokens.spaceLg,
          fontSize: tokens.text.badge.size,
          color: tokens.textTertiary,
          whiteSpace: 'nowrap',
        }}
      >
        工具可单独使用，文案自动带到下一步
      </span>
    </div>
  );
}
