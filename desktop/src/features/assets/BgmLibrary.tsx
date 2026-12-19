/** BGM 曲库：资源库中的内容资产页，承载试听 / 导入 / 重扫与 AI 生成入口；引擎与模型配置在引擎中心。 */
import {
  FolderOpenOutlined,
  ImportOutlined,
  PauseCircleOutlined,
  PlayCircleOutlined,
  ReloadOutlined,
  ThunderboltOutlined,
} from '@ant-design/icons';
import { Alert, Button, Modal, Select, Space, Table, Tabs } from 'antd';
import { useCallback, useEffect, useRef, useState, type ReactElement } from 'react';
import { useSearchParams } from 'react-router-dom';
import type {
  BgmEmotion,
  BgmImportResult,
  BgmLibrary as BgmLibraryData,
  BgmTrackRow,
} from '@dramaclip/protocol';
import { PageSection } from '../../components/layout/PageKit';
import { bgmApi, mediaUrl, pickAudioFiles, pickFolder } from '../../services/client';
import { tokens } from '../../styles/theme';
import { BGM_EMOTIONS } from './bgmEmotions';
import { BgmGenerateDrawer } from './BgmGenerateDrawer';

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
  const [importOpen, setImportOpen] = useState(false);
  const [generateOpen, setGenerateOpen] = useState(false);
  const [searchParams, setSearchParams] = useSearchParams();

  // 引擎中心「去生成」带 ?generate=1 深链：进曲库直接展开生成抽屉。
  useEffect(() => {
    if (searchParams.get('generate') === '1') setGenerateOpen(true);
  }, [searchParams]);

  const closeGenerate = (): void => {
    setGenerateOpen(false);
    if (searchParams.has('generate')) {
      const next = new URLSearchParams(searchParams);
      next.delete('generate');
      setSearchParams(next, { replace: true });
    }
    // 生成是异步作业，关闭时刷新一次曲库，尽量带回已入库的曲目。
    onChanged();
  };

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
    <>
    <PageSection>
      <LibraryToolbar
        onGenerate={() => { setGenerateOpen(true); }}
        onImport={() => { setImportOpen(true); }}
        onRescan={() => { void rescan(); }}
      />
      <EmotionTabs lib={lib} filter={filter} onChange={setFilter} />
      {lib !== null && lib.tracks.length === 0 && (
        <EmptyLibraryGuide
          onImport={() => { setImportOpen(true); }}
          onGenerate={() => { setGenerateOpen(true); }}
        />
      )}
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
    <BgmImportModal
      open={importOpen}
      onClose={() => { setImportOpen(false); }}
      onImported={onChanged}
    />
    <BgmGenerateDrawer open={generateOpen} onClose={closeGenerate} />
    </>
  );
}

function LibraryToolbar({
  onGenerate,
  onImport,
  onRescan,
}: {
  onGenerate: () => void;
  onImport: () => void;
  onRescan: () => void;
}): ReactElement {
  return (
    <div style={{ display: 'flex', justifyContent: 'flex-end', marginBottom: tokens.spaceXs }}>
      <Space size="small">
        <Button size="small" type="primary" icon={<ThunderboltOutlined />} onClick={onGenerate}>
          AI 生成配乐
        </Button>
        <Button size="small" icon={<ImportOutlined />} onClick={onImport}>
          导入音乐
        </Button>
        <Button size="small" icon={<ReloadOutlined />} onClick={onRescan}>
          重扫目录
        </Button>
      </Space>
    </div>
  );
}

