/** 配乐 BGM 域：ACE-Step 运行环境 + 模型资产 + 生成面板 + 曲库一览。

 与 ASR/TTS 域的分工差异：配乐没有「选为生效」——模型装好即可用，生成是显式
 动作（离线批量入库，导出选曲链零改动消费）；曲库清单来自 bgm_tracks 表（服务端
 已入库的事实），不是资产目录扫描。 */
import {
  PauseCircleOutlined,
  PlayCircleOutlined,
  ReloadOutlined,
  ThunderboltOutlined,
} from '@ant-design/icons';
import { Alert, Button, Checkbox, Input, InputNumber, Select, Table, Tabs } from 'antd';
import type { ReactElement } from 'react';
import { useCallback, useEffect, useRef, useState } from 'react';
import type {
  BgmEmotion,
  BgmLibrary,
  BgmRuntimeStatus,
  BgmTrackRow,
  EngineConfig,
  ModelInfo,
} from '@dramaclip/protocol';
import { PageSection } from '../../components/layout/PageKit';
import { bgmApi, mediaUrl, modelsApi, musicRuntimeApi } from '../../services/client';
import { tokens } from '../../styles/theme';
import { CloudConfigsPane, useDomainTabState } from './CloudDomainUI';
import { DownloadSourceButton } from './ModelDownloadPopover';
import { StateBadge } from './AssetKit';
import type { DomainTabProps } from './EnginesPage';
import { assetState, reportFor } from './assetState';

const EMOTIONS: readonly { key: BgmEmotion; label: string }[] = [
  { key: 'default', label: '默认' },
  { key: 'anger', label: '愤怒' },
  { key: 'triumph', label: '胜利' },
  { key: 'suspense', label: '悬疑' },
  { key: 'sadness', label: '悲情' },
];

const errText = (exc: unknown): string => (exc instanceof Error ? exc.message : String(exc));

function useBgmPlayer(onStop: (message: string) => void): {
  playingPath: string | null;
  toggle: (path: string) => void;
} {
  const [playingPath, setPlayingPath] = useState<string | null>(null);
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const playingRef = useRef<string | null>(null);

  const stop = useCallback((): void => {
    if (audioRef.current !== null) {
      audioRef.current.pause();
      audioRef.current = null;
    }
    playingRef.current = null;
    setPlayingPath(null);
  }, []);

  const toggle = useCallback(
    (path: string): void => {
      if (audioRef.current !== null && playingRef.current === path) {
        stop();
        return;
      }
      if (audioRef.current !== null) {
        audioRef.current.pause();
      }
      const element = new Audio(mediaUrl(path));
      // 身份守卫：切曲/暂停会让旧元素的 pending play() 以 AbortError 迟到失败——
      // 只有当前元素仍是活跃元素时才清理状态，否则孤儿化新曲/误报失败。
      const mine = (): boolean => audioRef.current === element;
      element.onended = () => {
        if (!mine()) return;
        audioRef.current = null;
        playingRef.current = null;
        setPlayingPath(null);
      };
      audioRef.current = element;
      playingRef.current = path;
      setPlayingPath(path);
      element.play().catch(() => {
        if (!mine()) return;
        audioRef.current = null;
        playingRef.current = null;
        setPlayingPath(null);
        onStop('试听播放失败（文件不可读或格式不支持）');
      });
    },
    [onStop, stop],
  );
  useEffect(() => stop, [stop]);
  return { playingPath, toggle };
}

