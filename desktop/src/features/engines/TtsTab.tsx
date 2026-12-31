/**
 * 配音 TTS：当前生效卡（引擎切换 + 音色 + 该引擎模型的安装态内联）→ 资产库。
 * 状态一律以 models.list 的 engine_ready/status 与 models.verify 的结论为准，前端不写死；
 * 免模型的云端引擎单独走「无需本地模型」说明，不冒充体检结果。
 */
import { Alert, AutoComplete, Button } from 'antd';
import { CustomerServiceOutlined } from '@ant-design/icons';
import type { ReactElement } from 'react';
import type { EngineConfig, ModelInfo } from '@dramaclip/protocol';
import { tokens } from '../../styles/theme';
import { pickAudioFile } from '../../services/client';
import type { DomainTabProps } from './EnginesPage';
import type { AssetState, Reports } from './assetState';
import { localDomainModels,
  activateSettings,
  activeAsset,
  cardStateNote,
  assetState,
  externalAssets,
  formatBytes,
  reportFor,
} from './assetState';
import { DownloadSourceButton } from './ModelDownloadPopover';
import { type ActiveCardProps, type ActiveProp, ActiveEngineCard } from './ActiveEngineCard';
import { AssetLibrary } from './AssetLibrary';
import {
  CloudTestButton,
  DomainPaneSection,
  MixedEnginePicker,
  useDomainTabState,
} from './CloudDomainUI';
import { ttsCloudEngineOf } from './cloudDomains';
import { deviceSelectProps } from './deviceOptions';
import type { MachineSpecs } from './machineFit';
import { AutoVoiceButton } from './AutoVoiceButton';
import { RefCleanButton } from './RefCleanButton';
import { RefVoiceSelect } from './RefVoiceSelect';
import { SettingSelect } from './SettingSelect';
import { TtsPreviewButton } from './TtsPreviewButton';
import { previewNotice } from './ttsPreview';
import { useDownloadState } from './useDownloadProgress';
import { AudiocppRuntimeSlot } from './AudiocppRuntimeSlot';
import { CloudNudgeCard } from './CloudNudgeCard';
import { cloudRecommendation } from './cloudRecommend';
import {
  TTS_ENGINES,
  cloudVoiceHint,
  isAudiocppPresetVoice,
  isModelFreeEngine,
  ttsEngineLabel,
  voiceOptions,
  voiceSettingKey,
  voiceSlotKey,
} from './ttsVoices';

const ENGINE_KIND_LABEL: Record<string, string> = {
  audiocpp: '本地 · 免费离线',
  edge: '云端 · 免费无需 API Key',
  cosyvoice_cloud: '云端 · 百炼按量计费',
  openai_compat: '云端 · 兼容端点按服务商计费',
};

const VOICE_HINT: Record<string, string> = {
  audiocpp: '预置音色是模型固定音色，固定走 Kokoro；参考音频是可克隆音色，走已安装的克隆模型（未选定则自动选已装模型）',
  edge: '微软官方中文音色，覆盖普通话 / 东北 / 陕西 / 粤语 / 台湾',
  cosyvoice_cloud: '百炼预置音色，下拉可换；克隆音色在百炼控制台创建后把 id 填进自定义',
  openai_compat: '兼容端点音色=「模型名:音色名」（SiliconFlow）或克隆 speech: uri；其他服务商按其体系填',
};

