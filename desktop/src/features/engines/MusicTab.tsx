/** 配乐 BGM 域：模型资产 + 生成面板 + 曲库一览；运行环境统一去「运行环境」页签。

 与 ASR/TTS 域的分工差异：配乐没有「选为生效」——模型装好即可用，生成是显式
 动作（离线批量入库，导出选曲链零改动消费）；曲库清单来自 bgm_tracks 表（服务端
 已入库的事实），不是资产目录扫描。 */
import { ThunderboltOutlined } from '@ant-design/icons';
import { Alert, Button, Checkbox, Input, InputNumber, Select } from 'antd';
import type { ReactElement } from 'react';
import { useCallback, useEffect, useState } from 'react';
import type {
  BgmEmotion,
  BgmRuntimeStatus,
  EngineConfig,
  ModelInfo,
} from '@dramaclip/protocol';
import { PageSection } from '../../components/layout/PageKit';
import { bgmApi, modelsApi } from '../../services/client';
import { BGM_EMOTIONS } from '../assets/bgmEmotions';
import { tokens } from '../../styles/theme';
import { CloudConfigsPane, useDomainTabState } from './CloudDomainUI';
import { DownloadSourceButton } from './ModelDownloadPopover';
import { StateBadge } from './AssetKit';
import type { DomainTabProps } from './EnginesPage';
import { assetState, reportFor } from './assetState';
import { RuntimeNotice } from './RuntimeNotice';

const errText = (exc: unknown): string => (exc instanceof Error ? exc.message : String(exc));

export function MusicTab({ domain }: { domain: DomainTabProps }): ReactElement {
  const musicModels = domain.models.filter(
    (model) => model.kind === 'music' && model.cloud !== true && model.engine === 'audiocpp',
  );
  const requiredModels = musicModels.filter((model) => model.required);
  const optionalModels = musicModels.filter((model) => !model.required);
  const bf16Available = musicModels.some(
    (model) => model.model_id === 'audiocpp-ace-step-bf16' && model.status === 'installed',
  );
  const [notice, setNotice] = useState('');
  const { cloud, pane, setPane, activeCloud, segment } = useDomainTabState(
    'music_cloud',
    domain.onChanged,
  );
  const refresh = useCallback(() => {
    bgmApi.runtimeStatus().then(setRuntime).catch(() => { setRuntime(null); });
  }, []);
  /** 云端配置启用中时，本地段不能直接生成——后端按设置键会走云端。 */
  const useLocal = useCallback(() => {
    setPane('local');
    void cloud.enableLocal().then(() => {
      domain.onChanged();
      refresh();
    });
  }, [cloud, domain, refresh, setPane]);
  const [runtime, setRuntime] = useState<BgmRuntimeStatus | null>(null);

  useEffect(() => {
    refresh();
  }, [refresh, domain.models]);

  return (
    <div style={{ display: 'grid', gap: tokens.spaceLg }}>
      <RuntimeNotice domain="配乐 BGM" />
      <div style={{ display: 'flex', justifyContent: 'flex-end' }}>{segment}</div>
      {pane === 'cloud' ? (
        <>
          <GeneratePanel
            mode="cloud"
            activeCloud={activeCloud}
            runtime={runtime}
            bf16Available={bf16Available}
            notice={notice}
            setNotice={setNotice}
            onSubmitted={refresh}
            onUseLocal={useLocal}
          />
          <PageSection title="云端配置">
            <CloudConfigsPane
              domain="music_cloud"
              actions={cloud}
              onChanged={domain.onChanged}
              note="云端配乐走百炼 Fun-Music（邀测）：先在百炼控制台开通，接口地址填控制台给的 Workspace 专属音乐端点；启用后生成走云端，按模型实际时长计费。云端只接收风格描述与纯器乐开关，不上传剧集视频、音频或歌词；本地 ACE-Step 与曲库不受影响。"
            />
          </PageSection>
        </>
      ) : (
        <>
          {activeCloud !== undefined && (
            <Alert
              type="warning"
              showIcon
              title={`云端配乐「${activeCloud.name}」已启用，本地生成暂不可用`}
              description="后端按当前设置走云端 Fun-Music；本地 ACE-Step 运行环境仍可查看，曲库请去资源库。"
              action={
                <Button size="small" onClick={useLocal}>
                  切回本地
                </Button>
              }
            />
          )}
          <GeneratePanel
            mode="local"
            activeCloud={activeCloud}
            runtime={runtime}
            bf16Available={bf16Available}
            notice={notice}
            setNotice={setNotice}
            onSubmitted={refresh}
            onUseLocal={useLocal}
          />
          <PageSection title="模型资产">
            <div style={{ display: 'grid', gap: tokens.spaceMd }}>
              <SetupChecklist
                models={musicModels}
                runtime={runtime}
                setNotice={setNotice}
                onChanged={domain.onChanged}
              />
              <AssetGroup
                title={`必需（${String(requiredModels.length)} 件）`}
                hint="缺任何一件都生成不了"
                models={requiredModels}
                reports={domain.reports}
                onChanged={domain.onChanged}
              />
              {optionalModels.length > 0 && (
                <AssetGroup
                  title="可选档位"
                  hint="默认 Q8 即可生成；需要更高精度时可按需下载 BF16"
                  models={optionalModels}
                  reports={domain.reports}
                  onChanged={domain.onChanged}
                />
              )}
              {musicModels.length === 0 && (
                <span style={{ color: tokens.textTertiary }}>清单为空</span>
              )}
            </div>
          </PageSection>
        </>
      )}
      <Alert
        type="info"
        showIcon
        title="曲库已移到资源库"
        description="这里负责配乐引擎、模型与生成；已入库的曲目请在资源库 → BGM 曲库管理。"
        action={<a href="#/assets/bgm">打开 BGM 曲库</a>}
      />
    </div>
  );
}