export function MusicTab({ domain }: { domain: DomainTabProps }): ReactElement {
  const musicModels = domain.models.filter(
    (model) => model.kind === 'music' && model.cloud !== true,
  );
  const requiredModels = musicModels.filter((model) => model.required);
  const optionalModels = musicModels.filter((model) => !model.required);
  const [notice, setNotice] = useState('');
  const { cloud, pane, setPane, activeCloud, segment } = useDomainTabState(
    'music_cloud',
    domain.onChanged,
  );
  const refresh = useCallback(() => {
    bgmApi.runtimeStatus().then(setRuntime).catch(() => { setRuntime(null); });
    bgmApi.library().then(setLib).catch(() => { setLib(null); });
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
  const [lib, setLib] = useState<BgmLibrary | null>(null);

  useEffect(() => {
    refresh();
  }, [refresh, domain.models]);

  return (
    <div style={{ display: 'grid', gap: tokens.spaceLg }}>
      <div style={{ display: 'flex', justifyContent: 'flex-end' }}>{segment}</div>
      {pane === 'cloud' ? (
        <>
          <GeneratePanel
            mode="cloud"
            activeCloud={activeCloud}
            runtime={runtime}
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
              description="后端按当前设置走云端 Fun-Music；本地 ACE-Step 的运行环境和曲库仍可查看。"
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
                  title="可选增强"
                  hint="不装也能出曲，装了结构/和声更稳"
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
      <LibraryCard lib={lib} setNotice={setNotice} onChanged={refresh} />
    </div>
  );
}

function GeneratePanel({
  mode,
  activeCloud,
  runtime,
  notice,
  setNotice,
  onSubmitted,
  onUseLocal,
}: {
  mode: 'local' | 'cloud';
  activeCloud?: EngineConfig;
  runtime: BgmRuntimeStatus | null;
  notice: string;
  setNotice: (text: string) => void;
  onSubmitted: () => void;
  onUseLocal: () => void;
}): ReactElement {
  const [selected, setSelected] = useState<readonly BgmEmotion[]>(['default']);
  const [perEmotion, setPerEmotion] = useState<number>(1);
  const [duration, setDuration] = useState<120 | 180>(120);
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
      });
      setNotice(
        isCloud
          ? `云端生成任务已提交（${String(selected.length)} 情绪 × ${String(perEmotion)} 首）——`
            + '时长以模型返回为准，完成后曲库自动入库'
          : `生成任务已提交（${String(selected.length)} 情绪 × ${String(perEmotion)} 首，`
            + `${String(duration)}s 档）——进度看日志面板，完成后曲库自动入库`,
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
            options={EMOTIONS.map((e) => ({ label: e.label, value: e.key }))}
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
                options={[
                  { value: 120, label: '120 秒' },
                  { value: 180, label: '180 秒' },
                ]}
              />
            </>
          )}
        </div>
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
            setNotice={setNotice}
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
  setNotice,
  onUseLocal,
}: {
  isCloud: boolean;
  activeCloud?: EngineConfig;
  runtime: BgmRuntimeStatus | null;
  setNotice: (text: string) => void;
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
        运行环境就绪（torch {runtime.torch_variant}）
      </span>
    );
  }
  return (
    <span style={{ display: 'inline-flex', alignItems: 'center', gap: tokens.spaceSm, flexWrap: 'wrap' }}>
      <Button
        onClick={() => {
          void musicRuntimeApi.install()
            .then(() => { setNotice('运行环境安装任务已提交——进度看日志面板'); })
            .catch((exc: unknown) => { setNotice(`安装提交失败：${errText(exc)}`); });
        }}
      >
        安装运行环境（首次约 3-6GB）
      </Button>
      <span style={{ fontSize: tokens.text.badge.size, lineHeight: tokens.text.badge.leading, color: tokens.textTertiary }}>
        本地 ACE-Step 生成需要；只用云端 Fun-Music 可跳过
      </span>
    </span>
  );
}

function LibraryCard({
  lib,
  setNotice,
  onChanged,
}: {
  lib: BgmLibrary | null;
  setNotice: (text: string) => void;
  onChanged: () => void;
}): ReactElement {
  const { playingPath, toggle } = useBgmPlayer(setNotice);
  const [filter, setFilter] = useState<string>('all');
  const rescan = async (): Promise<void> => {
    setNotice('');
    try {
      const result = await bgmApi.rescan();
      const skipped = result.skipped?.length ?? 0;
      setNotice(
        `重扫完成：入库 ${String(result.tracks)} 首`
        + (skipped > 0 ? `，跳过 ${String(skipped)} 首（看日志）` : ''),
      );
      onChanged();
    } catch (exc) {
      setNotice(`重扫失败：${errText(exc)}`);
    }
  };
  const tracks = [...(lib?.tracks ?? [])]
    .filter((t) => filter === 'all' || t.emotion === filter)
    .sort(
      (a, b) => a.emotion.localeCompare(b.emotion) || a.file_path.localeCompare(b.file_path),
    );
  return (
    <PageSection
      title="曲库"
      extra={
        <Button
          size="small"
          icon={<ReloadOutlined />}
          onClick={() => {
            void rescan();
          }}
        >
          重扫目录
        </Button>
      }
    >
      <Tabs
        size="small"
        activeKey={filter}
        onChange={setFilter}
        items={[
          { key: 'all', label: `全部（${String(lib?.tracks.length ?? 0)}）` },
          ...EMOTIONS.map((e) => {
            const group = lib?.groups.find((g) => g.emotion === e.key);
            return {
              key: e.key,
              label: `${e.label}（${String(group?.count ?? 0)}）`,
            };
          }),
        ]}
      />
      {lib !== null && lib.tracks.length === 0 && <EmptyLibraryGuide />}
      <Table
        size="small"
        rowKey="id"
        pagination={{ pageSize: 20, hideOnSinglePage: true }}
        dataSource={tracks.map((t) => ({ ...t }))}
        columns={[
          {
            title: '情绪',
            dataIndex: 'emotion',
            width: 90,
            render: (v: string) => EMOTIONS.find((e) => e.key === v)?.label ?? v,
          },
          {
            title: '曲目',
            dataIndex: 'file_path',
            render: (_: unknown, row: BgmTrackRow) =>
              row.file_path.replaceAll('\\', '/').split('/').pop(),
          },
          {
            title: '时长',
            dataIndex: 'duration_s',
            width: 90,
            render: (v: number) => `${String(Math.round(v))}s`,
          },
          {
            title: 'BPM',
            dataIndex: 'bpm',
            width: 80,
            render: (v: number | null) => (v == null ? '—' : String(v)),
          },
          {
            title: '来源',
            dataIndex: 'license',
            width: 150,
            render: (v: string, row: BgmTrackRow) =>
              row.license.includes('本地生成') ? 'ACE-Step 生成' : v || row.attribution || '手工投放',
          },
          {
            title: '',
            key: 'play',
            width: 70,
            render: (_: unknown, row: BgmTrackRow) => (
              <PlayButton
                path={row.file_path}
                active={playingPath === row.file_path}
                onToggle={toggle}
              />
            ),
          },
        ]}
      />
    </PageSection>
  );
}

