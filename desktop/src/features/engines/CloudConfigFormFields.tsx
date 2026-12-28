/** 云端配置弹窗的表单字段：渠道模板、连接信息、可输入/可拉取的模型名。 */
import { App as AntdApp, Alert, AutoComplete, Button, Input, Select } from 'antd';
import { useState, type ChangeEvent, type ReactElement } from 'react';
import { engineConfigsApi } from '../../services/client';
import { tokens } from '../../styles/theme';
import type { CloudChannel, CloudModelOption } from './cloudDomains';

export interface FormState {
  readonly name: string;
  readonly base_url: string;
  readonly api_key: string;
  readonly model: string;
}

const PLACEHOLDERS: Record<string, Partial<Record<keyof FormState, string>>> = {
  asr_cloud: {
    name: '如 百炼 ASR',
    base_url:
      '留空走百炼默认端点；业务空间填 https://<WorkspaceId>.cn-beijing.maas.aliyuncs.com/api/v1；兼容端点填 .../v1',
    model: 'qwen-audio-3.1-asr-flash',
  },
  tts_cloud: {
    name: '如 百炼 TTS',
    base_url:
      '留空走百炼默认端点；业务空间填 https://<WorkspaceId>.cn-beijing.maas.aliyuncs.com/api/v1；兼容端点填 .../v1',
    model: 'cosyvoice-v3-flash',
  },
  image: {
    name: '如 百炼视觉理解',
    base_url: 'https://dashscope.aliyuncs.com/compatible-mode/v1',
    model: 'qwen3-vl-plus',
  },
  music_cloud: {
    name: '如 百炼 Fun-Music',
    base_url: 'https://<WorkspaceId>.cn-beijing.maas.aliyuncs.com/api/v1',
    model: 'fun-music-v1',
  },
};

function placeholderFor(domain: string, key: keyof FormState): string {
  return PLACEHOLDERS[domain]?.[key] ?? '';
}

function mergeModelOptions(
  staticOptions: readonly CloudModelOption[],
  fetchedOptions: readonly CloudModelOption[],
  currentModel: string,
): CloudModelOption[] {
  const merged = new Map<string, CloudModelOption>();
  for (const option of [...staticOptions, ...fetchedOptions]) {
    merged.set(option.value, option);
  }
  const model = currentModel.trim();
  if (model !== '' && !merged.has(model)) merged.set(model, { value: model });
  return [...merged.values()];
}

export function CloudConfigFormFields({
  domain,
  draft,
  editingId,
  channels,
  channelId,
  hint,
  onFieldChange,
  onChannelChange,
}: {
  domain: string;
  draft: FormState;
  editingId?: string;
  channels?: readonly CloudChannel[];
  channelId?: string;
  hint: string;
  onFieldChange: (key: keyof FormState, value: string) => void;
  onChannelChange: (channelId: string) => void;
}): ReactElement {
  const selectedChannel = channels?.find((channel) => channel.id === channelId);

  return (
    <>
      {channels !== undefined && channels.length > 0 && (
        <LabeledSelect
          label="渠道"
          value={channelId}
          options={channels.map((channel) => ({ label: channel.label, value: channel.id }))}
          onChange={onChannelChange}
          placeholder="选择渠道协议"
        />
      )}
      <LabeledInput
        label="名称"
        value={draft.name}
        onChange={(event) => {
          onFieldChange('name', event.target.value);
        }}
        placeholder={placeholderFor(domain, 'name')}
      />
      <LabeledInput
        label="API 地址"
        value={draft.base_url}
        onChange={(event) => {
          onFieldChange('base_url', event.target.value);
        }}
        placeholder={placeholderFor(domain, 'base_url')}
      />
      <LabeledInput
        label="API Key"
        type="password"
        value={draft.api_key}
        onChange={(event) => {
          onFieldChange('api_key', event.target.value);
        }}
        placeholder={editingId !== undefined ? '留空即保持库中现值' : 'sk-…'}
      />
      <ModelField
        domain={domain}
        editingId={editingId}
        value={draft.model}
        baseUrl={draft.base_url}
        apiKey={draft.api_key}
        staticOptions={selectedChannel?.models ?? []}
        onChange={(value) => {
          onFieldChange('model', value);
        }}
      />
      {hint !== '' && (
        <span
          style={{
            fontSize: tokens.text.badge.size,
            lineHeight: tokens.text.badge.leading,
            color: tokens.textTertiary,
          }}
        >
          {hint}
        </span>
      )}
    </>
  );
}