function PrecisionSelect({
  precision,
  bf16Available,
  onChange,
}: {
  precision: 'q8' | 'bf16';
  bf16Available: boolean;
  onChange: (value: 'q8' | 'bf16') => void;
}): ReactElement {
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceMd, flexWrap: 'wrap' }}>
      <span>模型精度</span>
      <Select
        aria-label="配乐模型精度"
        value={precision}
        style={{ width: 220 }}
        onChange={onChange}
        options={[
          { value: 'q8', label: 'Q8（默认，约 5.8GB）' },
          {
            value: 'bf16',
            label: bf16Available ? 'BF16（高精度，约 9.4GB）' : 'BF16（需先下载，约 9.4GB）',
            disabled: !bf16Available,
          },
        ]}
      />
      <span style={{ fontSize: tokens.text.badge.size, color: tokens.textTertiary }}>
        默认 Q8 体积更小；BF16 精度更高但需显卡/CPU 支持
      </span>
    </div>
  );
}

interface GeneratePanelProps {
  mode: 'local' | 'cloud';
  activeCloud?: EngineConfig;
  runtime: BgmRuntimeStatus | null;
  bf16Available: boolean;
  notice: string;
  setNotice: (text: string) => void;
  onSubmitted: () => void;
  onUseLocal: () => void;
}

