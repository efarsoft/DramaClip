/** 模板策略/质量覆盖编辑区：成本策略键与质量阈值/L2 劝告开关。
 *
 *  只展示该基础模式真正会读的策略键（ModePolicy.costs）；质量覆盖只允许
 *  hook_min_power 自定义强拦线与 L2 advisory_off，L0/L1 规则不可由模板关闭。 */
import { Input, InputNumber, Select } from 'antd';
import type { ReactElement } from 'react';
import type { TemplateBaseInfo } from '@dramaclip/protocol';
import { tokens } from '../../styles/theme';
import type { TemplateQualityDraft } from './modeTemplates';

const META = { fontSize: tokens.text.meta.size, lineHeight: tokens.text.meta.leading } as const;

export function TemplatePolicyFields({
  baseInfo,
  policy,
  quality,
  disabled,
  onPolicy,
  onHook,
  onAdvisoryOff,
}: {
  baseInfo: TemplateBaseInfo | undefined;
  policy: Readonly<Record<string, string>>;
  quality: TemplateQualityDraft;
  disabled: boolean;
  onPolicy: (key: string, value: string) => void;
  onHook: (value: string) => void;
  onAdvisoryOff: (rules: string[]) => void;
}): ReactElement {
  const costKeys = baseInfo?.cost_keys ?? [];
  const l2Rules = baseInfo?.l2_rules ?? [];
  const defaults = baseInfo?.cost_defaults ?? {};
  return (
    <div style={{ display: 'grid', gap: tokens.spaceXs }}>
      <div style={{ ...META, color: tokens.textTertiary, marginTop: tokens.spaceSm }}>
        策略覆盖：只列该模板真正会读的成本参数；空=跟随默认。规划期并入 layer 生效。
      </div>
      {costKeys.length === 0 ? (
        <div style={{ ...META, color: tokens.textTertiary }}>这个基础模式没有可覆盖的成本策略键</div>
      ) : (
        costKeys.map((key) => (
          <div key={key} style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceSm }}>
            <span style={{ width: 260, flexShrink: 0, ...META, color: tokens.textSecondary }}>{key}</span>
            <Input
              size="small"
              style={{ width: 140 }}
              disabled={disabled}
              value={policy[key] ?? ''}
              placeholder={defaults[key] ?? '跟随默认'}
              aria-label={`策略 ${key}`}
              onChange={(event) => { onPolicy(key, event.target.value); }}
            />
          </div>
        ))
      )}
      <div style={{ ...META, color: tokens.textTertiary, marginTop: tokens.spaceSm }}>
        质量覆盖：默认钩子低于 5 分强拦，5–7 分为强化建议；自定义阈值作为该模板的强拦线。L0/L1 规则不可关闭。
      </div>
      <div style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceSm }}>
        <span style={{ width: 260, flexShrink: 0, ...META, color: tokens.textSecondary }}>
          自定义钩子强拦线（1–9）
        </span>
        <InputNumber
          size="small"
          min={1}
          max={9}
          step={0.5}
          disabled={disabled}
          value={quality.hook_min_power === '' ? null : Number(quality.hook_min_power)}
          placeholder="默认强拦 5.0"
          aria-label="自定义钩子强拦线"
          onChange={(next) => { onHook(next === null ? '' : String(next)); }}
        />
      </div>
      <div style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceSm }}>
        <span style={{ width: 260, flexShrink: 0, ...META, color: tokens.textSecondary }}>
          关闭的 L2 劝告规则
        </span>
        <Select
          size="small"
          mode="multiple"
          style={{ flex: 1, minWidth: 200 }}
          disabled={disabled || l2Rules.length === 0}
          value={[...quality.advisory_off]}
          options={l2Rules.map((rule) => ({ value: rule, label: rule }))}
          placeholder={l2Rules.length === 0 ? '该模式没有 L2 劝告项' : '默认全部开启'}
          aria-label="关闭的 L2 劝告规则"
          onChange={onAdvisoryOff}
        />
      </div>
    </div>
  );
}
