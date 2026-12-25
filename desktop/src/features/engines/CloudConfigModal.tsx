/** 端点配置弹窗：新增/编辑表单 + 保存前连通性测试；失败原文进内联横幅，不闪一次就消失。
 * 传 presets（按域的服务商预设）时表单顶部出预设下拉——选中即填默认模型（消费端点的域还填地址）。 */
import { App as AntdApp, Alert, Button, Input, Modal, Select } from 'antd';
import { useState, type ChangeEvent, type ReactElement } from 'react';
import { engineConfigsApi } from '../../services/client';
import { tokens } from '../../styles/theme';
import { isFixedEndpointDefault } from './cloudDomains';

export interface FormState {
  readonly name: string;
  readonly base_url: string;
  readonly api_key: string;
  readonly model: string;
}

/** 服务商预设：选中自动填 API 地址与默认模型（自定义=手填）。 */
export interface CloudPreset {
  readonly label: string;
  readonly base_url: string;
  readonly model: string;
}

const FIELDS = [
  { key: 'name', label: '名称', placeholder: '如 DashScope qwen-plus' },
  { key: 'base_url', label: 'API 地址', placeholder: 'https://dashscope.aliyuncs.com/compatible-mode/v1' },
  { key: 'api_key', label: 'API Key', placeholder: 'sk-…', secret: true },
  { key: 'model', label: '模型名', placeholder: 'qwen-plus' },
] as const;

/** 每个域的字段占位符：ASR/TTS/视觉的默认模型各不相同，不能拿 LLM 的 qwen-plus 冒充。 */
const PLACEHOLDERS: Record<string, Partial<Record<keyof FormState, string>>> = {
  asr_cloud: {
    name: '如 百炼 Qwen-Audio 3.1 ASR',
    base_url:
      '留空走百炼默认端点；业务空间填 https://<WorkspaceId>.cn-beijing.maas.aliyuncs.com/api/v1；兼容端点填 .../v1',
    model: 'qwen-audio-3.1-asr-flash',
  },
  tts_cloud: {
    name: '如 百炼 CosyVoice v3 Flash',
    base_url:
      '留空走百炼默认端点；业务空间填 https://<WorkspaceId>.cn-beijing.maas.aliyuncs.com/api/v1；兼容端点填 .../v1',
    model: 'cosyvoice-v3-flash',
  },
  image: { name: '如 百炼 qwen3-vl-plus', model: 'qwen3-vl-plus' },
  music_cloud: {
    name: '如 百炼 Fun-Music v1',
    base_url: 'https://<WorkspaceId>.cn-beijing.maas.aliyuncs.com/api/v1',
    model: 'fun-music-v1',
  },
};

function placeholderFor(domain: string, key: keyof FormState): string {
  return PLACEHOLDERS[domain]?.[key] ?? FIELDS.find((spec) => spec.key === key)?.placeholder ?? '';
}


/** 连通性测试：按当前草稿直测端点（保存前即可验证）；失败原因进弹窗内横幅。
 * editingId 存在时随请求带上——出参已无明文 key，编辑态草稿里 key 留空，
 * 由服务端按 id 取库中现值，否则空 key 一定测挂。 */
function useConnectionTest(draft: FormState, domain: string, editingId?: string): {
  readonly testing: boolean;
  readonly testError: string | null;
  readonly test: () => void;
} {
  const { message } = AntdApp.useApp();
  const [testing, setTesting] = useState(false);
  const [testError, setTestError] = useState<string | null>(null);
  const test = (): void => {
    if (draft.model.trim() === '') {
      setTestError('先填写模型名：为空时无从测起');
      return;
    }
    setTesting(true);
    setTestError(null);
    engineConfigsApi
      .test({
        id: editingId,
        domain,
        base_url: draft.base_url.trim(),
        api_key: draft.api_key.trim(),
        model: draft.model.trim(),
      })
      .then((res) => {
        if (res.ok) {
          message.success(`连接正常 · 延迟 ${String(res.latency_s ?? 0)}s`);
          return;
        }
        setTestError(res.error ?? '端点拒绝连接，未给出原因');
      })
      .catch((error: unknown) => {
        setTestError(error instanceof Error && error.message !== '' ? error.message : '连接失败');
      })
      .finally(() => {
        setTesting(false);
      });
  };
  return { testing, testError, test };
}

function modalTitle(domain: string, fixedEndpoint: boolean): string {
  if (domain === 'music_cloud') return '云端配置（音乐生成）';
  return fixedEndpoint ? '云端配置（服务商固定端点）' : '端点配置（OpenAI 兼容）';
}