function GeneratePanel({
  mode,
  activeCloud,
  runtime,
  bf16Available,
  notice,
  setNotice,
  onSubmitted,
  onUseLocal,
}: GeneratePanelProps): ReactElement {
  const [selected, setSelected] = useState<readonly BgmEmotion[]>(['default']);
  const [perEmotion, setPerEmotion] = useState<number>(1);
  const [duration, setDuration] = useState<120 | 180>(120);
  const [precision, setPrecision] = useState<'q8' | 'bf16'>('q8');
  const [caption, setCaption] = useState('');
  const [busy, setBusy] = useState(false);
  const isCloud = mode === 'cloud';

  const generate = async (): Promise<void> => {
    if (selected.length === 0) {
      setNotice('先勾选至少一种情绪');
      return;
    }
    if (isCloud && activeCloud === undefined) {
      setNotice('先在下方启用一条云端配乐配置');
      return;
    }
    setBusy(true);
    setNotice('');
    try {
      const trimmed = caption.trim();
      await bgmApi.generate({
        emotions: selected,
        per_emotion: perEmotion,
        duration_s: duration,
        caption: trimmed !== '' ? trimmed : undefined,
        ...(isCloud ? {} : { precision }),
      });
      setNotice(
        isCloud
          ? `云端生成任务已提交（${String(selected.length)} 情绪 × ${String(perEmotion)} 首）——`
            + '时长以模型返回为准，完成后曲库自动入库'
          : `生成任务已提交（${String(selected.length)} 情绪 × ${String(perEmotion)} 首，`
            + `${String(duration)}s 档，${precision === 'bf16' ? 'BF16' : 'Q8'}）——`
            + '进度看日志面板，完成后曲库自动入库',
      );
      onSubmitted();
    } catch (exc) {
      setNotice(`提交失败：${errText(exc)}`);
    } finally {
      setBusy(false);
    }
  };

  return (
    <PageSection title={isCloud ? '生成 BGM（云端 Fun-Music）' : '生成 BGM（ACE-Step 本地）'}>
      <div style={{ display: 'grid', gap: tokens.spaceMd, maxWidth: 720 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceMd, flexWrap: 'wrap' }}>
          <span style={{ fontSize: tokens.text.body.size }}>情绪</span>
          <Checkbox.Group
            options={BGM_EMOTIONS.map((e) => ({ label: e.label, value: e.key }))}
            value={[...selected]}
            onChange={(values) => { setSelected(values); }}
          />
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceMd, flexWrap: 'wrap' }}>
          <span>每情绪</span>
          <InputNumber min={1} max={5} value={perEmotion} onChange={(v) => { setPerEmotion(Number(v) || 1); }} />
          {isCloud ? (
            <span style={{ color: tokens.textTertiary }}>首 · 时长由云端模型决定</span>
          ) : (
            <>
              <span>首 · 时长</span>
              <Select
                value={duration}
                style={{ width: 110 }}
                onChange={(v) => { setDuration(v); }}
                options={[{ value: 120, label: '120 秒' }, { value: 180, label: '180 秒' }]}
              />
            </>
          )}
        </div>
        {!isCloud && (
          <PrecisionSelect
            precision={precision}
            bf16Available={bf16Available}
            onChange={setPrecision}
          />
        )}
        <Input
          placeholder="自定义风格描述（留空用情绪预设，如：雨夜霓虹下的爵士贝斯漫步）"
          value={caption}
          onChange={(e) => { setCaption(e.target.value); }}
        />
        <div style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceMd }}>
          <Button
            type="primary"
            icon={<ThunderboltOutlined />}
            loading={busy}
            disabled={isCloud ? activeCloud === undefined : activeCloud !== undefined}
            onClick={() => {
              void generate();
            }}
          >
            生成入库
          </Button>
          <GenerateStatus
            isCloud={isCloud}
            activeCloud={activeCloud}
            runtime={runtime}
            onUseLocal={onUseLocal}
          />
        </div>
        {notice !== '' && (
          <div style={{ fontSize: tokens.text.meta.size, color: tokens.textSecondary }}>{notice}</div>
        )}
      </div>
    </PageSection>
  );
}

