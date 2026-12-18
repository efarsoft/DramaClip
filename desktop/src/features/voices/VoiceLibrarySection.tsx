/** 资源库 · 声音库：上下文剧集条 + 分组音色网格。
 *
 *  全局页不再强绑「当前打开的剧」：没选剧时可以试听、导入、整理，点「选用到剧集」
 *  先选剧再绑定。试听错误按卡隔离（`library.cardErrors[id]`），全局动作错误在页顶。
 *  剧内生产页的旁白选择仍在 `ProjectVoiceField`，绑定走同一个 `project.set_voice`。
 */
import {
  AudioOutlined,
  ImportOutlined,
  PlusOutlined,
  ReloadOutlined,
  SearchOutlined,
} from '@ant-design/icons';
import { Alert, Button, Input, Modal, Select, Tooltip } from 'antd';
import { useCallback, useEffect, useState, type ReactElement } from 'react';
import type { VoiceProfileView } from '@dramaclip/protocol';
import { PageSection } from '../../components/layout/PageKit';
import { SkeletonLines } from '../../components/SkeletonLines';
import { projectApi, voiceApi } from '../../services/client';
import { useUiStore } from '../../stores/ui';
import { tokens } from '../../styles/theme';
import { VoiceCard } from './VoiceCard';
import type { VoiceLibrary } from './useVoiceLibrary';
import { VOICE_GROUP_LABELS, VOICE_GROUP_TIPS, voiceGroup, type VoiceGroupKey } from './voiceLibrary';

type ProjectOption = Awaited<ReturnType<typeof projectApi.list>>[number];
type FilterKey = 'all' | VoiceGroupKey;

const FILTERS: readonly { key: FilterKey; label: string }[] = [
  { key: 'all', label: '全部' },
  { key: 'local', label: VOICE_GROUP_LABELS.local },
  { key: 'clone', label: VOICE_GROUP_LABELS.clone },
  { key: 'cloud', label: VOICE_GROUP_LABELS.cloud },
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
        <Alert
          key={library.failed}
          type="error"
          showIcon
          closable
          title={library.failed}
        />
      )}

      <PageSection
        title="声音库"
        subtitle="试听、导入与整理可直接进行；绑定旁白需要先选定一部剧"
        extra={
          <Button
            size="small"
            icon={<ReloadOutlined />}
            onClick={() => {
              void library.reload();
            }}
          >
            刷新
          </Button>
        }
      >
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
      </PageSection>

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
        padding: '10px 16px',
        display: 'flex',
        alignItems: 'center',
        gap: tokens.spaceMd,
        flexWrap: 'wrap',
      }}
    >
      <span style={{ fontSize: tokens.text.meta.size, color: tokens.textTertiary }}>用于本剧</span>
      <Select
        size="small"
        style={{ minWidth: 220 }}
        placeholder="未选择剧集（仅试听与整理）"
        value={projectId ?? undefined}
        allowClear
        options={projects.map((p) => ({ value: p.id, label: p.name }))}
        onChange={(value: string | undefined) => {
          onSelectProject(value ?? null);
        }}
      />
      {projectId === null && (
        <span style={{ fontSize: tokens.text.badge.size, color: tokens.colorInfo }}>
          选定剧集后，即可把声音设为该剧旁白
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
  counts,
  onQuery,
  onFilter,
}: {
  query: string;
  filter: FilterKey;
  counts: Record<FilterKey, number>;
  onQuery: (value: string) => void;
  onFilter: (value: FilterKey) => void;
}): ReactElement {
  return (
    <div
      style={{
        display: 'flex',
        alignItems: 'center',
        gap: tokens.spaceSm,
        flexWrap: 'wrap',
        marginBottom: tokens.spaceMd,
      }}
    >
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
              border: `1px solid ${active ? tokens.colorPrimary : tokens.borderSecondary}`,
              background: active ? tokens.accentSoft : tokens.bgInput,
              color: active ? tokens.colorPrimary : tokens.textTertiary,
              fontSize: tokens.text.badge.size,
              fontWeight: active ? 600 : 400,
              cursor: 'pointer',
            }}
          >
            {item.label}（{counts[item.key]}）
          </button>
        );
      })}
      <Input
        size="small"
        allowClear
        prefix={<SearchOutlined style={{ color: tokens.textTertiary }} />}
        placeholder="搜索音色…"
        value={query}
        onChange={(e) => {
          onQuery(e.target.value);
        }}
        style={{ width: 220, marginLeft: 'auto' }}
      />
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
                padding: '10px 12px',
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
  const [renaming, setRenaming] = useState<string | null>(null);
  const [query, setQuery] = useState('');
  const [filter, setFilter] = useState<FilterKey>('all');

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
  const counts: Record<FilterKey, number> = {
    all: library.items.length,
    local: 0,
    clone: 0,
    cloud: 0,
  };
  for (const profile of library.items) counts[voiceGroup(profile)] += 1;

  return (
    <>
      <Toolbar query={query} filter={filter} counts={counts} onQuery={setQuery} onFilter={setFilter} />
      {visible.length === 0 ? (
        <div style={{ padding: tokens.spaceLg, textAlign: 'center', color: tokens.textTertiary, fontSize: tokens.text.meta.size }}>
          没有匹配的音色
        </div>
      ) : (
        <VoiceGroups
          items={visible}
          renamingId={renaming}
          onRenameOpen={setRenaming}
          library={library}
          engine={engine}
          projectId={projectId}
          boundProfileId={boundProfileId}
          onPickProject={onPickProject}
          onBoundChanged={onBoundChanged}
        />
      )}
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
        alignItems: 'center',
        gap: tokens.spaceSm,
        flexWrap: 'wrap',
        marginBottom: tokens.spaceSm,
      }}
    >
      <span style={{ fontSize: tokens.text.meta.size, fontWeight: 600, color: tokens.textSecondary }}>
        {label}
      </span>
      <span
        style={{
          minWidth: 20,
          padding: '0 7px',
          borderRadius: tokens.radiusChip,
          background: tokens.bgInput,
          color: tokens.textTertiary,
          fontSize: tokens.text.badge.size,
          lineHeight: '18px',
          textAlign: 'center',
        }}
      >
        {count}
      </span>
      <span style={{ flex: '1 1 120px', height: 1, background: tokens.borderSecondary }} />
      <span style={{ fontSize: tokens.text.badge.size, color: tokens.textTertiary }}>{tip}</span>
    </div>
  );
}

function VoiceGroups({
  items,
  renamingId,
  onRenameOpen,
  library,
  engine,
  projectId,
  boundProfileId,
  onPickProject,
  onBoundChanged,
}: {
  items: VoiceProfileView[];
  renamingId: string | null;
  onRenameOpen: (id: string | null) => void;
} & Omit<BodyProps, 'onExtract'>): ReactElement {
  const groups: { key: VoiceGroupKey; items: VoiceProfileView[] }[] = [
    { key: 'local', items: [] },
    { key: 'clone', items: [] },
    { key: 'cloud', items: [] },
  ];
  for (const profile of items) {
    groups.find((g) => g.key === voiceGroup(profile))?.items.push(profile);
  }
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceLg }}>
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
                border: `1px solid ${tokens.border}`,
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
                    renaming={renamingId === profile.id}
                    onOpenRename={onRenameOpen}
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
                    onRename={(item, name) => {
                      void library.rename(item.id, name);
                    }}
                    onArchive={(id) => {
                      void library.archive(id);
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

type BodyProps = Parameters<typeof Body>[0];
