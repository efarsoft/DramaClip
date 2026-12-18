/** 规划页取材范围卡：只决定本次生成使用哪些已分析集。
 *
 * 刻意不接分析页的 dramaSelection store——那边的勾选语义是“要分析哪些集”，
 * 复用会让“分析任务选择”和“出片素材范围”互相污染。
 */
import { Button, Card, Select } from 'antd';
import { useMemo, useState, type ReactElement } from 'react';
import type { Episode } from '@dramaclip/protocol';
import { layout, tokens } from '../../styles/theme';
import { EpisodeManualModal } from './EpisodeManualModal';
import { EpisodeScopeFields } from './EpisodeScopeFields';
import {
  doneEpisodes,
  episodeIdsForScope,
  hasEpisodeGap,
  scopeProblem,
  scopeSummary,
  type EpisodeScope,
  type EpisodeScopeType,
} from './episodeScope';

const TYPE_OPTIONS: readonly { value: EpisodeScopeType; label: string }[] = [
  { value: 'all', label: '全部已分析集' },
  { value: 'first', label: '前 N 集' },
  { value: 'last', label: '最近 N 集' },
  { value: 'range', label: '指定集数区间' },
  { value: 'manual', label: '手动勾选' },
];

const metaStyle = {
  fontSize: tokens.text.meta.size,
  lineHeight: tokens.text.meta.leading,
} as const;

export function EpisodeScopeCard({
  episodes,
  scope,
  disabled = false,
  continuousModeSelected = false,
  onChange,
}: {
  episodes: readonly Episode[];
  scope: EpisodeScope;
  disabled?: boolean;
  /** 当前勾选了强连续剧情模式（如长剧情）时，提示手动范围中的断点。 */
  continuousModeSelected?: boolean;
  onChange: (scope: EpisodeScope) => void;
}): ReactElement {
  const [manualOpen, setManualOpen] = useState(false);
  const done = useMemo(() => doneEpisodes(episodes), [episodes]);
  const selectedIds = useMemo(() => episodeIdsForScope(episodes, scope), [episodes, scope]);
  const problem = scopeProblem(episodes, scope);
  const pendingCount = episodes.length - done.length;
  const showGapHint = continuousModeSelected && hasEpisodeGap(episodes, selectedIds);

  const changeType = (type: EpisodeScopeType): void => {
    if (type === 'all') {
      onChange({ type });
      return;
    }
    if (type === 'first' || type === 'last') {
      onChange({ type, count: Math.min(10, Math.max(1, done.length)) });
      return;
    }
    if (type === 'range') {
      const end = Math.min(10, Math.max(1, done.at(-1)?.episode_number ?? 1));
      onChange({ type, start: 1, end });
      return;
    }
    onChange({ type, ids: selectedIds });
  };

  return (
    <Card
      size="small"
      title="取材范围"
      styles={{
        body: {
          padding: `${String(layout.cardBodyCompact.paddingBlock)}px ${String(layout.cardBodyCompact.paddingInline)}px`,
        },
      }}
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceSm, flexWrap: 'wrap' }}>
        <Select
          size="small"
          style={{ width: 150 }}
          value={scope.type}
          disabled={disabled || done.length === 0}
          options={TYPE_OPTIONS.map((item) => ({ value: item.value, label: item.label }))}
          onChange={changeType}
        />

        <EpisodeScopeFields
          scope={scope}
          maxEpisodeNumber={done.length}
          disabled={disabled}
          onChange={onChange}
        />

        {scope.type === 'manual' && (
          <Button
            size="small"
            disabled={disabled}
            onClick={() => {
              setManualOpen(true);
            }}
          >
            选择剧集
          </Button>
        )}

        <span
          style={{
            ...metaStyle,
            color: problem !== '' ? tokens.colorWarning : tokens.textTertiary,
          }}
        >
          {problem !== '' ? problem : scopeSummary(episodes, scope)}
        </span>
        {pendingCount > 0 && (
          <span style={{ ...metaStyle, color: tokens.textTertiary }}>
            {String(pendingCount)} 集未完成分析，不可选
          </span>
        )}
      </div>

      {showGapHint && (
        <div style={{ marginTop: tokens.spaceSm, ...metaStyle, color: tokens.colorWarning }}>
          长剧情依赖连续剧集；当前范围存在断点，将按连续块分别规划，或改为一个连续区间。
        </div>
      )}

      <EpisodeManualModal
        open={manualOpen}
        episodes={done}
        selectedIds={selectedIds}
        disabled={disabled}
        onCancel={() => {
          setManualOpen(false);
        }}
        onConfirm={(ids) => {
          onChange({ type: 'manual', ids });
          setManualOpen(false);
        }}
      />
    </Card>
  );
}
