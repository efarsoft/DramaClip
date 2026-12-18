/** 设置页外壳碎片：页头搜索、引擎跳转条、左锚点、吸底保存栏、存储与目录组。 */
import { Button } from 'antd';
import type { ReactElement } from 'react';
import { tokens } from '../../styles/theme';
import { BackupCard } from './BackupCard';
import { DataPathsCard } from './DataPathsCard';
import { ExportDirectoryCard } from './ExportDirectoryCard';
import { StorageCard } from './StorageCard';
import { SETTINGS_ANCHORS, scrollToAnchor } from './settingsNavigation';

const PAGE_SUB =
  '出片、配音、文案与分析的默认参数；模型与密钥在「引擎」页，数据目录、日志与成品目录在本页「存储与目录」。';

export function SettingsHeader({
  query,
  onQuery,
}: {
  query: string;
  onQuery: (next: string) => void;
}): ReactElement {
  return (
    <div className="dc-set-head">
      <div>
        <div className="dc-set-eyebrow">PREFERENCES</div>
        <h1 className="dc-set-title">偏好设置</h1>
        <div className="dc-set-sub">{PAGE_SUB}</div>
      </div>
      <input
        className="dc-set-search"
        type="search"
        aria-label="搜索设置项"
        placeholder="搜索设置项：响度 / 字幕 / OCR / 网关…"
        value={query}
        onChange={(event) => { onQuery(event.target.value); }}
      />
    </div>
  );
}

export function EngineStrip({ onOpenEngines }: { onOpenEngines: () => void }): ReactElement {
  return (
    <div className="dc-engine-strip">
      <span className="dc-es-lead">引擎与密钥</span>
      <span className="dc-es-text">
        文案 LLM、语音识别、配音 TTS 与模型下载统一在「引擎」页配置、诊断与安装。
      </span>
      <Button type="link" size="small" className="dc-es-open" onClick={onOpenEngines}>
        进入引擎页 →
      </Button>
    </div>
  );
}

export function AnchorNav({
  visibleIds,
  active,
}: {
  visibleIds: ReadonlySet<string>;
  active: string;
}): ReactElement {
  return (
    <nav className="dc-set-anchor" aria-label="设置分组">
      <div className="dc-a-cap">参数分组</div>
      {SETTINGS_ANCHORS.filter((a) => visibleIds.has(a.id)).map((a) => (
        <button
          key={a.id}
          type="button"
          className={`dc-a-item${active === a.id ? ' active' : ''}`}
          onClick={() => { scrollToAnchor(a.id); }}
        >
          {a.label}
        </button>
      ))}
    </nav>
  );
}

export function SaveBar({
  count,
  saving,
  onReset,
  onSave,
}: {
  count: number;
  saving: boolean;
  onReset: () => void;
  onSave: () => void;
}): ReactElement {
  return (
    <div className="dc-save-bar" role="status">
      <span className="dc-dirty-dot" />
      <span>已修改 {String(count)} 项，保存后对下一次规划 / 出片生效</span>
      <span className="dc-save-spacer" />
      <Button onClick={onReset}>还原</Button>
      <Button type="primary" loading={saving} onClick={onSave}>
        保存修改
      </Button>
    </div>
  );
}

export function StorageGroup({
  extraVisible,
  outputDir,
  savedOutputDir,
  onOutputChange,
  onImported,
}: {
  extraVisible: (key: string) => boolean;
  outputDir: string;
  savedOutputDir: string;
  onOutputChange: (next: string) => void;
  onImported: () => Promise<void>;
}): ReactElement {
  return (
    <div
      id="sec-storage"
      className="dc-set-section"
      style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceMd }}
    >
      {extraVisible('exportDir') && (
        <ExportDirectoryCard
          value={outputDir}
          savedValue={savedOutputDir}
          onChange={onOutputChange}
        />
      )}
      {extraVisible('storage') && <StorageCard />}
      {extraVisible('paths') && <DataPathsCard outputsPath={savedOutputDir} />}
      {extraVisible('backup') && <BackupCard onImported={onImported} />}
    </div>
  );
}
