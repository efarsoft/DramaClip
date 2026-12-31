/** 云端端点配置弹窗：渠道模板只填协议，模型可手填或拉取，保存前可测连接。 */
import { App as AntdApp, Alert, Button, Modal } from 'antd';
import { useState, type ReactElement } from 'react';
import { engineConfigsApi } from '../../services/client';
import { tokens } from '../../styles/theme';
import {
  channelIdForBase,
  isNativeSpeechBase,
  type CloudChannel,
} from './cloudDomains';
import { CloudConfigFormFields, type FormState } from './CloudConfigFormFields';

export type { FormState } from './CloudConfigFormFields';

/** 兼容旧引用：渠道预设只填协议地址与推荐模型，不再把模型版本当成渠道。 */
export type CloudPreset = CloudChannel;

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

function modalTitle(domain: string, nativeSpeech: boolean): string {
  if (domain === 'music_cloud') return '云端配置（音乐生成）';
  if (domain === 'image_gen') return '图片生成端点配置（OpenAI 兼容）';
  if (domain === 'image') return '视觉端点配置（OpenAI 兼容）';
  if (domain === 'asr_cloud' || domain === 'tts_cloud') {
    return nativeSpeech ? '云端配置（百炼原生渠道）' : '端点配置（OpenAI 兼容）';
  }
  return '端点配置（OpenAI 兼容）';
}

function fallbackHint(domain: string, nativeSpeech: boolean): string {
  if (domain === 'asr_cloud') {
    return nativeSpeech
      ? '百炼原生短音频接口：Qwen-Audio 3.1 有时间戳与说话人分离；其他模型以实际返回能力为准。'
      : '当前按标准 /audio/transcriptions：Whisper 系有字级时间戳；SenseVoice 等只回文本，时间轴按停顿切片。';
  }
  if (domain === 'tts_cloud') {
    return nativeSpeech
      ? '百炼原生语音合成渠道；模型名可按控制台可用版本修改。'
      : '按标准 /audio/speech 兼容协议接入。';
  }
  if (domain === 'image_gen') {
    return '按标准 /images/edits 与 /images/generations 接入，没有免费连通测试：保存启用后导出成片验证（会计费）。';
  }
  if (domain === 'image') return '使用支持图片消息与 JSON 输出的 OpenAI 兼容视觉模型。';
  return '';
}

function initialDraft(initial: FormState, channel: CloudChannel | undefined): FormState {
  if (channel === undefined) return initial;
  return {
    ...initial,
    name: channel.defaultName,
    base_url: channel.baseUrl,
    model: channel.defaultModel,
  };
}

function validationError(
  domain: string,
  draft: FormState,
  nativeSpeech: boolean,
): string | null {
  if (draft.name.trim() === '') {
    return '请填写配置名称，方便之后在同域多个端点间区分。';
  }
  if (draft.model.trim() === '') {
    return '请选择或输入模型名；渠道列表只是候选，不会限制可用模型。';
  }
  const speechOrVision =
    domain === 'asr_cloud' || domain === 'tts_cloud' || domain === 'image' || domain === 'image_gen';
  if (speechOrVision && draft.base_url.trim() === '' && !nativeSpeech) {
    return '该兼容渠道需要填写 API 地址；若使用百炼原生渠道，请重新选择上方渠道。';
  }
  return null;
}

function ConfigModalFooter({
  testable,
  testing,
  saving,
  onTest,
  onClose,
  onSave,
}: {
  testable: boolean;
  testing: boolean;
  saving: boolean;
  onTest: () => void;
  onClose: () => void;
  onSave: () => void;
}): ReactElement {
  return (
    <>
      {testable && (
        <Button key="test" loading={testing} onClick={onTest}>
          测试连接
        </Button>
      )}
      <Button key="cancel" onClick={onClose}>
        取消
      </Button>
      <Button key="save" type="primary" loading={saving} onClick={onSave}>
        保存
      </Button>
    </>
  );
}

export function ConfigModal({
  initial,
  saving,
  saveError,
  channels,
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
  /** 按域的渠道模板；不传 = 纯手填（LLM 域现状）。 */
  channels?: readonly CloudChannel[];
  /** 旧调用名兼容。 */
  presets?: readonly CloudPreset[];
  domain?: string;
  editingId?: string;
  testable?: boolean;
  onSave: (form: FormState) => void;
  onClose: () => void;
}): ReactElement {
  const channelList = channels ?? presets;
  const hasInitialValue =
    initial.name.trim() !== '' || initial.model.trim() !== '' || initial.base_url.trim() !== '';
  const defaultChannel = hasInitialValue
    ? undefined
    : channelList?.find((channel) => channel.defaultModel !== '') ?? channelList?.[0];

  const [draft, setDraft] = useState<FormState>(() => initialDraft(initial, defaultChannel));
  const [channelId, setChannelId] = useState<string | undefined>(
    () => channelIdForBase(channelList, draft.base_url) ?? defaultChannel?.id,
  );
  const [nameEdited, setNameEdited] = useState(hasInitialValue);
  const [formError, setFormError] = useState<string | null>(null);

  const nativeSpeech = isNativeSpeechBase(domain, draft.base_url);
  const selectedChannel = channelList?.find((channel) => channel.id === channelId);
  const { testing, testError, test } = useConnectionTest(draft, domain, editingId);
  const hint = selectedChannel?.hint ?? fallbackHint(domain, nativeSpeech);

  const updateField = (key: keyof FormState, value: string): void => {
    if (key === 'name') setNameEdited(true);
    setDraft((current) => ({ ...current, [key]: value }));
    if (key === 'base_url') setChannelId(channelIdForBase(channelList, value));
  };

  const changeChannel = (nextId: string): void => {
    const channel = channelList?.find((item) => item.id === nextId);
    if (channel === undefined) return;
    setChannelId(channel.id);
    setFormError(null);
    setDraft((current) => ({
      ...current,
      name: nameEdited ? current.name : channel.defaultName,
      base_url: channel.baseUrl,
      model: channel.defaultModel,
    }));
  };

  const submit = (): void => {
    const nextError = validationError(domain, draft, nativeSpeech);
    if (nextError !== null) {
      setFormError(nextError);
      return;
    }
    setFormError(null);
    onSave({
      ...draft,
      name: draft.name.trim(),
      base_url: draft.base_url.trim(),
      model: draft.model.trim(),
    });
  };

  return (
    <Modal
      title={modalTitle(domain, nativeSpeech)}
      open
      onCancel={onClose}
      footer={
        <ConfigModalFooter
          testable={testable}
          testing={testing}
          saving={saving}
          onTest={test}
          onClose={onClose}
          onSave={submit}
        />
      }
    >
      <div
        style={{
          display: 'flex',
          flexDirection: 'column',
          gap: tokens.spaceMd,
          paddingTop: tokens.spaceSm,
        }}
      >
        <FailureBanners
          saveError={saveError}
          testError={testError}
          formError={formError}
          domain={domain}
        />
        {!testable && <NoProbeAlert />}
        <CloudConfigFormFields
          domain={domain}
          draft={draft}
          editingId={editingId}
          channels={channelList}
          channelId={channelId}
          hint={hint}
          onFieldChange={updateField}
          onChannelChange={changeChannel}
        />
      </div>
    </Modal>
  );
}

function FailureBanners({
  saveError,
  testError,
  formError,
  domain,
}: {
  saveError: string | null;
  testError: string | null;
  formError: string | null;
  domain: string;
}): ReactElement | null {
  if (saveError === null && testError === null && formError === null) return null;
  return (
    <>
      {formError !== null && <Alert type="warning" showIcon title={formError} />}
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
