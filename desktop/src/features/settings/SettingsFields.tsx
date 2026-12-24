/** 设置分区卡与字段控件：左说明 / 右控件，高级项折叠，条件行随开关展开。 */
import { Button, Input, InputNumber, Select, Switch } from 'antd';
import type { ReactElement } from 'react';
import { PageSection } from '../../components/layout/PageKit';
import { useModeCards } from '../../components/modeMeta';
import type { FieldSpec, SettingsMap } from './sections';
import { joinModeCsv, parseModeCsv } from './modeCsv';
import { switchOn, type SectionVisibility } from './settingsNavigation';

export function SpecSectionCard({
  id,
  title,
  subtitle,
  advancedTitle,
  visibility,
  draft,
  searching,
  onPatch,
}: {
  id: string;
  title: string;
  subtitle?: string;
  advancedTitle?: string;
  visibility: SectionVisibility;
  draft: SettingsMap;
  searching: boolean;
  onPatch: (key: string, value: string) => void;
}): ReactElement {
  return (
    <PageSection id={id} className="dc-set-section" title={title} subtitle={subtitle} dense>
      <div className="dc-card-pad">
        {visibility.normal.map((field, index) => (
          <FieldBlock
            key={field.key ?? `info-${id}-${String(index)}`}
            field={field}
            draft={draft}
            onPatch={onPatch}
          />
        ))}
        {visibility.advanced.length > 0 && (
          <details className="dc-adv" open={searching ? true : undefined}>
            <summary>{advancedTitle ?? '高级选项'}</summary>
            {visibility.advanced.map((field, index) => (
              <FieldBlock
                key={field.key ?? `adv-${id}-${String(index)}`}
                field={field}
                draft={draft}
                onPatch={onPatch}
              />
            ))}
          </details>
        )}
      </div>
    </PageSection>
  );
}

function FieldBlock({
  field,
  draft,
  onPatch,
}: {
  field: FieldSpec;
  draft: SettingsMap;
  onPatch: (key: string, value: string) => void;
}): ReactElement {
  if (field.type === 'info') {
    return (
      <div className="dc-set-note">
        <b>{field.label}：</b>
        {field.help}
      </div>
    );
  }

  const value = field.key !== undefined ? (draft[field.key] ?? '') : '';
  return (
    <div className="dc-set-row" data-search="">
      <div className="dc-set-label">
        {field.label}
        {field.help !== undefined && <small>{field.help}</small>}
      </div>
      <div className="dc-set-right">
        <div
          className={`dc-set-control${field.type === 'switch' ? ' dc-is-switch' : ''}${
            field.type === 'number' ? ' dc-is-num' : ''
          }`}
        >
          <FieldControl field={field} value={value} draft={draft} onPatch={onPatch} />
        </div>
        {field.problem !== undefined && (
          <div className="dc-field-problem">
            <span>{field.problem.text}</span>
            <Button size="small" onClick={field.problem.onRetry}>
              重试
            </Button>
          </div>
        )}
      </div>
    </div>
  );
}

interface ControlProps {
  field: FieldSpec;
  value: string;
  onPatch: (key: string, value: string) => void;
}

function ModeMultiSelectControl({ field, value, onPatch }: ControlProps): ReactElement {
  const cards = useModeCards();
  const options = cards
    .filter((card) => !card.hidden)
    .map((card) => ({ value: card.mode, label: card.label }));
  return (
    <Select
      mode="multiple"
      style={{ minWidth: 280, maxWidth: 380 }}
      placeholder="选择解说模式"
      value={parseModeCsv(value)}
      options={options}
      onChange={(next: unknown) => {
        const modes = Array.isArray(next) ? next.map((item) => String(item)) : [];
        if (field.key !== undefined) onPatch(field.key, joinModeCsv(modes));
      }}
    />
  );
}

function FieldControl({
  field,
  value,
  draft,
  onPatch,
}: {
  field: FieldSpec;
  value: string;
  draft: SettingsMap;
  onPatch: (key: string, value: string) => void;
}): ReactElement {
  const key = field.key ?? '';
  switch (field.type) {
    case 'modeMultiSelect':
      return <ModeMultiSelectControl field={field} value={value} onPatch={onPatch} />;
    case 'number':
      return (
        <InputNumber
          value={value === '' ? null : Number(value)}
          min={field.min}
          max={field.max}
          step={field.step}
          placeholder={field.placeholder}
          onChange={(next) => {
            if (next !== null) onPatch(key, String(next));
            else if (field.allowEmpty) onPatch(key, '');
          }}
        />
      );
    case 'sizePair':
      return (
        <span className="dc-pair">
          <InputNumber
            aria-label={field.label}
            value={value === '' ? null : Number(value)}
            min={field.min}
            max={field.max}
            onChange={(next) => {
              if (next !== null) onPatch(key, String(next));
            }}
          />
          <span className="dc-pair-x">×</span>
          {field.pair !== undefined && (
            <InputNumber
              aria-label={field.pair.ariaLabel}
              value={
                draft[field.pair.key] === '' || draft[field.pair.key] === undefined
                  ? null
                  : Number(draft[field.pair.key])
              }
              min={field.pair.min}
              max={field.pair.max}
              onChange={(next) => {
                if (next !== null && field.pair) onPatch(field.pair.key, String(next));
              }}
            />
          )}
        </span>
      );
    case 'select':
      return (
        <Select
          value={value}
          options={field.options?.(draft).map((option) => ({ ...option }))}
          onChange={(next) => { onPatch(key, next); }}
        />
      );
    case 'switch':
      return (
        <Switch
          aria-label={field.label}
          checked={switchOn(value)}
          onChange={(checked) => { onPatch(key, String(checked)); }}
        />
      );
    case 'password':
      return (
        <Input.Password
          value={value}
          placeholder={field.placeholder}
          onChange={(event) => { onPatch(key, event.target.value); }}
        />
      );
    default:
      return (
        <Input
          value={value}
          placeholder={field.placeholder}
          onChange={(event) => { onPatch(key, event.target.value); }}
        />
      );
  }
}
