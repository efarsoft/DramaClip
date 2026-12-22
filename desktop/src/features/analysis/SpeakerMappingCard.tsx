/** 人物（v0.2.8 2.2）：声纹自动识别 → 自动起名 → 直接生效，不让人确认。
 *
 * 存储按「集号|角色标签」：同一个「角色A」在第 1 集和第 9 集是两个不同的人，
 * 所以本集这一行只改本集的键；人工建的裸标签键是跨集覆盖，仍保留在下面单独一行。
 */
import { App as AntdApp, Button, Card, Input } from 'antd';
import { useCallback, useEffect, useMemo, useState } from 'react';
import type { ReactElement } from 'react';
import { analysisApi } from '../../services/client';
import { emitSpeakerMappingChanged } from '../../services/speakerMappingEvents';
import { tokens } from '../../styles/theme';
import { CharacterSuggestionsBlock } from './CharacterSuggestionsBlock';
import { SpeakerRenameModal } from './SpeakerRenameModal';
import { parseSpeakerKey, speakerKeyOf, speakerNameOf } from './speakerKeys';
import { StoryBibleBlock } from './StoryBibleBlock';
import { useRebuildSpeakers } from './useRebuildSpeakers';

/** 行样式（与热词条同款 meta 字号）。 */
const META = {
  fontSize: tokens.text.meta.size,
  lineHeight: tokens.text.meta.leading,
} as const;

/** 自动键：`集号|角色标签`（唯一定义点在 ./speakerKeys）。 */

/** 人物表：按名字归并带集号的键 → [{name, episodes}]，集多的在前。 */
export function personsOf(mapping: Record<string, string>): { name: string; episodes: number[] }[] {
  const byName = new Map<string, Set<number>>();
  for (const [key, name] of Object.entries(mapping)) {
    const parsed = parseSpeakerKey(key);
    if (parsed === null) continue;
    const set = byName.get(name) ?? new Set<number>();
    set.add(parsed.episode);
    byName.set(name, set);
  }
  return [...byName.entries()]
    .map(([name, episodes]) => ({ name, episodes: [...episodes].sort((a, b) => a - b) }))
    .sort(
      (a, b) =>
        b.episodes.length - a.episodes.length || (a.episodes[0] ?? 0) - (b.episodes[0] ?? 0),
    );
}

function SpeakerLabelRow({
  label,
  name,
  auto,
  episodeNumber,
  value,
  onChange,
  onSave,
}: {
  label: string;
  name: string;
  auto: boolean;
  episodeNumber: number;
  value: string;
  onChange: (value: string) => void;
  onSave: () => void;
}): ReactElement {
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceSm }}>
      <span
        style={{
          ...META,
          color: tokens.textSecondary,
          fontFamily: tokens.fontFamilyMono,
          width: 72,
          flexShrink: 0,
        }}
      >
        {label}
      </span>
      <Input
        size="small"
        style={{ width: 200 }}
        placeholder="没认出来（保持角色编号，可手改）"
        value={value}
        onChange={(event) => {
          onChange(event.target.value);
        }}
        onBlur={onSave}
        onPressEnter={(event) => {
          onSave();
          event.currentTarget.blur();
        }}
      />
      <span style={{ ...META, color: tokens.textTertiary }}>
        {auto ? `第${String(episodeNumber)}集自动识别` : name ? '人工指定（全剧）' : '未识别'}
      </span>
    </div>
  );
}

/** 卡片底部的三行说明：跨集人工键、全剧人物、重建人物结果。 */
function MappingFootnotes({
  persons,
  manualKeys,
  mapping,
  rebuildMessage,
}: {
  persons: readonly { name: string; episodes: number[] }[];
  manualKeys: readonly string[];
  mapping: Record<string, string>;
  rebuildMessage: string;
}): ReactElement {
  return (
    <>
      {manualKeys.length > 0 && (
        <span style={{ ...META, color: tokens.textTertiary }}>
          跨集人工指定：{manualKeys.map((key) => `${key}→${mapping[key] ?? ''}`).join('，')}
        </span>
      )}
      {persons.length > 0 && (
        <span style={{ ...META, color: tokens.textTertiary }}>
          全剧人物：
          {persons
            .map((person) => `${person.name}（${String(person.episodes.length)} 集）`)
            .join('｜')}
          ——名字填错直接在这行改，只影响本集
        </span>
      )}
      {rebuildMessage && (
        <span style={{ ...META, color: tokens.textSecondary }}>{rebuildMessage}</span>
      )}
    </>
  );
}

/** 本集逐角色一行（标签、输入框、来源说明）。 */
function LabelList({
  labels,
  episodeNumber,
  drafts,
  mapping,
  effectiveOf,
  onDraft,
  onSave,
}: {
  labels: readonly string[];
  episodeNumber: number;
  drafts: Record<string, string>;
  mapping: Record<string, string>;
  effectiveOf: (label: string) => string;
  onDraft: (label: string, value: string) => void;
  onSave: (label: string, raw: string) => void;
}): ReactElement {
  return (
    <>
      {labels.map((label) => {
        const name = effectiveOf(label);
        const auto = mapping[speakerKeyOf(episodeNumber, label)] !== undefined;
        return (
          <SpeakerLabelRow
            key={label}
            label={label}
            name={name}
            auto={auto}
            episodeNumber={episodeNumber}
            value={drafts[label] ?? name}
            onChange={(value) => {
              onDraft(label, value);
            }}
            onSave={() => {
              onSave(label, drafts[label] ?? name);
            }}
          />
        );
      })}
    </>
  );
}

