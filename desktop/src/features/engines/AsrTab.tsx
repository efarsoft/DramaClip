/**
 * 语音识别 ASR tab：当前生效卡（本地模型 / 云端配置混排切换）→「本地模型 | 云端配置」分段资产库。
 * 云端生效时参数换形（计费 / 上次连通替换运行设备 / 磁盘实占），判据永远是设置与配置表，前端不写死。
 */
import { Button } from 'antd';
import { AudioOutlined } from '@ant-design/icons';
import type { DefaultOptionType } from 'antd/es/select';
import type { ReactElement } from 'react';
import type { EngineConfig, ModelInfo } from '@dramaclip/protocol';
import { tokens } from '../../styles/theme';
import type { DomainTabProps } from './EnginesPage';
import type { Reports } from './assetState';
import { localDomainModels } from './assetState';
import {
  activateSettings,
  activeAsset,
  cardStateNote,
  assetState,
  canActivate,
  externalAssets,
  formatBytes,
  reportFor,
} from './assetState';
import { type ActiveCardProps, ActiveEngineCard } from './ActiveEngineCard';
import { deviceSelectProps } from './deviceOptions';
import type { MachineSpecs } from './machineFit';
import { RuntimeNotice } from './RuntimeNotice';
import { AssetLibrary } from './AssetLibrary';
import {
  CloudTestButton,
  DomainPaneSection,
  MixedEnginePicker,
  useDomainTabState,
} from './CloudDomainUI';
import { SettingSelect } from './SettingSelect';
import { CloudNudgeCard } from './CloudNudgeCard';
import { cloudRecommendation } from './cloudRecommend';
import { useDownloadState } from './useDownloadProgress';

const PARAMS: readonly { key: string; label: string; options: DefaultOptionType[] }[] = [
  {
    key: 'asr.language',
    label: '识别语言',
    options: [
      { label: '中文', value: 'zh' },
      { label: '英文', value: 'en' },
    ],
  },
  {
    key: 'asr.diarization',
    label: '说话人分离',
    options: [
      { label: '自动（按引擎能力）', value: 'auto' },
      { label: '强制开启', value: 'true' },
      { label: '关闭', value: 'false' },
    ],
  },
  {
    key: 'asr.separate_vocals',
    label: '人声分离后再转写',
    options: [
      { label: '关闭（默认）', value: '0' },
      { label: '开启（BGM 重的剧）', value: '1' },
    ],
  },
];

const CLOUD_NOTE =
  '云端转写按「配置」接入：可添加多个服务商与模型，同一时刻启用一条，切换即改生效引擎。'
  + '接口地址留空走百炼 SDK 固定端点（Qwen-Audio 3.1 有时间戳与说话人分离）；'
  + '填地址走标准 OpenAI /audio/transcriptions（Whisper 系有字级时间戳，SenseVoice 等只回文本、时间轴按停顿切片）。'
  + '启用云端后，分析任务会把本地音频切片上传到所选服务商；不会上传视频文件、项目名或源文件路径。'
  + '密钥只存本机数据库、界面脱敏显示，分析日志与导出物不含密钥；未测通的配置可以保存，但启用前建议先测连接。';

export function AsrTab({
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
  const { cloud, pane, activeCloud, segment } = useDomainTabState('asr_cloud', onChanged);
  const recommendation = cloudRecommendation(
    machine.gpu,
    cloud.configs,
    machine.gpu?.ready === true && machine.gpu.vendor !== 'none',
  );
  const domainModels = localDomainModels(models, 'asr');
  const active = activeAsset(models, 'asr', settings);
  const pickCloud = (config: EngineConfig): void => {
    cloud.enable(config);
  };
  const pickLocal = (model: ModelInfo): void => {
    cloud
      .enableLocal()
      .catch(() => undefined)
      .finally(() => {
        onSave(activateSettings(model));
      });
  };
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceLg }}>
      <RuntimeNotice domain="语音识别 ASR" />
      {recommendation !== 'none' ? (
        <CloudNudgeCard domain="asr" onConnected={() => { onChanged(); }} />
      ) : null}
      {activeCloud !== undefined ? (
        <ActiveEngineCard
          domain="语音识别 ASR"
          icon={<AudioOutlined />}
          title={activeCloud.name}
          state={null}
          hint={`云端转写 · 按量计费 · 模型 ${activeCloud.model}`}
          picker={
            <MixedEnginePicker
              width={210}
              localValue={active?.model_id ?? ''}
              localOptions={domainModels.map((model) => ({
                label: model.name,
                value: model.model_id,
                disabled: !canActivate(model, reportFor(reports, model.model_id)),
              }))}
              configs={cloud.configs}
              onPickLocal={(value) => {
                const picked = domainModels.find((model) => model.model_id === value);
                if (picked !== undefined) pickLocal(picked);
              }}
              onPickCloud={pickCloud}
            />
          }
          actions={<CloudTestButton config={activeCloud} domain="asr_cloud" />}
          props={[
            ...paramProps(settings, onSave, ['asr.language', 'asr.diarization', 'asr.separate_vocals'], null),
            { label: '接口地址', value: activeCloud.base_url === '' ? '服务商标准端点' : activeCloud.base_url },
            { label: '密钥', value: activeCloud.api_key_masked },
            { label: '生效时机', value: '保存后下次分析' },
          ]}
          footnote="云端转写免下载免显存，按音频时长计费（转写为异步任务，耗时与音频时长同量级）；切回本地模型用上方下拉选「本地模型」分组。"
        />
      ) : (
        <ActiveCard
          models={domainModels}
          active={active}
          settings={settings}
          reports={reports}
          selftests={selftests}
          machine={machine}
          onSave={onSave}
          onVerify={onVerify}
          configs={cloud.configs}
          onPickCloud={pickCloud}
        />
      )}
      <DomainPaneSection
        pane={pane}
        segment={segment}
        configsDomain="asr_cloud"
        actions={cloud}
        onChanged={onChanged}
        note={CLOUD_NOTE}
        library={
          <AssetLibrary
            models={domainModels}
            externals={externalAssets(imported, 'asr')}
            importError={importError}
            reports={reports}
            selftests={selftests}
            specs={machine}
            activeModelId={active?.model_id}
            onActivate={pickLocal}
            onChanged={onChanged}
            onVerify={onVerify}
            onForget={onForget}
            onImport={onImport}
            segment={segment}
          />
        }
      />
    </div>
  );
}

