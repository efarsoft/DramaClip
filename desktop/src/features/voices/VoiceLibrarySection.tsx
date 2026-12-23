/** 资源库 · 声音库：上下文剧集条 + 筛选工具行 + 分组列表 + 详情抽屉。
 *
 *  全局页不强绑「当前打开的剧」：没选剧时可以试听、导入、整理，点「选用到剧集」
 *  先选剧再绑定。试听错误按行隔离（`library.cardErrors[id]`），全局动作错误在页顶。
 *  剧内生产页的旁白选择仍在 `ProjectVoiceField`，绑定走同一个 `project.set_voice`。
 */
import {
  AudioOutlined,
  ImportOutlined,
  InfoCircleOutlined,
  PlusOutlined,
  ReloadOutlined,
  SearchOutlined,
  VideoCameraOutlined,
} from '@ant-design/icons';
import { Alert, Button, Input, Modal, Select, Tooltip } from 'antd';
import { useCallback, useEffect, useState, type ReactElement } from 'react';
import type { VoiceProfileView } from '@dramaclip/protocol';
import { SkeletonLines } from '../../components/SkeletonLines';
import { projectApi, voiceApi } from '../../services/client';
import { useUiStore } from '../../stores/ui';
import { tokens } from '../../styles/theme';
import { VoiceCard } from './VoiceCard';
import { VoiceDetailDrawer } from './VoiceDetailDrawer';
import type { VoiceLibrary } from './useVoiceLibrary';
import { VOICE_GROUP_LABELS, VOICE_GROUP_TIPS, voiceGroup, type VoiceGroupKey } from './voiceLibrary';

type ProjectOption = Awaited<ReturnType<typeof projectApi.list>>[number];
type FilterKey = 'all' | VoiceGroupKey;

const FILTERS: readonly { key: FilterKey; label: string }[] = [
  { key: 'all', label: '全部' },
  { key: 'clone', label: '参考音色（可克隆）' },
  { key: 'local', label: '模型固定音色（Kokoro 82M）' },
  { key: 'cloud', label: '云端' },
];

export function VoiceLibrarySection({
  library,
  engine,
}: {
  library: VoiceLibrary;
  engine: string;
}): ReactElement {
  const projectId = useUiStore((state) => state.currentProjectId);
  const setProjectId = useUiStore((state) => state.setCurrentProjectId);
  const { projects, boundProfileId, reloadBound } = useProjectContext(projectId);
  const [pickerProfile, setPickerProfile] = useState<string | null>(null);
  const [pickerOpen, setPickerOpen] = useState(false);

  const extracting = library.busy === 'extract';
  const extract = (): void => {
    if (projectId === null) return;
    void library.extract(projectId).then(() => {
      void reloadBound(projectId);
    });
  };

  const confirmProject = async (pid: string): Promise<void> => {
    const profileId = pickerProfile;
    setProjectId(pid);
    setPickerOpen(false);
    setPickerProfile(null);
    if (profileId !== null) await library.bind(pid, profileId);
    await reloadBound(pid);
  };

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceMd }}>
      <ContextBar
        projects={projects}
        projectId={projectId}
        extracting={extracting}
        busy={library.busy !== ''}
        importBusy={library.busy === 'import'}
        onSelectProject={setProjectId}
        onExtract={extract}
        onImport={() => {
          void library.importReference(engine);
        }}
      />

      {library.failed !== '' && (
        <Alert key={library.failed} type="error" showIcon closable title={library.failed} />
      )}

      <Body
        library={library}
        engine={engine}
        projectId={projectId}
        boundProfileId={boundProfileId}
        onExtract={extract}
        onPickProject={(profileId) => {
          setPickerProfile(profileId);
          setPickerOpen(true);
        }}
        onBoundChanged={() => {
          void reloadBound(projectId);
        }}
      />

      <ProjectPickerModal
        open={pickerOpen}
        projects={projects}
        onCancel={() => {
          setPickerOpen(false);
          setPickerProfile(null);
        }}
        onPick={(pid) => {
          void confirmProject(pid);
        }}
      />
    </div>
  );
}

