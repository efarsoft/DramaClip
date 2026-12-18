/** 取材范围卡中的数值参数：前/最近 N 集与集号区间。 */
import { InputNumber } from 'antd';
import type { ReactElement } from 'react';
import { tokens } from '../../styles/theme';
import type { EpisodeScope } from './episodeScope';

const metaStyle = {
  fontSize: tokens.text.meta.size,
  lineHeight: tokens.text.meta.leading,
} as const;

export function EpisodeScopeFields({
  scope,
  maxEpisodeNumber,
  disabled,
  onChange,
}: {
  scope: EpisodeScope;
  maxEpisodeNumber: number;
  disabled: boolean;
  onChange: (scope: EpisodeScope) => void;
}): ReactElement | null {
  if (scope.type === 'first' || scope.type === 'last') {
    return (
      <span style={{ display: 'inline-flex', alignItems: 'center', gap: tokens.spaceXs }}>
        <InputNumber
          size="small"
          min={1}
          max={Math.max(1, maxEpisodeNumber)}
          value={scope.count}
          disabled={disabled}
          style={{ width: 76 }}
          onChange={(value) => {
            onChange({ type: scope.type, count: value ?? undefined });
          }}
        />
        <span style={metaStyle}>集</span>
      </span>
    );
  }

  if (scope.type === 'range') {
    return (
      <span style={{ display: 'inline-flex', alignItems: 'center', gap: tokens.spaceXs }}>
        <InputNumber
          size="small"
          min={1}
          value={scope.start}
          disabled={disabled}
          style={{ width: 76 }}
          onChange={(value) => {
            onChange({ ...scope, start: value ?? undefined });
          }}
        />
        <span style={metaStyle}>至</span>
        <InputNumber
          size="small"
          min={scope.start ?? 1}
          value={scope.end}
          disabled={disabled}
          style={{ width: 76 }}
          onChange={(value) => {
            onChange({ ...scope, end: value ?? undefined });
          }}
        />
        <span style={metaStyle}>集</span>
      </span>
    );
  }

  return null;
}