function PlayButton({
  path,
  active,
  onToggle,
}: {
  path: string;
  active: boolean;
  onToggle: (path: string) => void;
}): ReactElement {
  return (
    <Button
      size="small"
      type={active ? 'primary' : 'default'}
      icon={active ? <PauseCircleOutlined /> : <PlayCircleOutlined />}
      onClick={() => {
        onToggle(path);
      }}
    >
      {active ? '停止' : '试听'}
    </Button>
  );
}

/** 一块资产分组：小标题 + 若干 AssetRow。配乐的四件套必须分「必需/可选」——
 * 用户进这一页的第一个问题就是「我该下哪几个」，平铺四行等于没回答。 */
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
 * 用户的困惑不是「模型太多」，而是「不知道要下哪几个、下完还差不差东西」：
 * 运行环境在生成面板里、四件模型在下面平铺，两处各说一半。这里把它们合成
 * 一条带顺序的动作 —— 先运行环境、再必需模型，装完横幅自己消失。
 * 可选件（LM 0.6B）只报状态，不进按钮。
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
      if (envMissing) {
        await musicRuntimeApi.install();
        done.push('运行环境');
      }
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
          {envMissing ? '未安装（首次约 3–6GB，装的是音乐推理依赖）' : '已就绪'}
        </div>
        <div>
          ② 必需模型：{String(installedRequired)}/{String(required.length)} 件已装
          {missing.length > 0
            ? `，缺 ${missing.map((model) => model.name).join('、')}（${roughSize(missingBytes)}）`
            : ''}
        </div>
        {optional.length > 0 && (
          <div>
            ③ 可选增强：{String(optionalInstalled)}/{String(optional.length)} 件（不装也能生成）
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
          {envMissing ? '安装环境并下载缺的模型' : '下载缺的模型'}
        </Button>
        <span style={{ fontSize: tokens.text.badge.size, color: tokens.textTertiary }}>
          装完不用选「生效」，直接到上方生成 BGM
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


/** 空曲库指引（W15）：三条就位方式——自备 CC0 / 可信来源 / ACE-Step 生成。
 * 只在曲库扫描成功且零曲目时出现；有曲目不占屏。 */
function EmptyLibraryGuide(): ReactElement {
  return (
    <Alert
      type="info"
      showIcon
      title="曲库为空——三种就位方式"
      description={
        <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceXs }}>
          <span>
            ① 自备 CC0 素材：在 数据目录 的 bgm 文件夹下按情绪建子目录（default /
            愤怒 / 胜利 / 悬疑 / 悲情），把音频文件放进去，然后点上方「重扫目录」
          </span>
          <span>
            ② 可信来源：archive.org 的 Kevin MacLeod 集合（CC0/PDM 1.0，本机首批曲目的同源）
          </span>
          <span>③ 装上方 ACE-Step 运行环境按情绪程序化生成（生成产物自动入库）</span>
        </div>
      }
    />
  );
}