/** 剧集列表 + 当前剧的显式旁白绑定；切剧时重新读绑定。 */
function useProjectContext(projectId: string | null): {
  projects: ProjectOption[];
  boundProfileId: string | null;
  reloadBound: (pid: string | null) => Promise<void>;
} {
  const [projects, setProjects] = useState<ProjectOption[]>([]);
  const [boundProfileId, setBoundProfileId] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    projectApi
      .list()
      .then((list) => {
        if (alive) setProjects(list);
      })
      .catch(() => undefined);
    return () => {
      alive = false;
    };
  }, []);

  const reloadBound = useCallback(async (pid: string | null): Promise<void> => {
    if (pid === null) {
      setBoundProfileId(null);
      return;
    }
    try {
      const state = await voiceApi.projectState(pid);
      setBoundProfileId(state.voice_profile_id || null);
    } catch {
      setBoundProfileId(null);
    }
  }, []);

  useEffect(() => {
    void reloadBound(projectId);
  }, [projectId, reloadBound]);

  return { projects, boundProfileId, reloadBound };
}

function ContextBar({
  projects,
  projectId,
  extracting,
  busy,
  importBusy,
  onSelectProject,
  onExtract,
  onImport,
}: {
  projects: ProjectOption[];
  projectId: string | null;
  extracting: boolean;
  busy: boolean;
  importBusy: boolean;
  onSelectProject: (id: string | null) => void;
  onExtract: () => void;
  onImport: () => void;
}): ReactElement {
  return (
    <div
      style={{
        background: tokens.bgContainer,
        border: `1px solid ${tokens.border}`,
        borderRadius: tokens.radiusCard,
        padding: '12px 14px',
        display: 'flex',
        alignItems: 'center',
        gap: tokens.spaceMd,
        flexWrap: 'wrap',
      }}
    >
      <span
        style={{
          fontSize: tokens.text.meta.size,
          color: projectId === null ? tokens.colorInfo : tokens.textTertiary,
          display: 'inline-flex',
          alignItems: 'center',
          gap: 7,
        }}
      >
        {projectId === null ? <InfoCircleOutlined /> : <VideoCameraOutlined style={{ color: tokens.colorPrimary }} />}
        用于本剧
      </span>
      <Select
        size="middle"
        style={{ minWidth: 220 }}
        placeholder="未选择剧集（仅试听与整理）"
        value={projectId ?? undefined}
        allowClear
        options={projects.map((p) => ({ value: p.id, label: p.name }))}
        onChange={(value: string | undefined) => {
          onSelectProject(value ?? null);
        }}
      />
      {projectId === null ? (
        <span style={{ fontSize: tokens.text.badge.size, color: tokens.colorInfo }}>
          可自由试听与整理；选定剧集后即可把声音设为旁白
        </span>
      ) : (
        <span style={{ fontSize: tokens.text.badge.size, color: tokens.textTertiary }}>
          音色绑定到该剧，生产页可随时更换
        </span>
      )}
      <span style={{ flex: 1 }} />
      <Button size="small" icon={<ImportOutlined />} loading={importBusy} disabled={busy} onClick={onImport}>
        导入参考音
      </Button>
      <Tooltip title={projectId === null ? '先选择一部剧，才知道从哪部剧提取' : ''}>
        <Button
          size="small"
          type="primary"
          icon={<PlusOutlined />}
          loading={extracting}
          disabled={projectId === null || busy}
          onClick={onExtract}
        >
          从本剧提取
        </Button>
      </Tooltip>
    </div>
  );
}

function Toolbar({
  query,
  filter,
  onQuery,
  onFilter,
  onReload,
}: {
  query: string;
  filter: FilterKey;
  onQuery: (value: string) => void;
  onFilter: (value: FilterKey) => void;
  onReload: () => void;
}): ReactElement {
  return (
    <div
      style={{
        display: 'flex',
        alignItems: 'center',
        gap: 10,
        flexWrap: 'wrap',
        marginBottom: tokens.spaceMd,
      }}
    >
      <div style={{ display: 'flex', gap: 7, flexWrap: 'wrap' }}>
        {FILTERS.map((item) => {
          const active = filter === item.key;
          return (
            <button
              key={item.key}
              type="button"
              onClick={() => {
                onFilter(item.key);
              }}
              style={{
                height: 28,
                padding: '0 13px',
                borderRadius: tokens.radiusChip,
                border: `1px solid ${active ? 'rgba(124,156,255,.4)' : tokens.borderSecondary}`,
                background: active ? tokens.accentSoft : tokens.bgInput,
                color: active ? tokens.colorPrimary : tokens.textTertiary,
                fontSize: tokens.text.control.size,
                fontWeight: active ? 600 : 500,
                cursor: 'pointer',
              }}
            >
              {item.label}
            </button>
          );
        })}
      </div>
      <span style={{ flex: 1 }} />
      <Input
        size="small"
        allowClear
        prefix={<SearchOutlined style={{ color: tokens.textTertiary }} />}
        placeholder="搜索音色名 / 来源"
        value={query}
        onChange={(e) => {
          onQuery(e.target.value);
        }}
        style={{ width: 230 }}
      />
      <Tooltip title="刷新">
        <Button
          size="small"
          type="text"
          icon={<ReloadOutlined />}
          aria-label="刷新音色列表"
          onClick={onReload}
          style={{ color: tokens.textTertiary }}
        />
      </Tooltip>
    </div>
  );
}

