/** 出片模板的「出片参数」编辑区：方案数 K / 字幕烧录 / BGM / 字幕预设 / 解说风格。
 *
 *  空值一律表示「不覆盖、跟随默认」——只有用户显式设过的键才提交给后端写全局。
 *  字幕预设与风格是数据驱动下拉（选项来自后端列表），不在这里臆造枚举。 */
import { useEffect, useState } from 'react';
import type { ReactElement } from 'react';
import { InputNumber, Select } from 'antd';
import { narrationApi, subtitleApi } from '../../services/client';
import { tokens } from '../../styles/theme';
import { TEMPLATE_PARAM_SPECS } from './modeTemplates';
import type { TemplateParamSpec } from './modeTemplates';

const META = { fontSize: tokens.text.meta.size, lineHeight: tokens.text.meta.leading } as const;
const FOLLOW = { value: '', label: '跟随默认' } as const;
const TOGGLE_OPTIONS = [FOLLOW, { value: 'true', label: '开' }, { value: 'false', label: '关' }] as const;

interface Option {
  readonly value: string;
  readonly label: string;
}

function paramOptions(spec: TemplateParamSpec, presets: readonly Option[], styles: readonly Option[]): Option[] {
  if (spec.kind === 'preset') return [FOLLOW, ...presets];
  if (spec.kind === 'style') return [FOLLOW, ...styles];
  if (spec.kind === 'toggle') return [...TOGGLE_OPTIONS];
  if (spec.kind === 'fixed') return [FOLLOW, ...(spec.options ?? [])];
  return [];
}

export function TemplateParamsFields({
  value,
  disabled,
  onChange,
}: {
  readonly value: Readonly<Partial<Record<string, string>>>;
  readonly disabled: boolean;
  readonly onChange: (key: string, next: string) => void;
}): ReactElement {
  const [presets, setPresets] = useState<readonly Option[]>([]);
  const [styles, setStyles] = useState<readonly Option[]>([]);

  useEffect(() => {
    let alive = true;
    Promise.all([subtitleApi.listPresets(), narrationApi.listStyles()])
      .then(([presetList, styleList]) => {
        if (!alive) return;
        setPresets(presetList.map((item) => ({ value: item.preset_id, label: item.preset_name })));
        setStyles(styleList.map((item) => ({ value: item.style_id, label: item.name })));
      })
      .catch(() => {
        // 列表拉不到：下拉只剩「跟随默认」，不阻断建卡（后端仍会按白名单校验提交的值）
      });
    return () => {
      alive = false;
    };
  }, []);

  return (
    <div style={{ display: 'grid', gap: tokens.spaceXs }}>
      {TEMPLATE_PARAM_SPECS.map((spec) => (
        <div
          key={spec.key}
          style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceSm, paddingBlock: tokens.spaceXs }}
        >
          <span style={{ width: 96, flexShrink: 0, ...META, color: tokens.textTertiary }}>{spec.title}</span>
          {spec.kind === 'number' ? (
            <InputNumber
              size="small"
              min={spec.min ?? 1}
              max={spec.max ?? 10}
              disabled={disabled}
              value={value[spec.key] ? Number(value[spec.key]) : null}
              placeholder="默认"
              style={{ width: 120 }}
              aria-label={spec.title}
              onChange={(next) => {
                onChange(spec.key, next === null ? '' : String(next));
              }}
            />
          ) : (
            <Select
              size="small"
              style={{ width: 200 }}
              disabled={disabled}
              value={value[spec.key] ?? ''}
              aria-label={spec.title}
              options={paramOptions(spec, presets, styles)}
              onChange={(next: string) => {
                onChange(spec.key, next);
              }}
            />
          )}
        </div>
      ))}
      <div style={{ ...META, color: tokens.textTertiary }}>
        套用这张模板会把上面设过的项写进全局出片配置；没设的（跟随默认）不动，可随时「恢复出厂」。
      </div>
    </div>
  );
}