function ModelField({
  domain,
  editingId,
  value,
  baseUrl,
  apiKey,
  staticOptions,
  onChange,
}: {
  domain: string;
  editingId?: string;
  value: string;
  baseUrl: string;
  apiKey: string;
  staticOptions: readonly CloudModelOption[];
  onChange: (value: string) => void;
}): ReactElement {
  const { message } = AntdApp.useApp();
  const [fetchedOptions, setFetchedOptions] = useState<readonly CloudModelOption[]>([]);
  const [fetching, setFetching] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const options = mergeModelOptions(staticOptions, fetchedOptions, value);

  const fetchModels = (): void => {
    if (domain === 'music_cloud') return;
    setFetching(true);
    setError(null);
    engineConfigsApi
      .models({ domain, id: editingId, base_url: baseUrl.trim(), api_key: apiKey.trim() })
      .then((res) => {
        if (!res.ok) {
          setError(res.error ?? '模型列表拉取失败，仍可手动输入模型 ID');
          return;
        }
        const nextOptions = res.models.map((model) => ({
          value: model.id,
          label:
            model.name !== undefined && model.name !== '' && model.name !== model.id
              ? `${model.name} · ${model.id}`
              : model.id,
        }));
        setFetchedOptions(nextOptions);
        if (nextOptions.length === 0) message.warning('渠道未返回模型，仍可手动输入模型 ID');
        else message.success(`已获取 ${String(nextOptions.length)} 个模型候选`);
      })
      .catch((reason: unknown) => {
        setError(reason instanceof Error ? reason.message : '模型列表拉取失败');
      })
      .finally(() => {
        setFetching(false);
      });
  };

  return (
    <>
      <label style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceMd }}>
        <FieldLabel>模型名</FieldLabel>
        <div style={{ flex: 1, display: 'flex', gap: tokens.spaceSm }}>
          <AutoComplete
            aria-label="模型名"
            style={{ flex: 1 }}
            value={value}
            options={options}
            onChange={onChange}
            placeholder={placeholderFor(domain, 'model')}
          />
          {domain !== 'music_cloud' && (
            <Button size="small" loading={fetching} onClick={fetchModels}>
              拉取列表
            </Button>
          )}
        </div>
      </label>
      {error !== null && <Alert type="info" showIcon title={error} />}
    </>
  );
}

function FieldLabel({ children }: { children: string }): ReactElement {
  return (
    <span
      style={{
        width: 64,
        flexShrink: 0,
        fontSize: tokens.text.meta.size,
        lineHeight: tokens.text.meta.leading,
        color: tokens.textSecondary,
      }}
    >
      {children}
    </span>
  );
}

function LabeledInput({
  label,
  type = 'text',
  value,
  onChange,
  placeholder,
}: {
  label: string;
  type?: 'text' | 'password';
  value: string;
  onChange: (event: ChangeEvent<HTMLInputElement>) => void;
  placeholder: string;
}): ReactElement {
  return (
    <label style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceMd }}>
      <FieldLabel>{label}</FieldLabel>
      <Input size="small" type={type} value={value} onChange={onChange} placeholder={placeholder} />
    </label>
  );
}

function LabeledSelect({
  label,
  value,
  options,
  onChange,
  placeholder,
}: {
  label: string;
  value: string | undefined;
  options: readonly { label: string; value: string }[];
  onChange: (value: string) => void;
  placeholder: string;
}): ReactElement {
  return (
    <label style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceMd }}>
      <FieldLabel>{label}</FieldLabel>
      <Select
        aria-label={label}
        size="small"
        style={{ flex: 1 }}
        value={value}
        placeholder={placeholder}
        options={[...options]}
        onChange={onChange}
      />
    </label>
  );
}
