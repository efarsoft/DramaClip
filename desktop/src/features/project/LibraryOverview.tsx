/** 剧库概览细条：剧数/集数/成片数一行汇总，右侧只在有失败任务时给可行动提醒。
 *
 * 计数全部来自现有 Project 与成片账，不引入体积等需要新 RPC 的指标；
 * 成片账缺席时成片数显示「—」，不拿 0 冒充。关闭只在本次挂载生效，
 * 筛选芯片仍保留同一计数，不把异常入口永久藏掉。
 */
import { useState, type ReactElement } from 'react';
import { tokens } from '../../styles/theme';

export interface LibraryOverviewProps {
  readonly dramaCount: number;
  readonly episodeCount: number;
  /** null = 成片账取不到，显示「—」。 */
  readonly workCount: number | null;
  readonly failedCount: number;
  readonly onShowFailed: () => void;
}

function Stat({ value, label }: { readonly value: string; readonly label: string }): ReactElement {
  return (
    <span style={{ display: 'inline-flex', alignItems: 'baseline', gap: 7, color: tokens.textTertiary, fontSize: tokens.text.meta.size }}>
      <b
        style={{
          fontFamily: tokens.fontFamilyMono,
          fontSize: tokens.text.sectionTitle.size,
          fontWeight: 700,
          color: tokens.textPrimary,
        }}
      >
        {value}
      </b>
      {label}
    </span>
  );
}

function Sep(): ReactElement {
  return <span style={{ width: 1, height: 18, background: tokens.borderSecondary, flex: 'none' }} />;
}

export function LibraryOverview({
  dramaCount,
  episodeCount,
  workCount,
  failedCount,
  onShowFailed,
}: LibraryOverviewProps): ReactElement | null {
  const [closed, setClosed] = useState(false);
  if (closed) return null;
  return (
    <div
      data-testid="library-overview"
      style={{
        display: 'flex',
        alignItems: 'center',
        gap: tokens.spaceLg,
        flexWrap: 'wrap',
        padding: '10px 16px',
        border: `1px solid ${tokens.borderSecondary}`,
        borderRadius: tokens.radiusCard,
        background: `linear-gradient(180deg, ${tokens.bgContainer}, ${tokens.bgInput})`,
      }}
    >
      <Stat value={String(dramaCount)} label="部剧" />
      <Sep />
      <Stat value={String(episodeCount)} label="集素材" />
      <Sep />
      <Stat value={workCount === null ? '—' : String(workCount)} label="部成片" />

      <span style={{ marginLeft: 'auto', display: 'inline-flex', alignItems: 'center', gap: tokens.spaceSm }}>
        {failedCount > 0 && (
          <span
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: 8,
              color: tokens.colorError,
              fontSize: tokens.text.meta.size,
              whiteSpace: 'nowrap',
            }}
          >
            <span
              style={{
                width: 7,
                height: 7,
                borderRadius: tokens.radiusChip,
                background: tokens.colorError,
                flex: 'none',
              }}
            />
            {`${String(failedCount)} 部剧有失败任务`}
            <button
              type="button"
              onClick={onShowFailed}
              style={{
                color: tokens.colorError,
                fontWeight: 600,
                fontSize: tokens.text.meta.size,
                padding: '2px 4px',
                cursor: 'pointer',
              }}
            >
              查看
            </button>
          </span>
        )}
        <button
          type="button"
          aria-label="关闭概览条"
          onClick={() => {
            setClosed(true);
          }}
          style={{
            color: tokens.textTertiary,
            padding: '2px 6px',
            borderRadius: tokens.radiusThumb,
            cursor: 'pointer',
            fontSize: tokens.text.meta.size,
          }}
        >
          ✕
        </button>
      </span>
    </div>
  );
}
