/** 纯原片模式的软时长、取材范围和历史避重设置。 */
import { Card, Checkbox, InputNumber, Select } from 'antd';
import type { ReactElement } from 'react';
import { layout, tokens } from '../../styles/theme';
import {
  CUSTOM_DURATION_DEFAULT_S,
  RAW_DURATION_PRESETS,
  type RawClipGeneration,
  type RawSourceMode,
} from './rawClipOptions';

const metaStyle = {
  fontSize: tokens.text.meta.size,
  lineHeight: tokens.text.meta.leading,
  color: tokens.textTertiary,
} as const;

const SOURCE_OPTIONS: readonly { value: RawSourceMode; label: string }[] = [
  { value: 'auto', label: '自动混剪' },
  { value: 'cross', label: '优先跨集' },
  { value: 'single', label: '优先单集高光' },
];

export function RawClipOptionsCard({
  value,
  disabled = false,
  onChange,
}: {
  value: RawClipGeneration;
  disabled?: boolean;
  onChange: (next: RawClipGeneration) => void;
}): ReactElement {
  const presetMatched = RAW_DURATION_PRESETS.some((item) => item.value === value.targetDurationS);
  const durationSelectValue = value.targetDurationS === null
    ? 'auto'
    : presetMatched
      ? value.targetDurationS
      : 'custom';

  return (
    <Card
      size="small"
      title="纯原片取材"
      styles={{
        body: {
          padding: `${String(layout.cardBodyCompact.paddingBlock)}px ${String(layout.cardBodyCompact.paddingInline)}px`,
        },
      }}
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceSm, flexWrap: 'wrap' }}>
        <Select
          aria-label="目标时长"
          size="small"
          style={{ width: 150 }}
          disabled={disabled}
          value={durationSelectValue}
          options={[
            { value: 'auto', label: '不设时长目标' },
            ...RAW_DURATION_PRESETS.map((item) => ({ value: item.value, label: item.label })),
            { value: 'custom', label: '自定义' },
          ]}
          onChange={(next) => {
            if (next === 'auto') onChange({ ...value, targetDurationS: null });
            else if (next === 'custom') {
              onChange({ ...value, targetDurationS: CUSTOM_DURATION_DEFAULT_S });
            } else onChange({ ...value, targetDurationS: Number(next) });
          }}
        />
        {durationSelectValue === 'custom' && (
          <InputNumber
            aria-label="自定义目标秒数"
            size="small"
            min={5}
            max={1800}
            step={5}
            value={value.targetDurationS}
            disabled={disabled}
            suffix="秒"
            onChange={(seconds) => {
              if (typeof seconds === 'number') {
                onChange({ ...value, targetDurationS: Math.round(seconds) });
              }
            }}
          />
        )}

        <Select
          aria-label="取材方式"
          size="small"
          style={{ width: 150 }}
          disabled={disabled}
          value={value.sourceMode}
          options={SOURCE_OPTIONS.map((item) => ({ value: item.value, label: item.label }))}
          onChange={(sourceMode: RawSourceMode) => {
            onChange({ ...value, sourceMode });
          }}
        />

        <Checkbox
          checked={value.avoidHistory}
          disabled={disabled}
          onChange={(event) => {
            onChange({ ...value, avoidHistory: event.target.checked });
          }}
        >
          避开已采用方案的重复片段
        </Checkbox>

        <span style={metaStyle}>时长是软目标，会优先保留完整台词；候选不足时取材策略自动放宽。</span>
      </div>
    </Card>
  );
}