export function TtsTab({
  models,
  imported,
  importError,
  settings,
  reports,
  selftests,
  machine,
  onSave,
  onChanged,
  onVerify,
  onForget,
  onImport,
}: DomainTabProps): ReactElement {
  const { cloud, pane, activeCloud, segment } = useDomainTabState('tts_cloud', onChanged);
  const localReady = models.some((model) => model.engine === 'audiocpp' && model.status === 'installed');
  const recommendation = cloudRecommendation(machine.gpu, cloud.configs, localReady);
  const engine = settings['tts.engine'] ?? '';
  const domainModels = localDomainModels(models, 'tts');
  const active = isModelFreeEngine(engine) ? undefined : activeAsset(models, 'tts', settings);
  const pickCloud = (config: EngineConfig): void => {
    cloud.enable(config);
  };
  const pickLocal = (values: Record<string, string>): void => {
    cloud
      .enableLocal()
      .catch(() => undefined)
      .finally(() => {
        onSave(values);
      });
  };
  const pickLocalEngine = (name: string): void => {
    pickLocal({ 'tts.engine': name });
  };
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceLg }}>
      {recommendation !== 'none' ? (
        <CloudNudgeCard domain="tts" onConnected={() => { onChanged(); }} />
      ) : null}
      {activeCloud !== undefined ? (
        <CloudActiveCard
          config={activeCloud}
          settings={settings}
          configs={cloud.configs}
          onSave={onSave}
          onPickLocalEngine={pickLocalEngine}
          onPickCloud={pickCloud}
        />
      ) : (
        <ActiveCard
          active={active}
          engine={engine}
          settings={settings}
          reports={reports}
          selftests={selftests}
          machine={machine}
          onSave={onSave}
          onChanged={onChanged}
          onVerify={onVerify}
          configs={cloud.configs}
          onPickCloud={pickCloud}
        />
      )}
      {engine === 'audiocpp' ? <AudiocppRuntimeSlot /> : null}
      <Alert
        type="info"
        showIcon
        title="音色库已移到资源库"
        description="音色是可复用内容资产；这里只负责配音引擎、模型与运行环境。"
        action={<a href="#/assets/voices">打开音色库</a>}
      />
      <DomainPaneSection
        pane={pane}
        segment={segment}
        configsDomain="tts_cloud"
        actions={cloud}
        onChanged={onChanged}
        note="云端合成按「配置」接入：可添加多个服务商与模型，同一时刻启用一条，切换即改生效引擎。密钥只存本机数据库、界面脱敏显示；未测通的配置可以保存，但启用前建议先测连接。"
        library={
          <AssetLibrary
            models={domainModels}
            externals={externalAssets(imported, 'tts')}
            importError={importError}
            reports={reports}
            selftests={selftests}
            specs={machine}
            activeModelId={active?.model_id}
            onActivate={(model) => {
              pickLocal(activateSettings(model));
            }}
            onChanged={onChanged}
            onVerify={onVerify}
            onForget={onForget}
            onImport={onImport}
            renderPreview={previewRenderer(settings, reports)}
            segment={segment}
          />
        }
      />
    </div>
  );
}
/** 双人对谈的云端 A/B 音色槽；留空时后端按模型代际选择默认男女声。 */
function DualVoiceFields({
  engine,
  model,
  settings,
  onSave,
}: {
  engine: string;
  model: string;
  settings: DomainTabProps['settings'];
  onSave: DomainTabProps['onSave'];
}): ReactElement {
  return (
    <span style={{ display: 'inline-flex', flexWrap: 'wrap', gap: tokens.spaceSm }}>
      {(['a', 'b'] as const).map((slot) => (
        <span
          key={slot}
          style={{ display: 'inline-flex', alignItems: 'center', gap: tokens.spaceXs }}
        >
          <span style={{ color: tokens.textTertiary, fontSize: tokens.text.badge.size }}>
            {slot.toUpperCase()}
          </span>
          <VoiceSelect
            engine={engine}
            model={model}
            settings={settings}
            onSave={onSave}
            slot={slot}
            width={220}
          />
        </span>
      ))}
    </span>
  );
}

function cloudDualVoiceProp({
  engine,
  model,
  settings,
  onSave,
}: {
  engine: string;
  model: string;
  settings: DomainTabProps['settings'];
  onSave: DomainTabProps['onSave'];
}): ActiveProp | null {
  if (engine !== 'cosyvoice_cloud' && engine !== 'openai_compat') return null;
  return {
    label: '对谈 A/B',
    value: (
      <DualVoiceFields
        engine={engine}
        model={model}
        settings={settings}
        onSave={onSave}
      />
    ),
  };
}

