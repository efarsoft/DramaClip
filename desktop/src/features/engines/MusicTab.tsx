/** 配乐 BGM 引擎域：本地 ACE-Step 模型资产 + 云端 Fun-Music 端点；运行环境统一去「运行环境」页签。
 *
 *  生成工作台与曲库已移到「资源库 → BGM 曲库」（AI 生成抽屉）：生成是内容生产动作，
 *  产物直接入 bgm_tracks。本页只回答模型装没装、运行时缺不缺、云端端点怎么配。 */
import { Alert, Button } from 'antd';
import { useCallback, useEffect, useState } from 'react';
import type { ReactElement } from 'react';
import type { BgmRuntimeStatus, ModelInfo } from '@dramaclip/protocol';
import { PageSection } from '../../components/layout/PageKit';
import { bgmApi, modelsApi } from '../../services/client';
import { tokens } from '../../styles/theme';
import { CloudConfigsPane, useDomainTabState } from './CloudDomainUI';
import { DownloadSourceButton } from './ModelDownloadPopover';
import { StateBadge } from './AssetKit';
import type { DomainTabProps } from './EnginesPage';
import { assetState, reportFor } from './assetState';
import { RuntimeNotice } from './RuntimeNotice';

const CLOUD_NOTE =
  '云端配乐走百炼 Fun-Music（邀测）：先在百炼控制台开通，接口地址填控制台给的 Workspace 专属音乐端点；启用后在资源库生成时走云端，按模型实际时长计费。'
  + '云端只接收风格描述与纯器乐开关，不上传剧集视频、音频或歌词；本地 ACE-Step 与曲库不受影响。';

const GENERATE_DEEP_LINK = '#/assets/bgm?generate=1';

const errText = (exc: unknown): string => (exc instanceof Error ? exc.message : String(exc));

export function MusicTab({ domain }: { domain: DomainTabProps }): ReactElement {
  const musicModels = domain.models.filter(
    (model) => model.kind === 'music' && model.cloud !== true && model.engine === 'audiocpp',
  );
  const requiredModels = musicModels.filter((model) => model.required);
  const optionalModels = musicModels.filter((model) => !model.required);
  const [notice, setNotice] = useState('');
  const { cloud, pane, activeCloud, segment } = useDomainTabState(
    'music_cloud',
    domain.onChanged,
  );
  const refresh = useCallback(() => {
    bgmApi.runtimeStatus().then(setRuntime).catch(() => { setRuntime(null); });
  }, []);
  /** 云端配置启用中时，本地生成会被后端导到云端；这里提供一键切回本地端点。 */
  const useLocal = useCallback(() => {
    void cloud.enableLocal().then(() => {
      domain.onChanged();
      refresh();
    });
  }, [cloud, domain, refresh]);
  const [runtime, setRuntime] = useState<BgmRuntimeStatus | null>(null);

  useEffect(() => {
    refresh();
  }, [refresh, domain.models]);

  return (
    <div style={{ display: 'grid', gap: tokens.spaceLg }}>
      <RuntimeNotice domain="配乐 BGM" />
      <div style={{ display: 'flex', justifyContent: 'flex-end' }}>{segment}</div>
      {pane === 'cloud' ? (
        <PageSection title="云端配置">
          <CloudConfigsPane
            domain="music_cloud"
            actions={cloud}
            onChanged={domain.onChanged}
            note={CLOUD_NOTE}
          />
        </PageSection>
      ) : (
        <>
          {activeCloud !== undefined && (
            <Alert
              type="warning"
              showIcon
              title={`云端配乐「${activeCloud.name}」已启用，资源库生成将走云端 Fun-Music`}
              description="后端按当前设置选择生成链路；切回本地后，资源库抽屉才使用 ACE-Step。"
              action={
                <Button size="small" onClick={useLocal}>
                  切回本地
                </Button>
              }
            />
          )}

          <PageSection title="生成配乐">
            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                gap: tokens.spaceMd,
                flexWrap: 'wrap',
              }}
            >
              <Button
                type="primary"
                onClick={() => {
                  window.location.hash = GENERATE_DEEP_LINK;
                }}
              >
                去资源库生成
              </Button>
              <span style={{ fontSize: tokens.text.meta.size, color: tokens.textTertiary }}>
                情绪、数量时长、精度与生成进度都在「资源库 → BGM 曲库 → AI 生成配乐」，完成后自动入曲库。
              </span>
            </div>
          </PageSection>

          <PageSection title="模型资产">
            <div style={{ display: 'grid', gap: tokens.spaceMd }}>
              <SetupChecklist
                models={musicModels}
                runtime={runtime}
                setNotice={setNotice}
                onChanged={domain.onChanged}
              />
              {notice !== '' && (
                <div style={{ fontSize: tokens.text.meta.size, color: tokens.textSecondary }}>
                  {notice}
                </div>
              )}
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
        title="生成与曲库已移到资源库"
        description="这里只负责配乐引擎、模型与云端端点；试听、导入、标签与 AI 生成都在资源库 BGM 曲库。"
        action={<a href="#/assets/bgm">打开 BGM 曲库</a>}
      />
    </div>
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
              未安装（运行时缺失，模型另下）· <a href="#/engines/runtime">去运行环境处理</a>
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
          运行环境在「运行环境」页签处理；模型装完不用选「生效」，
          <a href={GENERATE_DEEP_LINK}>去资源库生成</a>。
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