function SpeakerCardActions({
  rebuilding,
  onRename,
  onRebuild,
}: {
  rebuilding: boolean;
  onRename: () => void;
  onRebuild: () => void;
}): ReactElement {
  return (
    <div style={{ display: 'flex', gap: tokens.spaceSm }}>
      <Button size="small" onClick={onRename}>
        批量改名
      </Button>
      <Button size="small" loading={rebuilding} onClick={onRebuild}>
        重新识别人物
      </Button>
    </div>
  );
}

export function SpeakerMappingCard({  projectId,
  episodeNumber,
  labels,
  mapping,
  onMapping,
  onSaved,
}: {
  projectId: string;
  /** 当前集号：自动键按集写，显示也按集取。 */
  episodeNumber: number;
  /** 当前集出现过的角色标签（首现顺序）；无分离数据的集整卡不渲染。 */
  labels: readonly string[];
  /** 当前映射（project.settings 读出，由父层持有——转写卡 Chip 同源显示）。 */
  mapping: Record<string, string>;
  onMapping: (next: Record<string, string>) => void;
  /** 任一映射保存成功 / 人物重建完成后刷新。 */
  onSaved: () => void;
}): ReactElement {
  const { message } = AntdApp.useApp();
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [renameOpen, setRenameOpen] = useState(false);
  const rebuild = useRebuildSpeakers(projectId, onSaved);

  /** 读一次映射（挂载时 + 批量改名应用后 + 重建人物后，映射都可能变）。 */
  const refreshMapping = useCallback(async (): Promise<void> => {
    try {
      const res = await analysisApi.speakerMapping(projectId);
      onMapping(res.mapping);
    } catch {
      /* 读不到=无映射可编辑，静默（增强项不挡分析页） */
    }
  }, [projectId, onMapping]);

  useEffect(() => {
    void refreshMapping();
  }, [refreshMapping]);

  // 映射落库：通知父层，并让被 hidden 保活的概览等面板按事件主动重载。
  const handleMappingSaved = useCallback(() => { onSaved(); emitSpeakerMappingChanged(projectId); }, [onSaved, projectId]);
  const handleExternalMappingApplied = useCallback(() => { void refreshMapping(); handleMappingSaved(); }, [refreshMapping, handleMappingSaved]);

  const persons = useMemo(() => personsOf(mapping), [mapping]);
  const manualKeys = useMemo(
    () => Object.keys(mapping).filter((key) => !key.includes('|')),
    [mapping],
  );
  /** 本集这一行显示什么：带集号的键优先，其次人工裸键（与文案链查表顺序一致）。 */
  const effectiveOf = (label: string): string =>
    speakerNameOf(mapping, episodeNumber, label) ?? '';

  const commit = async (next: Record<string, string>): Promise<void> => {
    try {
      const res = await analysisApi.speakerMapping(projectId, next);
      onMapping(res.mapping);
      setDrafts({});
      message.success('已保存——转写与文案按这个名字称呼');
      handleMappingSaved();
    } catch (error) {
      message.error(`名字没存上：${String(error)}`);
    }
  };

  const save = async (label: string, raw: string): Promise<void> => {
    const name = raw.trim();
    const key = speakerKeyOf(episodeNumber, label);
    if (name === effectiveOf(label)) return;
    const next: Record<string, string> = {};
    for (const [entry, value] of Object.entries(mapping)) {
      // 改名覆盖本集自动键；清空=去掉本集这个键（no-dynamic-delete：逐键拷贝跳过）
      if (entry === key) continue;
      next[entry] = value;
    }
    if (name !== '') next[key] = name;
    await commit(next);
  };

  // 列表截断用「等」，不借「…」——那个符号在本产品里专指「还在测」，终局状态不得占用。
  const title = persons.length
    ? `人物（自动识别 ${String(persons.length)} 人：${persons
        .slice(0, 3)
        .map((person) => `${person.name}·${String(person.episodes.length)}集`)
        .join('，')}${persons.length > 3 ? ' 等' : ''}）`
    : '人物（声纹自动识别；还没识别过就跑一次）';

  return (
    <Card
      size="small"
      title={title}
      extra={
        <SpeakerCardActions
          rebuilding={rebuild.running}
          onRename={() => {
            setRenameOpen(true);
          }}
          onRebuild={() => void rebuild.run()}
        />
      }
    >
      <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceSm }}>
        <LabelList
          labels={labels}
          episodeNumber={episodeNumber}
          drafts={drafts}
          mapping={mapping}
          effectiveOf={effectiveOf}
          onDraft={(label, value) => {
            setDrafts((prev) => ({ ...prev, [label]: value }));
          }}
          onSave={(label, raw) => {
            void save(label, raw);
          }}
        />
        <MappingFootnotes
          persons={persons}
          manualKeys={manualKeys}
          mapping={mapping}
          rebuildMessage={rebuild.message}
        />
        <CharacterSuggestionsBlock
          projectId={projectId}
          onApplied={handleExternalMappingApplied}
        />
        <StoryBibleBlock projectId={projectId} />
      </div>
      <SpeakerRenameModal
        open={renameOpen}
        projectId={projectId}
        onClose={() => {
          setRenameOpen(false);
        }}
        onApplied={handleExternalMappingApplied}
      />
    </Card>
  );
}