function EmotionTabs({
  lib,
  filter,
  onChange,
}: {
  lib: BgmLibraryData | null;
  filter: string;
  onChange: (key: string) => void;
}): ReactElement {
  return (
    <Tabs
      size="small"
      activeKey={filter}
      onChange={onChange}
      items={[
        { key: 'all', label: `全部（${String(lib?.tracks.length ?? 0)}）` },
        ...BGM_EMOTIONS.map((emotion) => {
          const group = lib?.groups.find((item) => item.emotion === emotion.key);
          return { key: emotion.key, label: `${emotion.label}（${String(group?.count ?? 0)}）` };
        }),
      ]}
    />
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

function EmptyLibraryGuide({
  onImport,
  onGenerate,
}: {
  onImport: () => void;
  onGenerate: () => void;
}): ReactElement {
  return (
    <Alert
      type="info"
      showIcon
      title="曲库为空——三种就位方式"
      description={
        <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceXs }}>
          <span>
            ① 已有音乐文件：
            <Button type="link" size="small" icon={<ImportOutlined />} onClick={onImport}>
              选择文件或文件夹导入
            </Button>
            自动归入所选情绪；也可手动放进 数据目录 的 bgm 文件夹后点「重扫目录」
          </span>
          <span>② 可信来源：archive.org 的 Kevin MacLeod 集合（CC0/PDM 1.0）</span>
          <span>
            ③ 用 ACE-Step 或云端 Fun-Music 生成：点
            <Button type="link" size="small" icon={<ThunderboltOutlined />} onClick={onGenerate}>
              AI 生成配乐
            </Button>
            （首次需在「引擎 · 配乐 BGM」装好模型与运行时），完成后自动入曲库
          </span>
        </div>
      }
    />
  );
}

const baseName = (path: string): string => path.replaceAll('\\', '/').split('/').filter(Boolean).pop() ?? path;

function BgmImportModal({
  open,
  onClose,
  onImported,
}: {
  open: boolean;
  onClose: () => void;
  onImported: () => void;
}): ReactElement {
  const [emotion, setEmotion] = useState<BgmEmotion>('default');
  const [paths, setPaths] = useState<string[]>([]);
  const [picking, setPicking] = useState(false);
  const [importing, setImporting] = useState(false);
  const [result, setResult] = useState<BgmImportResult | null>(null);
  const [failed, setFailed] = useState('');

  const reset = (): void => {
    setEmotion('default');
    setPaths([]);
    setResult(null);
    setFailed('');
  };
  const close = (): void => {
    if (importing) return;
    reset();
    onClose();
  };

  const chooseFiles = async (): Promise<void> => {
    setPicking(true);
    setFailed('');
    try {
      const picked = await pickAudioFiles();
      if (picked.length > 0) {
        setPaths(picked);
        setResult(null);
      }
    } catch (exc) {
      setFailed(errText(exc));
    } finally {
      setPicking(false);
    }
  };

  const chooseFolder = async (): Promise<void> => {
    setPicking(true);
    setFailed('');
    try {
      const folder = await pickFolder();
      if (folder !== null) {
        setPaths([folder]);
        setResult(null);
      }
    } catch (exc) {
      setFailed(errText(exc));
    } finally {
      setPicking(false);
    }
  };

  const start = async (): Promise<void> => {
    if (paths.length === 0 || importing) return;
    setImporting(true);
    setFailed('');
    setResult(null);
    try {
      const imported = await bgmApi.importTracks({ paths, emotion });
      setResult(imported);
      if (imported.total > 0) onImported();
    } catch (exc) {
      setFailed(`导入失败：${errText(exc)}`);
    } finally {
      setImporting(false);
    }
  };

  return (
    <Modal
      open={open}
      title="导入音乐到曲库"
      onCancel={close}
      width={560}
      destroyOnHidden
      footer={
        <ImportFooter
          hasResult={result !== null}
          importing={importing}
          canStart={paths.length > 0}
          onClose={close}
          onStart={() => { void start(); }}
        />
      }
    >
      <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceMd }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceSm }}>
          <span style={{ fontSize: tokens.text.meta.size, color: tokens.textSecondary }}>归入情绪</span>
          <Select
            size="small"
            style={{ width: 160 }}
            value={emotion}
            disabled={importing || result !== null}
            options={BGM_EMOTIONS.map((item) => ({ value: item.key, label: item.label }))}
            onChange={(value: BgmEmotion) => { setEmotion(value); }}
          />
        </div>

        {result === null && (
          <SourcePicker
            picking={picking}
            importing={importing}
            paths={paths}
            onPickFiles={() => { void chooseFiles(); }}
            onPickFolder={() => { void chooseFolder(); }}
          />
        )}

        {failed !== '' && <Alert type="error" showIcon title={failed} />}
        {result !== null && <ImportResultView result={result} />}
      </div>
    </Modal>
  );
}