function GenerateStatus({
  isCloud,
  activeCloud,
  runtime,
  onUseLocal,
}: {
  isCloud: boolean;
  activeCloud?: EngineConfig;
  runtime: BgmRuntimeStatus | null;
  onUseLocal: () => void;
}): ReactElement {
  if (isCloud) {
    return activeCloud === undefined ? (
      <span style={{ color: tokens.textTertiary }}>未启用云端配置，先在下方启用一条</span>
    ) : (
      <span style={{ display: 'inline-flex', alignItems: 'center', gap: tokens.spaceSm, flexWrap: 'wrap', color: tokens.colorSuccess }}>
        云端模型：{activeCloud.name}（{activeCloud.model}）
        <Button size="small" onClick={onUseLocal}>
          切回本地
        </Button>
      </span>
    );
  }
  if (activeCloud !== undefined) {
    return (
      <span style={{ fontSize: tokens.text.badge.size, lineHeight: tokens.text.badge.leading, color: tokens.colorWarning }}>
        云端配置启用中，后端生成仍走 Fun-Music
      </span>
    );
  }
  if (runtime === null) {
    return <span style={{ color: tokens.textTertiary }}>运行环境状态未知</span>;
  }
  if (runtime.installed) {
    return (
      <span style={{ color: tokens.colorSuccess }}>
        运行环境就绪（audio.cpp）
      </span>
    );
  }
  return (
    <span style={{ display: 'inline-flex', alignItems: 'center', gap: tokens.spaceSm, flexWrap: 'wrap' }}>
      <a href="#/engines/runtime">去运行环境安装</a>
      <span style={{ fontSize: tokens.text.badge.size, lineHeight: tokens.text.badge.leading, color: tokens.textTertiary }}>
        本地 ACE-Step 生成需要；只用云端 Fun-Music 可跳过
      </span>
    </span>
  );
}

function AssetGroup({
  title,
  hint,
  models,
  reports,
  onChanged,
}: {
  title: string;
  hint?: string;
  models: readonly ModelInfo[];
  reports: DomainTabProps['reports'];
  onChanged: () => void;
}): ReactElement | null {
  if (models.length === 0) return null;
  return (
    <div style={{ display: 'grid', gap: tokens.spaceSm }}>
      <div style={{ display: 'flex', alignItems: 'baseline', gap: tokens.spaceSm, flexWrap: 'wrap' }}>
        <span style={{ fontSize: tokens.text.meta.size, fontWeight: 600, color: tokens.textSecondary }}>
          {title}
        </span>
        {hint !== undefined && (
          <span style={{ fontSize: tokens.text.badge.size, color: tokens.textTertiary }}>{hint}</span>
        )}
      </div>
      {models.map((model) => (
        <AssetRow
          key={model.model_id}
          model={model}
          reports={reports}
          onChanged={onChanged}
        />
      ))}
    </div>
  );
}

/** ``size_label``（"~4.8GB" / "~337MB"）→ 字节估算。解析不了给 0，不猜数字。 */
function parseSizeLabel(label?: string): number {
  const match = /([\d.]+)\s*(GB|MB)/i.exec(label ?? '');
  if (match === null) return 0;
  const value = Number(match[1] ?? 0);
  return (match[2] ?? '').toUpperCase() === 'GB' ? value * 1024 ** 3 : value * 1024 ** 2;
}

/** 粗估体积：不足 1GB 说 MB，够 1GB 说一位小数——清单里的数字都是「约」。 */
function roughSize(bytes: number): string {
  if (bytes <= 0) return '体积未知';
  const gb = bytes / 1024 ** 3;
  return gb < 1 ? `约 ${String(Math.round(bytes / 1024 ** 2))}MB` : `约 ${gb.toFixed(1)}GB`;
}

/**
 * 本地 BGM 就位清单：只在真缺东西时出现。
 *
 * 运行环境由 audio.cpp 统一提供，模型只有一份 q8 GGUF。这里把缺件合成
 * 一条带顺序的动作 —— 先运行时、再模型，装齐后横幅自己消失。
 */