function ProjectPickerModal({
  open,
  projects,
  onCancel,
  onPick,
}: {
  open: boolean;
  projects: ProjectOption[];
  onCancel: () => void;
  onPick: (id: string) => void;
}): ReactElement {
  return (
    <Modal
      open={open}
      title="选择要设置旁白的剧集"
      onCancel={onCancel}
      footer={null}
      width={440}
      destroyOnHidden
    >
      {projects.length === 0 ? (
        <div style={{ color: tokens.textSecondary, fontSize: tokens.text.meta.size, padding: `${tokens.spaceMd} 0` }}>
          剧库还没有项目：先到「剧库」新建一部剧，再回来绑定旁白。
        </div>
      ) : (
        <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceSm }}>
          {projects.map((p) => (
            <button
              key={p.id}
              type="button"
              onClick={() => {
                onPick(p.id);
              }}
              style={{
                textAlign: 'left',
                padding: '11px 12px',
                borderRadius: tokens.radiusControl,
                border: `1px solid ${tokens.borderSecondary}`,
                background: tokens.bgInput,
                color: tokens.textPrimary,
                cursor: 'pointer',
                fontSize: tokens.text.body.size,
              }}
            >
              {p.name}
            </button>
          ))}
        </div>
      )}
    </Modal>
  );
}

function Body(props: {
  library: VoiceLibrary;
  engine: string;
  projectId: string | null;
  boundProfileId: string | null;
  onExtract: () => void;
  onPickProject: (profileId: string) => void;
  onBoundChanged: () => void;
}): ReactElement {
  const {
    library,
    engine,
    projectId,
    boundProfileId,
    onExtract,
    onPickProject,
    onBoundChanged,
  } = props;
  const note = { fontSize: tokens.text.badge.size, color: tokens.textTertiary };
  const [query, setQuery] = useState('');
  const [filter, setFilter] = useState<FilterKey>('all');
  const [detailId, setDetailId] = useState<string | null>(null);

  if (library.error !== '') {
    return (
      <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceSm }}>
        <span style={{ ...note, color: tokens.colorWarning }}>音色库读不出来：{library.error}</span>
        <Button
          size="small"
          onClick={() => {
            void library.reload();
          }}
        >
          重试
        </Button>
      </div>
    );
  }
  if (library.items === null) {
    return (
      <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceSm }}>
        <SkeletonLines rows={2} />
        <span style={note}>读取中…</span>
      </div>
    );
  }
  if (library.items.length === 0) {
    return <EmptyState projectId={projectId} extracting={library.busy === 'extract'} onExtract={onExtract} />;
  }

  const keyword = query.trim().toLowerCase();
  const visible = library.items.filter((profile) => {
    if (filter !== 'all' && voiceGroup(profile) !== filter) return false;
    if (keyword === '') return true;
    return `${profile.name} ${profile.payload} ${profile.origin_note}`.toLowerCase().includes(keyword);
  });
  const detailProfile = detailId === null ? null : library.items.find((p) => p.id === detailId) ?? null;

  return (
    <>
      <Toolbar
        query={query}
        filter={filter}
        onQuery={setQuery}
        onFilter={setFilter}
        onReload={() => {
          void library.reload();
        }}
      />
      {visible.length === 0 ? (
        <div
          style={{
            padding: tokens.spaceLg,
            textAlign: 'center',
            color: tokens.textTertiary,
            fontSize: tokens.text.meta.size,
          }}
        >
          没有匹配的音色
        </div>
      ) : (
        <VoiceGroups
          items={visible}
          library={library}
          engine={engine}
          projectId={projectId}
          boundProfileId={boundProfileId}
          onPickProject={onPickProject}
          onBoundChanged={onBoundChanged}
          onDetail={setDetailId}
        />
      )}
      <VoiceDetailDrawer
        profile={detailProfile}
        projectId={projectId}
        busy={library.busy}
        bound={projectId !== null && boundProfileId === detailProfile?.id}
        onClose={() => { setDetailId(null); }}
        onPreview={(item) => {
          void library.preview(item);
        }}
        onSetVoice={(item) => {
          if (projectId === null) return;
          void library.bind(projectId, item.id).then(onBoundChanged);
        }}
        onPickProject={(item) => {
          onPickProject(item.id);
        }}
        onArchive={(id) => {
          void library.archive(id);
        }}
        onRename={(item, name) => {
          void library.rename(item.id, name);
        }}
      />
    </>
  );
}