function localDualVoiceProp({
  engine,
  voice,
  settings,
  onSave,
}: {
  engine: string;
  voice: string;
  settings: DomainTabProps['settings'];
  onSave: DomainTabProps['onSave'];
}): ActiveProp | null {
  if (engine !== 'audiocpp' || voice === '' || isAudiocppPresetVoice(voice)) return null;
  return {
    label: '对谈双角色',
    value: (
      <span style={{ display: 'inline-flex', flexWrap: 'wrap', gap: tokens.spaceSm }}>
        <RefVoiceSelect engine="audiocpp" settings={settings} onSave={onSave} slot="a" />
        <RefVoiceSelect engine="audiocpp" settings={settings} onSave={onSave} slot="b" />
      </span>
    ),
  };
}

/** 云端生效卡：配音走启用中的云端配置；引擎按端点形态推导（与后端镜像同一判据），
 * 音色行沿用按引擎键（tts.voice.cosyvoice_cloud / tts.voice.openai_compat）。 */
function CloudActiveCard({
  config,
  settings,
  configs,
  onSave,
  onPickLocalEngine,
  onPickCloud,
}: {
  config: EngineConfig;
  settings: DomainTabProps['settings'];
  configs: readonly EngineConfig[];
  onSave: DomainTabProps['onSave'];
  onPickLocalEngine: (name: string) => void;
  onPickCloud: (config: EngineConfig) => void;
}): ReactElement {
  const engine = ttsCloudEngineOf(config.base_url);
  const voice = settings[voiceSettingKey(engine)] ?? '';
  const dualVoiceProp = cloudDualVoiceProp({
    engine,
    model: config.model,
    settings,
    onSave,
  });
  const card: ActiveCardProps = {
    domain: '配音 TTS',
    icon: <CustomerServiceOutlined />,
    title: config.name,
    state: null,
    hint: `云端合成 · 按量计费 · 模型 ${config.model}`,
    picker: (
      <MixedEnginePicker
        localValue=""
        localOptions={TTS_ENGINES.map((name) => ({ label: ttsEngineLabel(name), value: name }))}
        configs={configs}
        onPickLocal={onPickLocalEngine}
        onPickCloud={onPickCloud}
      />
    ),
    actions: <CloudTestButton config={config} domain="tts_cloud" />,
    props: [
      {
        label: '音色',
        value: (
          <span style={{ display: 'inline-flex', alignItems: 'flex-start', gap: tokens.spaceSm }}>
            <VoiceSelect engine={engine} settings={settings} onSave={onSave} model={config.model} />
            <TtsPreviewButton engine={engine} voice={voice} blocked={undefined} />
          </span>
        ),
      },
      ...(dualVoiceProp === null ? [] : [dualVoiceProp]),
      { label: '接口地址', value: config.base_url === '' ? '服务商标准端点' : config.base_url },
      { label: '密钥', value: config.api_key_masked },
      { label: '生效时机', value: '保存后下次任务' },
    ],
    footnote: `${engine === 'cosyvoice_cloud' ? cloudVoiceHint(config.model) : VOICE_HINT[engine] ?? ''} · 切回本地模型用上方下拉选「本地模型」分组`,
  };
  return <ActiveEngineCard {...card} />;
}

/** 行内试听节点：音色取该引擎自己的设置值，放行判断只挡「必然听不到」的确定情况。 */
function previewRenderer(
  settings: DomainTabProps['settings'],
  reports: Reports,
): (model: ModelInfo) => ReactElement {
  return (model) => {
    const assetVoice = settings[voiceSettingKey(model.engine)] ?? '';
    return (
      <TtsPreviewButton
        engine={model.engine}
        voice={assetVoice}
        blocked={previewNotice({
          engine: model.engine,
          voice: assetVoice,
          state: assetState(model, reportFor(reports, model.model_id)),
        })}
      />
    );
  };
}