function ActiveCard({
  models,
  active,
  settings,
  reports,
  selftests,
  machine,
  onSave,
  onVerify,
  configs,
  onPickCloud,
}: {
  models: readonly ModelInfo[];
  active: ModelInfo | undefined;
  settings: DomainTabProps['settings'];
  reports: Reports;
  selftests: DomainTabProps['selftests'];
  machine: MachineSpecs;
  onSave: DomainTabProps['onSave'];
  onVerify: DomainTabProps['onVerify'];
  configs: readonly EngineConfig[];
  onPickCloud: (config: EngineConfig) => void;
}): ReactElement {
  const report = active === undefined ? undefined : reportFor(reports, active.model_id);
  const state = active === undefined ? null : assetState(active, report, selftests?.[active.model_id]);
  const download = useDownloadState(active);
  const card: ActiveCardProps = {
    domain: '语音识别 ASR',
    icon: <AudioOutlined />,
    currentTag: active !== undefined,
    title: active?.name ?? '未选择模型',
    state,
    hint: '设置里没有可用的识别模型，去下方资产库选一个；或切「云端配置」接云端转写',
    stateNote: cardStateNote(state, report, download),
    progress: download?.status === 'downloading' ? download.percent : undefined,
    picker: (
      <MixedEnginePicker
        width={210}
        localValue={active?.model_id}
        localOptions={models.map((model) => ({
          label: model.name,
          value: model.model_id,
          disabled: !canActivate(model, reportFor(reports, model.model_id)),
        }))}
        configs={configs}
        onPickLocal={(value) => {
          const picked = models.find((model) => model.model_id === value);
          if (picked !== undefined) onSave(activateSettings(picked));
        }}
        onPickCloud={onPickCloud}
      />
    ),
    actions:
      active === undefined ? undefined : (
        <Button
          size="small"
          onClick={() => {
            onVerify(active.model_id);
          }}
        >
          校验资产
        </Button>
      ),
    props: [
      ...paramProps(
        settings,
        onSave,
        ['asr.device', 'asr.language', 'asr.diarization', 'asr.separate_vocals'],
        deviceSelectProps({ engine: active?.engine ?? '', saved: settings['asr.device'] ?? 'auto', machine }),
      ),
      { label: '磁盘实占', value: active === undefined ? '—' : active.size_bytes === undefined || active.size_bytes === null ? '统计中…' : formatBytes(active.size_bytes) },
      { label: '生效时机', value: '保存后下次分析' },
    ],
    footnoteLabel: '设备回退与人声分离的代价',
    footnote: '「自动」＝能力与运行时都通过才用 GPU，失败会回退并在任务回执里写明原因；「CUDA」是承诺，失败即报错不静默换 CPU。'
      + '「人声分离后再转写」会先剥掉 BGM 再识别，BGM 压得重的剧错字更少；代价是每集多花一道分离时间（CPU 约为音频时长的 2 倍，GPU 快得多），失败会自动回退原音轨并在回执里写明原因。',
  };
  return <ActiveEngineCard {...card} />;
}

function paramProps(
  settings: DomainTabProps['settings'],
  onSave: DomainTabProps['onSave'],
  keys: readonly string[],
  device: { options: readonly DefaultOptionType[] } | null,
): ActiveCardProps['props'] {
  const rows = PARAMS.filter((param) => keys.includes(param.key)).map((param) => ({
    label: param.label,
    value: (
      <SettingSelect
        value={settings[param.key] ?? ''}
        options={param.options}
        onChange={(value: string) => {
          onSave({ [param.key]: value });
        }}
      />
    ),
  }));
  if (device === null || !keys.includes('asr.device')) return rows;
  return [
    {
      label: '运行设备',
      value: (
        <SettingSelect
          value={settings['asr.device'] ?? ''}
          options={device.options}
          onChange={(value: string) => {
            onSave({ 'asr.device': value });
          }}
        />
      ),
    },
    ...rows,
  ];
}