function EmptyState({
  projectId,
  extracting,
  onExtract,
}: {
  projectId: string | null;
  extracting: boolean;
  onExtract: () => void;
}): ReactElement {
  const note = { fontSize: tokens.text.badge.size, color: tokens.textTertiary };
  return (
    <div
      style={{
        display: 'flex',
        flexDirection: 'column',
        alignItems: 'center',
        gap: tokens.spaceSm,
        padding: tokens.spaceLg,
      }}
    >
      <AudioOutlined style={{ fontSize: tokens.glyph.empty, color: tokens.textTertiary }} />
      <span style={{ fontSize: tokens.text.body.size, color: tokens.textSecondary }}>还没有音色</span>
      <span style={note}>把本剧主角的台词洗成一段干净人声，以后每集都用同一把嗓子</span>
      <Tooltip title={projectId === null ? '先在上方选择一部剧' : ''}>
        <Button type="primary" loading={extracting} disabled={projectId === null} onClick={onExtract}>
          从本剧提取一个
        </Button>
      </Tooltip>
    </div>
  );
}

function GroupHeader({
  label,
  count,
  tip,
}: {
  label: string;
  count: number;
  tip: string;
}): ReactElement {
  return (
    <div
      style={{
        display: 'flex',
        alignItems: 'baseline',
        gap: 10,
        margin: '0 2px 9px',
        flexWrap: 'wrap',
      }}
    >
      <h3 style={{ margin: 0, fontSize: tokens.text.meta.size, fontWeight: 600, color: tokens.textSecondary, letterSpacing: 0.3 }}>
        {label}
      </h3>
      <span style={{ fontSize: tokens.text.badge.size, color: tokens.textTertiary }}>{count}</span>
      <span style={{ flex: 1, height: 1, background: tokens.borderSecondary, minWidth: 80 }} />
      <span style={{ fontSize: tokens.text.badge.size, color: tokens.textTertiary }}>{tip}</span>
    </div>
  );
}

function VoiceGroups({
  items,
  library,
  engine,
  projectId,
  boundProfileId,
  onPickProject,
  onBoundChanged,
  onDetail,
}: {
  items: VoiceProfileView[];
  library: VoiceLibrary;
  engine: string;
  projectId: string | null;
  boundProfileId: string | null;
  onPickProject: (profileId: string) => void;
  onBoundChanged: () => void;
  onDetail: (profileId: string) => void;
}): ReactElement {
  const groups: { key: VoiceGroupKey; items: VoiceProfileView[] }[] = [
    { key: 'clone', items: [] },
    { key: 'local', items: [] },
    { key: 'cloud', items: [] },
  ];
  for (const profile of items) {
    groups.find((g) => g.key === voiceGroup(profile))?.items.push(profile);
  }
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 22 }}>
      {groups
        .filter((g) => g.items.length > 0)
        .map((group) => (
          <div key={group.key}>
            <GroupHeader
              label={VOICE_GROUP_LABELS[group.key]}
              count={group.items.length}
              tip={VOICE_GROUP_TIPS[group.key]}
            />
            <div
              style={{
                background: tokens.bgContainer,
                border: `1px solid ${tokens.borderSecondary}`,
                borderRadius: tokens.radiusCard,
                overflow: 'hidden',
              }}
            >
              {group.items.map((profile, index) => (
                <div
                  key={profile.id}
                  style={
                    index < group.items.length - 1
                      ? { borderBottom: `1px solid ${tokens.borderSecondary}` }
                      : undefined
                  }
                >
                  <VoiceCard
                    profile={profile}
                    engine={engine}
                    projectId={projectId}
                    busy={library.busy}
                    error={library.cardErrors[profile.id] ?? ''}
                    bound={projectId !== null && boundProfileId === profile.id}
                    onPreview={(item) => {
                      void library.preview(item);
                    }}
                    onSetVoice={(item) => {
                      if (projectId === null) return;
                      void library.bind(projectId, item.id).then(onBoundChanged);
                    }}
                    onPickProject={(item) => {
                      onPickProject(item.id);
                    }}
                    onDetail={(item) => {
                      onDetail(item.id);
                    }}
                  />
                </div>
              ))}
            </div>
          </div>
        ))}
    </div>
  );
}