function ActiveCard({
  active,
  engine,
  settings,
  reports,
  selftests,
  machine,
  onSave,
  onChanged,
  onVerify,
  configs,
  onPickCloud,
}: {
  active: ModelInfo | undefined;
  engine: string;
  settings: DomainTabProps['settings'];
  reports: Reports;
  selftests: DomainTabProps['selftests'];
  machine: MachineSpecs;
  onSave: DomainTabProps['onSave'];
  onChanged: () => void;
  onVerify: DomainTabProps['onVerify'];
  configs: readonly EngineConfig[];
  onPickCloud: (config: EngineConfig) => void;
}): ReactElement {
  const modelFree = isModelFreeEngine(engine);
  const report = active === undefined ? undefined : reportFor(reports, active.model_id);
  const state: AssetState | null =
    active === undefined
      ? (modelFree ? null : 'missing')
      : assetState(active, report, selftests?.[active.model_id]);
  const voice = settings[voiceSettingKey(engine)] ?? '';
  const download = useDownloadState(active);
  const dualVoiceProps = [
    localDualVoiceProp({ engine, voice, settings, onSave }),
    cloudDualVoiceProp({
      engine,
      model: settings['tts.model'] ?? '',
      settings,
      onSave,
    }),
  ].filter((prop): prop is ActiveProp => prop !== null);
  const card: ActiveCardProps = {
    domain: '配音 TTS',
    icon: <CustomerServiceOutlined />,
    // 选了引擎（含 Edge 这类免安装引擎）才算当前生效；空选择不挂「当前生效」。
    currentTag: engine !== '',
    title: active?.name ?? (engine === '' ? '未选引擎' : ttsEngineLabel(engine)),
    state,
    hint: '云端引擎，无需本地模型 · 需联网',
    stateNote: cardStateNote(state, report, download),
    progress: download?.status === 'downloading' ? download.percent : undefined,
    picker: (
      <MixedEnginePicker
        localValue={engine}
        localOptions={TTS_ENGINES.map((name) => ({ label: ttsEngineLabel(name), value: name }))}
        configs={configs}
        onPickLocal={(value) => {
          onSave({ 'tts.engine': value });
        }}
        onPickCloud={onPickCloud}
      />
    ),
    actions: cardActions(active, state, onChanged, onVerify),
    props: [
      {
        label: '音色',
        value: (
          <VoiceRow
            engine={engine}
            voice={voice}
            state={state}
            settings={settings}
            onSave={onSave}
            model={settings['tts.model'] ?? ''}
          />
        ),
      },
      ...dualVoiceProps,
      // 云端引擎不看本机设备；只有本地引擎才摆这一行，避免「选了 CUDA 却走云端」的假选择。
      ...(engine === 'edge' || engine === 'cosyvoice_cloud' || engine === 'openai_compat'
        ? []
        : [{
            label: '运行设备',
            value: (
              <SettingSelect
                value={settings['tts.device'] ?? ''}
                options={deviceSelectProps({ engine, saved: settings['tts.device'] ?? 'auto', machine }).options}
                onChange={(value: string) => {
                  onSave({ 'tts.device': value });
                }}
              />
            ),
          }]),
      ...(engine === 'audiocpp'
        ? [{
            label: '发声方式',
            value: isAudiocppPresetVoice(voice)
              ? '模型固定音色（Kokoro 82M，不支持克隆）'
              : '参考音色（可克隆）',
          }]
        : []),
      { label: '引擎类型', value: ENGINE_KIND_LABEL[engine] ?? '未登记引擎' },
      { label: '磁盘实占', value: active === undefined ? '—' : formatBytes(active.size_bytes ?? 0) },
      { label: '生效时机', value: '保存后下次任务' },
    ],
    footnote: `${
      engine === 'audiocpp' &&
      isAudiocppPresetVoice(voice) &&
      settings['tts.audiocpp_model'] !== undefined &&
      settings['tts.audiocpp_model'] !== '' &&
      settings['tts.audiocpp_model'] !== 'audiocpp-kokoro'
        ? '当前音色是模型固定音色，固定走 Kokoro；下方选中的克隆模型只有换成参考音频后才生效'
        : VOICE_HINT[engine] ?? '换引擎后各自的音色互不覆盖'
    } · 试听是引擎原声，成片还要过响度归一`,
  };
  return <ActiveEngineCard {...card} />;
}

/** 音色与试听同处一格：换音色必然要再听一次，分成两格等于让人自己记着去点。 */
function VoiceRow({
  engine,
  voice,
  state,
  settings,
  onSave,
  model,
}: {
  engine: string;
  voice: string;
  state: AssetState | null;
  settings: DomainTabProps['settings'];
  onSave: DomainTabProps['onSave'];
  model: string;
}): ReactElement {
  if (engine === 'audiocpp') {
    return <AudiocppVoiceRow voice={voice} state={state} settings={settings} onSave={onSave} />;
  }
  return (
    <span style={{ display: 'inline-flex', alignItems: 'flex-start', gap: tokens.spaceSm }}>
      <VoiceSelect engine={engine} settings={settings} onSave={onSave} model={model} />
      <TtsPreviewButton engine={engine} voice={voice} blocked={previewNotice({ engine, voice, state })} />
    </span>
  );
}