function ImportFooter({
  hasResult,
  importing,
  canStart,
  onClose,
  onStart,
}: {
  hasResult: boolean;
  importing: boolean;
  canStart: boolean;
  onClose: () => void;
  onStart: () => void;
}): ReactElement {
  if (hasResult) {
    return <Button type="primary" onClick={onClose}>完成</Button>;
  }
  return (
    <Space>
      <Button onClick={onClose} disabled={importing}>取消</Button>
      <Button type="primary" loading={importing} disabled={!canStart} onClick={onStart}>
        开始导入
      </Button>
    </Space>
  );
}

function SourcePicker({
  picking,
  importing,
  paths,
  onPickFiles,
  onPickFolder,
}: {
  picking: boolean;
  importing: boolean;
  paths: string[];
  onPickFiles: () => void;
  onPickFolder: () => void;
}): ReactElement {
  return (
    <>
      <Space>
        <Button
          size="small"
          icon={<ImportOutlined />}
          loading={picking}
          disabled={importing}
          onClick={onPickFiles}
        >
          选择音频文件
        </Button>
        <Button
          size="small"
          icon={<FolderOpenOutlined />}
          loading={picking}
          disabled={importing}
          onClick={onPickFolder}
        >
          选择文件夹
        </Button>
      </Space>
      <SelectedSources paths={paths} />
      {importing && (
        <span style={{ fontSize: tokens.text.badge.size, color: tokens.textTertiary }}>
          正在复制并测量时长，文件较多时需要一些时间…
        </span>
      )}
    </>
  );
}

function SelectedSources({ paths }: { paths: string[] }): ReactElement {
  if (paths.length === 0) {
    return (
      <div style={{ fontSize: tokens.text.badge.size, color: tokens.textTertiary }}>
        支持 mp3 / wav / m4a / flac / ogg；文件夹会递归收集，源文件保留不移动。
      </div>
    );
  }
  const shown = paths.slice(0, 6);
  return (
    <div
      style={{
        background: tokens.bgInput,
        border: `1px solid ${tokens.borderSecondary}`,
        borderRadius: tokens.radiusControl,
        padding: `${tokens.spaceSm} ${tokens.spaceMd}`,
        display: 'flex',
        flexDirection: 'column',
        gap: 2,
        maxHeight: 160,
        overflow: 'auto',
      }}
    >
      <span style={{ fontSize: tokens.text.badge.size, color: tokens.textSecondary, marginBottom: 4 }}>
        已选 {paths.length} 项
      </span>
      {shown.map((path) => (
        <span
          key={path}
          title={path}
          style={{
            fontSize: tokens.text.badge.size,
            color: tokens.textSecondary,
            whiteSpace: 'nowrap',
            overflow: 'hidden',
            textOverflow: 'ellipsis',
          }}
        >
          {baseName(path)}
        </span>
      ))}
      {paths.length > shown.length && (
        <span style={{ fontSize: tokens.text.badge.size, color: tokens.textTertiary }}>
          另有 {paths.length - shown.length} 项…
        </span>
      )}
    </div>
  );
}

function ImportResultView({ result }: { result: BgmImportResult }): ReactElement {
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceSm }}>
      <Alert
        type={result.total > 0 ? 'success' : 'warning'}
        showIcon
        title={result.total > 0 ? `成功导入 ${String(result.total)} 首` : '没有文件被导入'}
      />
      {result.skipped.length > 0 && (
        <div
          style={{
            maxHeight: 200,
            overflow: 'auto',
            display: 'flex',
            flexDirection: 'column',
            gap: 4,
          }}
        >
          {result.skipped.map((item, index) => (
            <div
              key={`${item.source}-${String(index)}`}
              style={{ fontSize: tokens.text.badge.size, color: tokens.textSecondary }}
            >
              <span style={{ color: tokens.textPrimary }}>{baseName(item.source)}</span>
              <span style={{ color: tokens.textTertiary }}> — {item.reason}</span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