export function ConfigModal({
  initial,
  saving,
  saveError,
  presets,
  domain = 'llm',
  editingId,
  testable = true,
  onSave,
  onClose,
}: {
  initial: FormState;
  saving: boolean;
  saveError: string | null;
  /** 按域的服务商预设：不传 = 纯手填（LLM 域现状）。 */
  presets?: readonly CloudPreset[];
  domain?: string;
  /** 编辑态的建档 id：决定「测试连接」是否走服务端取密钥、密钥框留空语义。 */
  editingId?: string;
  /** 音乐生成没有免费连通探针：不展示「测试连接」，避免一测就生成一首计费。 */
  testable?: boolean;
  onSave: (form: FormState) => void;
  onClose: () => void;
}): ReactElement {
  const hasInitialValue =
    initial.name.trim() !== '' || initial.model.trim() !== '' || initial.base_url.trim() !== '';
  const defaultPreset = hasInitialValue ? undefined : presets?.[0];
  const [draft, setDraft] = useState<FormState>(() => {
    if (defaultPreset === undefined) return initial;
    return {
      ...initial,
      name: defaultPreset.label,
      base_url: defaultPreset.base_url,
      model: defaultPreset.model,
    };
  });
  const [presetLabel, setPresetLabel] = useState<string | undefined>(defaultPreset?.label);
  // 名称一旦被用户手改，就不该再被「换服务商」覆盖；未改过时跟预设走。
  const [nameEdited, setNameEdited] = useState(hasInitialValue);
  // 地址留空=百炼 SDK 固定端点；填了=OpenAI 兼容。只用于标题/提示，
  // 不再据此隐藏地址框——地址现在有真实生效路径。
  const fixedEndpoint = isFixedEndpointDefault(domain, draft.base_url);
  const { testing, testError, test } = useConnectionTest(draft, domain, editingId);
  const field = (key: keyof FormState) => ({
    value: draft[key],
    onChange: (event: ChangeEvent<HTMLInputElement>) => {
      if (key === 'name') setNameEdited(true);
      if (key === 'base_url' || key === 'model') setPresetLabel(undefined);
      setDraft({ ...draft, [key]: event.target.value });
    },
  });
  const title = modalTitle(domain, fixedEndpoint);
  return (
    <Modal
      title={title}
      open
      onCancel={onClose}
      footer={[
        testable ? (
          <Button key="test" loading={testing} onClick={test}>
            测试连接
          </Button>
        ) : null,
        <Button key="cancel" onClick={onClose}>
          取消
        </Button>,
        <Button key="save" type="primary" loading={saving} onClick={() => { onSave(draft); }}>
          保存
        </Button>,
      ]}
    >
      <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceMd, paddingTop: tokens.spaceSm }}>
        <FailureBanners saveError={saveError} testError={testError} domain={domain} />
        {!testable && <NoProbeAlert />}
        {presets !== undefined && (
          <label style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceMd }}>
            <span style={{ width: 64, flexShrink: 0, fontSize: tokens.text.meta.size, lineHeight: tokens.text.meta.leading, color: tokens.textSecondary }}>
              服务商
            </span>
            <Select
              size="small"
              style={{ flex: 1 }}
              value={presetLabel}
              placeholder={fixedEndpoint ? '选预设自动填默认模型（地址留空）' : '选预设自动填地址与默认模型'}
              options={presets.map((preset) => ({ label: preset.label, value: preset.label }))}
              onChange={(label: string) => {
                const preset = presets.find((item) => item.label === label);
                if (preset === undefined) return;
                const autoName = label.startsWith('自定义') ? '' : label;
                setDraft({
                  ...draft,
                  name: nameEdited ? draft.name : autoName,
                  base_url: preset.base_url,
                  model: preset.model,
                });
                setPresetLabel(label);
              }}
            />
          </label>
        )}
        {FIELDS.map((spec) => (
          <LabeledInput
            key={spec.key}
            label={spec.label}
            placeholder={
              spec.key === 'api_key' && editingId !== undefined
                ? '留空即保持库中现值'
                : placeholderFor(domain, spec.key)
            }
            type={'secret' in spec ? 'password' : 'text'}
            {...field(spec.key)}
          />
        ))}
        {domain === 'asr_cloud' && (
          <span style={{ fontSize: tokens.text.badge.size, lineHeight: tokens.text.badge.leading, color: tokens.textTertiary }}>
            {fixedEndpoint
              ? '地址留空 = 百炼 SDK 固定端点（Qwen-Audio 3.1 有时间戳与说话人分离）；填服务商地址 = 标准 /audio/transcriptions。'
              : '当前按标准 /audio/transcriptions：Whisper 系有字级时间戳；SenseVoice 等只回文本，时间轴按停顿切片。'}
          </span>
        )}
      </div>
    </Modal>
  );
}

/** 失败横幅组：常驻弹窗内直到下一次动作，各说清后果边界（卷二 P-A）。 */
function FailureBanners({
  saveError,
  testError,
  domain,
}: {
  saveError: string | null;
  testError: string | null;
  domain: string;
}): ReactElement | null {
  if (saveError === null && testError === null) return null;
  return (
    <>
      {saveError !== null && (
        <Alert
          type="error"
          showIcon
          title={`保存失败：${saveError}`}
          description="草稿仍在表单里，改完可直接再存；本次修改尚未生效。"
        />
      )}
      {testError !== null && (
        <Alert
          type="warning"
          showIcon
          title={`连接测试未通过：${testError}`}
          description={failureDescription(domain)}
        />
      )}
    </>
  );
}

/** 测试失败的真实后果按域说：ASR 不会转写，TTS 不会配音，不是只有文案。 */
const FAILURE_SUFFIX: Readonly<Record<string, string>> = {
  llm: '不会产文案',
  asr_cloud: '不会参与转写',
  tts_cloud: '不会参与配音',
  image: '不会参与画面理解',
  music_cloud: '不会参与配乐生成',
};

function failureDescription(domain: string): string {
  return `测试只验当前草稿；仍可保存，但该端点在真正启用前${FAILURE_SUFFIX[domain] ?? '不会生效'}。`;
}

/** 音乐生成没有免费探针的说明：不把「测试连接」摆出来，避免一测就烧一首配额。 */
function NoProbeAlert(): ReactElement {
  return (
    <Alert
      type="info"
      showIcon
      title="音乐生成没有免费连通探针"
      description="保存后首次生成会真调一次；这里不提供「测试连接」，避免一测就白烧一首的配额。"
    />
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
      <span style={{ width: 64, flexShrink: 0, fontSize: tokens.text.meta.size, lineHeight: tokens.text.meta.leading, color: tokens.textSecondary }}>
        {label}
      </span>
      <Input size="small" type={type} value={value} onChange={onChange} placeholder={placeholder} />
    </label>
  );
}
