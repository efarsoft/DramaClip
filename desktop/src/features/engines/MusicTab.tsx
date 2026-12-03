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
import { bgmApi, mediaUrl, musicRuntimeApi } from '../../services/client';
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
            <div style={{ display: 'grid', gap: tokens.spaceSm }}>
              {musicModels.map((model) => (
                <AssetRow
                  key={model.model_id}
                  model={model}
                  reports={domain.reports}
                  onChanged={domain.onChanged}
                />
              ))}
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