function SetupChecklist({
  models,
  runtime,
  setNotice,
  onChanged,
}: {
  models: readonly ModelInfo[];
  runtime: BgmRuntimeStatus | null;
  setNotice: (text: string) => void;
  onChanged: () => void;
}): ReactElement | null {
  const [busy, setBusy] = useState(false);
  const required = models.filter((model) => model.required);
  const optional = models.filter((model) => !model.required);
  const missing = required.filter((model) => model.status !== 'installed');
  // runtime === null 是「状态未知」，不能当成缺——否则每进一次页面就催一遍安装
  const envMissing = runtime !== null && !runtime.installed;
  if (missing.length === 0 && !envMissing) return null;

  const missingBytes = missing.reduce((sum, model) => sum + parseSizeLabel(model.size_label), 0);
  const installedRequired = required.length - missing.length;
  const optionalInstalled = optional.filter((model) => model.status === 'installed').length;

  const run = async (): Promise<void> => {
    setBusy(true);
    const done: string[] = [];
    try {
      for (const model of missing) {
        await modelsApi.download(model.model_id);
        done.push(model.name);
      }
      setNotice(
        `已提交 ${String(done.length)} 个安装任务：${done.join('、')}——`
        + '进度看日志面板，装完刷新本页',
      );
      onChanged();
    } catch (exc) {
      setNotice(
        `提交失败${done.length > 0 ? `（已提交 ${String(done.length)} 项）` : ''}：${errText(exc)}`,
      );
    } finally {
      setBusy(false);
    }
  };

  return (
    <div
      style={{
        display: 'grid',
        gap: tokens.spaceSm,
        padding: tokens.spaceMd,
        border: `1px solid ${tokens.colorWarning}`,
        borderRadius: tokens.radiusControl,
      }}
    >
      <div style={{ fontWeight: tokens.text.body.weightActive, color: tokens.textPrimary }}>
        本地 BGM 还差 {String(missing.length + (envMissing ? 1 : 0))} 项，补齐即可生成
      </div>
      <div style={{ fontSize: tokens.text.meta.size, lineHeight: tokens.text.meta.leading, color: tokens.textSecondary }}>
        <div>
          ① 运行环境：
          {envMissing ? (
            <span>
              未安装（由 audio.cpp 提供，模型另下）· <a href="#/engines/runtime">去运行环境处理</a>
            </span>
          ) : '已就绪'}
        </div>
        <div>
          ② 必需模型：{String(installedRequired)}/{String(required.length)} 件已装
          {missing.length > 0
            ? `，缺 ${missing.map((model) => model.name).join('、')}（${roughSize(missingBytes)}）`
            : ''}
        </div>
        {optional.length > 0 && (
          <div>
            ③ 可选模型：{String(optionalInstalled)}/{String(optional.length)} 件（不装也能生成）
          </div>
        )}
      </div>
      <div style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceMd, flexWrap: 'wrap' }}>
        <Button
          type="primary"
          loading={busy}
          onClick={() => {
            void run();
          }}
        >
          下载缺的模型
        </Button>
        <span style={{ fontSize: tokens.text.badge.size, color: tokens.textTertiary }}>
          运行环境在「运行环境」页签处理；模型装完不用选「生效」，直接到上方生成 BGM
        </span>
      </div>
    </div>
  );
}

function AssetRow({
  model,
  reports,
  onChanged,
}: {
  model: ModelInfo;
  reports: DomainTabProps['reports'];
  onChanged: () => void;
}): ReactElement {
  const state = assetState(model, reportFor(reports, model.model_id));
  return (
    <div
      style={{
        display: 'grid',
        gridTemplateColumns: 'minmax(0,1fr) auto auto',
        gap: tokens.spaceMd,
        alignItems: 'center',
        padding: `${tokens.spaceSm} ${tokens.spaceMd}`,
        border: `1px solid ${tokens.borderSecondary}`,
        borderRadius: tokens.radiusControl,
      }}
    >
      <div style={{ minWidth: 0 }}>
        <div style={{ fontWeight: tokens.text.body.weightActive }}>{model.name}</div>
        <div style={{ fontSize: tokens.text.meta.size, color: tokens.textSecondary }}>
          {model.size_label} · {model.notes ?? model.desc}
        </div>
      </div>
      <StateBadge state={state} />
      <DownloadSourceButton model={model} onChanged={onChanged} />
    </div>
  );
}