function AudiocppVoiceRow({
  voice,
  state,
  settings,
  onSave,
}: {
  voice: string;
  state: AssetState | null;
  settings: DomainTabProps['settings'];
  onSave: DomainTabProps['onSave'];
}): ReactElement {
  const key = voiceSettingKey('audiocpp');
  const usingRef = voice !== '' && !isAudiocppPresetVoice(voice);
  if (usingRef) {
    return (
      <span style={{ display: 'inline-flex', flexWrap: 'wrap', alignItems: 'flex-start', gap: tokens.spaceSm }}>
        <RefVoiceSelect engine="audiocpp" settings={settings} onSave={onSave} />
        <AutoVoiceButton
          onSave={(voicePath) => {
            onSave({ [key]: voicePath });
          }}
        />
        <Button
          size="small"
          onClick={() => {
            onSave({ [key]: 'zf_xiaobei' });
          }}
        >
          改用固定音色（Kokoro）
        </Button>
        <RefCleanButton
          path={voice}
          onCleaned={(path) => {
            onSave({ [key]: path });
          }}
        />
        <TtsPreviewButton engine="audiocpp" voice={voice} blocked={previewNotice({ engine: 'audiocpp', voice, state })} />
      </span>
    );
  }
  return (
    <span style={{ display: 'inline-flex', flexWrap: 'wrap', alignItems: 'flex-start', gap: tokens.spaceSm }}>
      <VoiceSelect engine="audiocpp" settings={settings} onSave={onSave} />
      <Button
        size="small"
        onClick={() => {
          void pickAudioFile().then((path) => {
            if (path !== null) onSave({ [key]: path });
          });
        }}
      >
        选择参考音频
      </Button>
      <AutoVoiceButton
        onSave={(voicePath) => {
          onSave({ [key]: voicePath });
        }}
      />
      <TtsPreviewButton engine="audiocpp" voice={voice} blocked={previewNotice({ engine: 'audiocpp', voice, state })} />
    </span>
  );
}

function cardActions(
  active: ModelInfo | undefined,
  state: AssetState | null,
  onChanged: () => void,
  onVerify: (modelId: string) => void,
): ReactElement | undefined {
  if (active === undefined) return undefined;
  if (state === 'missing') return <DownloadSourceButton model={active} onChanged={onChanged} />;
  return (
    <Button
      size="small"
      onClick={() => {
        onVerify(active.model_id);
      }}
    >
      校验资产
    </Button>
  );
}

function VoiceSelect({
  engine,
  settings,
  onSave,
  model = '',
  slot,
  width = 260,
}: {
  engine: string;
  settings: DomainTabProps['settings'];
  onSave: DomainTabProps['onSave'];
  model?: string;
  slot?: 'a' | 'b';
  width?: number;
}): ReactElement {
  const key = slot === undefined ? voiceSettingKey(engine) : voiceSlotKey(engine, slot);
  const value = settings[key] ?? '';
  if (engine === 'cosyvoice_cloud' || engine === 'openai_compat') {
    return (
      <AutoComplete
        value={value}
        options={voiceOptions(engine, model)}
        style={{ width }}
        placeholder={
          slot === undefined
            ? '选择或填写音色 ID'
            : `${slot.toUpperCase()} 音色（留空按模型默认）`
        }
        showSearch={{
          filterOption: (input, option) =>
            String(option?.value ?? '')
              .toLowerCase()
              .includes(input.trim().toLowerCase()),
        }}
        onChange={(next: string) => {
          onSave({ [key]: next });
        }}
      />
    );
  }
  return (
    <SettingSelect
      value={value}
      options={voiceOptions(engine, model)}
      searchable={engine === 'audiocpp'}
      onChange={(next: string) => {
        onSave({ [key]: next });
      }}
    />
  );
}
