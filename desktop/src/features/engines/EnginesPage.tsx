/**
 * 引擎中心：总览 / 运行环境 / 文案模型 / ASR / TTS / 画面理解 / 配乐，数据一次拉齐后各 tab 共用。
 * `/engines/:tab` 深链选 tab；运行环境统一承载 GPU、CUDA、本地智能运行时、视觉推理运行时与 ACE-Step。
 */
import { useMemo, type ReactElement } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import type { ImportRecord, ModelInfo, SelftestResults } from '@dramaclip/protocol';
import { PageHeader, PageSection, PageShell } from '../../components/layout/PageKit';
import { tokens } from '../../styles/theme';
import { OverviewTab } from './OverviewTab';
import { AsrTab } from './AsrTab';
import { TtsTab } from './TtsTab';
import { VisionTab } from './VisionTab';
import { MusicTab } from './MusicTab';
import { RuntimeTab } from './RuntimeTab';
import { LlmTab } from './LlmTab';
import { EngineTabNav } from './EngineTabNav';
import { engineNavDots } from './navStatus';
import { ImportModelModal } from './ImportModelModal';
import type { Reports } from './assetState';
import type { MachineSpecs } from './machineFit';
import { type EnginesData, useEnginesData } from './useEnginesData';
import { useModelImport } from './useModelImport';

export type SettingsMap = Record<string, string>;
export type EngineTabKey = 'overview' | 'runtime' | 'llm' | 'asr' | 'tts' | 'vision' | 'music';

/** ASR / TTS 两域同构：同一份数据、同一批回调（切骨架不切数据流，P3）。 */
export interface DomainTabProps {
  readonly models: ModelInfo[];
  /** 「本地导入」登记本原样交下来：哪几条属于本域，由 externalAssets 判，tab 里不重写。 */
  readonly imported: ImportRecord[];
  /** 登记本读坏了的原话，空串 = 读通了；坏了不等于库里没货。 */
  readonly importError: string;
  readonly settings: SettingsMap;
  readonly reports: Reports;
  /** 自检账本：就绪 = 校验过 + 自检过（§10.1），能力层那一半从这里来。 */
  readonly selftests?: SelftestResults;
  readonly machine: MachineSpecs;
  readonly onSave: (values: SettingsMap) => void;
  readonly onChanged: () => void;
  readonly onVerify: (modelId: string) => void;
  readonly onForget: (path: string) => void;
  readonly onImport: () => void;
}

/** 引擎中心页（导航「引擎」）。 */
export function EnginesPage(): ReactElement {
  const navigate = useNavigate();
  const location = useLocation();
  const { data, load, saveSettings, verifyOne, refreshLlmActive } = useEnginesData();
  const tab = tabFromPath(location.pathname);
  const hub = useModelImport(data?.models ?? [], load, saveSettings);
  const navDots = useMemo(
    () =>
      data === null
        ? undefined
        : engineNavDots({
            models: data.models,
            reports: data.reports,
            selftests: data.selftests,
            settings: data.settings,
            ffmpegVersion: data.ffmpegVersion,
            llmConfigActive: data.llmConfigActive,
          }),
    [data],
  );
  return (
    <PageShell>
      <PageHeader title="引擎中心" desc="总览看能不能开工，域内管引擎与运行环境——看到异常，就地修" />
      <div
        style={{
          display: 'grid',
          gridTemplateColumns: '216px minmax(0,1fr)',
          gap: tokens.spaceLg,
          alignItems: 'start',
        }}
      >
        <EngineTabNav
          tab={tab}
          dots={navDots}
          onPick={(key) => {
            void navigate(`/engines/${key}`);
          }}
        />
        {data === null ? (
          <PageSection>加载中…</PageSection>
        ) : (
          <TabBody
            tab={tab}
            data={data}
            onSave={saveSettings}
            onConfigChanged={refreshLlmActive}
            onVerify={verifyOne}
            onForget={hub.forget}
            onImport={hub.open}
          />
        )}
      </div>
      <ImportModelModal
        open={hub.importing}
        onClose={hub.close}
        onChanged={() => {
          void load();
        }}
        onActivate={hub.activateLanded}
      />
    </PageShell>
  );
}

function TabBody({
  tab,
  data,
  onSave,
  onConfigChanged,
  onVerify,
  onForget,
  onImport,
}: {
  tab: EngineTabKey;
  data: EnginesData;
  onSave: (values: SettingsMap) => Promise<void>;
  /** 云端配置动作后的轻刷新（只重取 llm 启用态）。 */
  onConfigChanged: () => Promise<void>;
  onVerify: (modelId: string) => Promise<void>;
  onForget: (path: string) => void;
  onImport: () => void;
}): ReactElement {
  const domain: DomainTabProps = {
    models: data.models,
    imported: data.imported,
    importError: data.importError,
    settings: data.settings,
    reports: data.reports,
    selftests: data.selftests,
    machine: data.machine,
    onSave: (values) => {
      void onSave(values);
    },
    onChanged: () => {
      void onConfigChanged();
    },
    onVerify: (modelId) => {
      void onVerify(modelId);
    },
    onForget,
    onImport,
  };
  if (tab === 'runtime') {
    return <RuntimeTab models={data.models} settings={data.settings} ffmpegVersion={data.ffmpegVersion} />;
  }
  // 文案模型端点自包含拉取/增删/测连，只在启用态变化时轻刷总览就绪度。
  if (tab === 'llm') return <LlmTab onChanged={domain.onChanged} />;
  if (tab === 'asr') return <AsrTab {...domain} />;
  if (tab === 'tts') return <TtsTab {...domain} />;
  if (tab === 'vision') return <VisionTab {...domain} />;
  if (tab === 'music') return <MusicTab domain={domain} />;
  return (
    <OverviewTab
      models={data.models}
      settings={data.settings}
      reports={data.reports}
      selftests={data.selftests}
      ffmpegVersion={data.ffmpegVersion}
      onChanged={domain.onChanged}
      onVerify={domain.onVerify}
      llmConfigActive={data.llmConfigActive}
    />
  );
}

function tabFromPath(pathname: string): EngineTabKey {
  const match = /\/engines\/(runtime|llm|asr|tts|vision|music)/.exec(pathname);
  return (match?.[1] as EngineTabKey | undefined) ?? 'overview';
}
