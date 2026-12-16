/** BGM 曲库：资源库中的内容资产页，与引擎中心的生成/模型配置分开。 */
import {
  PauseCircleOutlined,
  PlayCircleOutlined,
  ReloadOutlined,
} from '@ant-design/icons';
import { Alert, Button, Table, Tabs } from 'antd';
import { useCallback, useEffect, useRef, useState, type ReactElement } from 'react';
import type { BgmLibrary as BgmLibraryData, BgmTrackRow } from '@dramaclip/protocol';
import { PageSection } from '../../components/layout/PageKit';
import { bgmApi, mediaUrl } from '../../services/client';
import { tokens } from '../../styles/theme';
import { BGM_EMOTIONS } from './bgmEmotions';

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
      if (audioRef.current !== null) audioRef.current.pause();
      const element = new Audio(mediaUrl(path));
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

export function BgmLibrary(): ReactElement {
  const [lib, setLib] = useState<BgmLibraryData | null>(null);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const refresh = useCallback(() => {
    setError('');
    bgmApi.library().then(setLib).catch((exc: unknown) => {
      setLib(null);
      setError(errText(exc));
    });
  }, []);
  useEffect(() => {
    refresh();
  }, [refresh]);

  return (
    <div style={{ display: 'grid', gap: tokens.spaceMd }}>
      {error !== '' && (
        <Alert
          type="warning"
          showIcon
          title={`曲库读不出来：${error}`}
          action={<Button size="small" onClick={() => { refresh(); }}>重试</Button>}
        />
      )}
      {notice !== '' && (
        <div style={{ fontSize: tokens.text.meta.size, color: tokens.textSecondary }}>{notice}</div>
      )}
      <LibraryCard lib={lib} setNotice={setNotice} onChanged={refresh} />
    </div>
  );
}

function LibraryCard({
  lib,
  setNotice,
  onChanged,
}: {
  lib: BgmLibraryData | null;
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
    .filter((track) => filter === 'all' || track.emotion === filter)
    .sort((a, b) => a.emotion.localeCompare(b.emotion) || a.file_path.localeCompare(b.file_path));
  return (
    <PageSection
      title="BGM 曲库"
      extra={
        <Button size="small" icon={<ReloadOutlined />} onClick={() => { void rescan(); }}>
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
          ...BGM_EMOTIONS.map((emotion) => {
            const group = lib?.groups.find((item) => item.emotion === emotion.key);
            return { key: emotion.key, label: `${emotion.label}（${String(group?.count ?? 0)}）` };
          }),
        ]}
      />
      {lib !== null && lib.tracks.length === 0 && <EmptyLibraryGuide />}
      <Table
        size="small"
        rowKey="id"
        pagination={{ pageSize: 20, hideOnSinglePage: true }}
        dataSource={tracks.map((track) => ({ ...track }))}
        columns={[
          {
            title: '情绪',
            dataIndex: 'emotion',
            width: 90,
            render: (value: string) => BGM_EMOTIONS.find((emotion) => emotion.key === value)?.label ?? value,
          },
          {
            title: '曲目',
            dataIndex: 'file_path',
            render: (_: unknown, row: BgmTrackRow) => row.file_path.replaceAll('\\', '/').split('/').pop(),
          },
          { title: '时长', dataIndex: 'duration_s', width: 90, render: (value: number) => `${String(Math.round(value))}s` },
          { title: 'BPM', dataIndex: 'bpm', width: 80, render: (value: number | null) => (value == null ? '—' : String(value)) },
          {
            title: '来源',
            dataIndex: 'license',
            width: 150,
            render: (value: string, row: BgmTrackRow) =>
              value.includes('本地生成') ? 'ACE-Step 生成' : value || row.attribution || '手工投放',
          },
          {
            title: '',
            key: 'play',
            width: 70,
            render: (_: unknown, row: BgmTrackRow) => (
              <PlayButton path={row.file_path} active={playingPath === row.file_path} onToggle={toggle} />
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
      onClick={() => { onToggle(path); }}
    >
      {active ? '停止' : '试听'}
    </Button>
  );
}

function EmptyLibraryGuide(): ReactElement {
  return (
    <Alert
      type="info"
      showIcon
      title="曲库为空——三种就位方式"
      description={
        <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceXs }}>
          <span>① 自备 CC0 素材：在 数据目录 的 bgm 文件夹下按情绪建子目录，把音频文件放进去后点「重扫目录」</span>
          <span>② 可信来源：archive.org 的 Kevin MacLeod 集合（CC0/PDM 1.0）</span>
          <span>③ 去引擎中心 → 配乐 BGM 安装 ACE-Step 后生成，产物自动入库</span>
        </div>
      }
    />
  );
}
