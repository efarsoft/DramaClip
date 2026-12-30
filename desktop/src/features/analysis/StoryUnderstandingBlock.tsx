/** 故事理解与反推块（只读 MVP）：一行状态 + 生成/重算 + 导出，自己负责读、算、提示。
 *
 * 挂在「全剧命名与故事档案」抽屉里故事档案下方：只读展示已有分析产出的
 * 题材/母题候选、人物功能位、每集节拍与尾钩、规律与盲区；
 * 不覆盖故事档案与人物映射，不提供改写或新剧生成入口。
 */
import { App as AntdApp, Button } from 'antd';
import type { ReactElement } from 'react';
import type {
  StoryEvidence,
  StoryEvidenceFrameOnly,
  StoryUnderstanding,
} from '@dramaclip/protocol';
import { revealInFolder } from '../../services/client';
import { tokens } from '../../styles/theme';
import { storyUnderstandingNote, useStoryUnderstanding } from './storyUnderstanding';

const META = {
  fontSize: tokens.text.meta.size,
  lineHeight: tokens.text.meta.leading,
} as const;

const LABEL = {
  ...META,
  color: tokens.textTertiary,
  marginBottom: tokens.spaceXs,
} as const;

const CHIP = {
  maxWidth: '100%',
  padding: `${tokens.spaceXs} ${tokens.spaceSm}`,
  borderRadius: tokens.radiusChip,
  border: `1px solid ${tokens.borderSecondary}`,
  color: tokens.textSecondary,
  background: tokens.bgInput,
  fontSize: tokens.text.badge.size,
  lineHeight: tokens.text.badge.leading,
  cursor: 'help',
} as const;

type AnyEvidence = StoryEvidence | StoryEvidenceFrameOnly;

function evidenceLine(item: AnyEvidence): string {
  const text = item.text || '（无文本）';
  return `第${String(item.episode)}集 ${item.t.toFixed(1)}s：${text}（${item.source}）`;
}

function evidenceTitle(evidence: readonly AnyEvidence[], fallback: string): string {
  if (evidence.length === 0) return fallback;
  return [fallback, ...evidence.map(evidenceLine)].join('\n');
}

function Section({ title, children }: { title: string; children: ReactElement | null }): ReactElement | null {
  if (children === null) return null;
  return (
    <div style={{ marginTop: tokens.spaceSm }}>
      <div style={LABEL}>{title}</div>
      {children}
    </div>
  );
}

function MotifChips({ payload }: { payload: StoryUnderstanding }): ReactElement | null {
  if (payload.motifs.length === 0) return null;
  return (
    <Section title="母题候选（词表命中，仅作候选）">
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: tokens.spaceXs }}>
        {payload.motifs.map((motif) => (
          <span
            key={motif.id}
            style={CHIP}
            title={evidenceTitle(motif.evidence, `${motif.label}：命中关键词的台词证据`)}
          >
            {motif.label} · {motif.episodes.slice(0, 4).join('/')}
            {motif.episodes.length > 4 ? '+' : ''}集 · {Math.round(motif.confidence * 100)}%
          </span>
        ))}
      </div>
    </Section>
  );
}

function CharacterLines({ payload }: { payload: StoryUnderstanding }): ReactElement | null {
  if (payload.characters.length === 0) return null;
  return (
    <Section title={`人物功能位（按开口时长排序，候选；共 ${String(payload.characters_total)} 位）`}>
      <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceXs }}>
        {payload.characters.slice(0, 6).map((person) => (
          <span
            key={person.canonical}
            style={{ ...META, color: tokens.textSecondary, cursor: 'help' }}
            title={evidenceTitle(person.evidence, `${person.role_note}；${person.role} 为按开口时长推断的功能位`)}
          >
            {person.canonical} · {person.role} · {person.episodes.length}集 ·{' '}
            {person.seconds.toFixed(1)}s
          </span>
        ))}
      </div>
    </Section>
  );
}

function beatBrief(label: string, beat: AnyEvidence | null): string {
  if (beat === null) return `${label} 未测`;
  return `${label} ${beat.t.toFixed(1)}s`;
}

const BEAT_LABELS = ['开场', '冲突', '高潮', '收尾'] as const;

function EpisodeLines({ payload }: { payload: StoryUnderstanding }): ReactElement | null {
  if (payload.episodes.length === 0) return null;
  const shown = payload.episodes.slice(0, 12);
  const rest = payload.episodes.length - shown.length;
  return (
    <Section title="每集节拍与尾钩候选">
      <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceXs }}>
        {shown.map((ep) => {
          const beats = [ep.beats.opening, ep.beats.conflict, ep.beats.climax, ep.beats.ending];
          const title = beats
            .map((beat, index) => {
              const label = BEAT_LABELS[index] ?? '节拍';
              if (beat === null) return `${label}：未测`;
              return `${label}：${evidenceLine(beat)}`;
            })
            .concat(
              ep.ending_hook.evidence
                ? [`尾钩证据：${evidenceLine(ep.ending_hook.evidence)}；规则：${ep.ending_hook.rule}`]
                : [],
            )
            .join('\n');
          const gap =
            ep.ending_hook.gap_s !== null ? ` · 留白 ${ep.ending_hook.gap_s.toFixed(1)}s` : '';
          return (
            <span key={ep.no} style={{ ...META, color: tokens.textSecondary, cursor: 'help' }} title={title}>
              第{String(ep.no)}集 {beatBrief('开场', ep.beats.opening)} · {beatBrief('冲突', ep.beats.conflict)} ·{' '}
              {beatBrief('高潮', ep.beats.climax)} · 尾钩：{ep.ending_hook.label}（候选{' '}
              {Math.round(ep.ending_hook.confidence * 100)}%）{gap}
            </span>
          );
        })}
        {rest > 0 ? (
          <span style={{ ...META, color: tokens.textTertiary }}>
            其余 {String(rest)} 集见导出报告
          </span>
        ) : null}
      </div>
    </Section>
  );
}

function PatternLines({ payload }: { payload: StoryUnderstanding }): ReactElement | null {
  const patterns = payload.patterns;
  const dominant = patterns.ending_hooks.dominant;
  const parts: string[] = [];
  if (dominant) {
    parts.push(
      `最常见尾钩：${dominant.label}（${String(dominant.count)}/${String(patterns.ending_hooks.total)} 集）`,
    );
  }
  if (patterns.climax_points.count > 0) {
    parts.push(`有高潮定位 ${String(patterns.climax_points.count)} 集`);
  }
  if (patterns.closing_gaps.count > 0) {
    parts.push(`末句留白 ≥${patterns.closing_gaps.threshold_s.toFixed(1)}s 共 ${String(patterns.closing_gaps.count)} 集`);
  }
  if (parts.length === 0) return null;
  return (
    <Section title="跨集规律（候选）">
      <span style={{ ...META, color: tokens.textSecondary }}>{parts.join('；')}</span>
    </Section>
  );
}

function UnknownLines({ payload }: { payload: StoryUnderstanding }): ReactElement | null {
  if (payload.unknowns.length === 0) return null;
  return (
    <Section title="盲区与未测项">
      <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceXs }}>
        {payload.unknowns.slice(0, 6).map((item) => (
          <span key={`${item.scope}-${item.reason}`} style={{ ...META, color: tokens.textTertiary }}>
            {item.scope}：{item.reason}
          </span>
        ))}
      </div>
    </Section>
  );
}

export function StoryUnderstandingBlock({ projectId }: { projectId: string }): ReactElement {
  const { message } = AntdApp.useApp();
  const story = useStoryUnderstanding(projectId);
  const payload = story.state?.present === true ? story.state.payload ?? null : null;

  const rebuild = async (): Promise<void> => {
    try {
      await story.rebuild();
      message.success('故事理解已按当前分析重算');
    } catch (error) {
      message.error(`故事理解没生成：${String(error)}`);
    }
  };

  const exportReport = async (): Promise<void> => {
    try {
      const result = await story.exportReport();
      if (result) {
        message.success('故事理解报告已导出');
        void revealInFolder(result.dir);
      }
    } catch (error) {
      message.error(`导出失败：${String(error)}`);
    }
  };

  return (
    <div>
      <div style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceSm, flexWrap: 'wrap' }}>
        <span
          style={{
            ...META,
            color: story.state?.stale === true ? tokens.colorWarning : tokens.textSecondary,
            flex: 1,
          }}
        >
          {storyUnderstandingNote(story.state)}
        </span>
        <Button
          size="small"
          loading={story.running}
          onClick={() => {
            void rebuild();
          }}
        >
          {story.state?.present === true ? '重算理解' : '生成理解'}
        </Button>
        <Button
          size="small"
          disabled={payload === null}
          loading={story.running}
          onClick={() => {
            void exportReport();
          }}
        >
          导出报告
        </Button>
      </div>
      <div style={{ ...META, color: tokens.textTertiary, marginTop: tokens.spaceXs }}>
        只读：不覆盖故事档案与人物映射；不含改写或新剧生成。每条结论可回溯到集号、时间与原句/帧。
      </div>
      {payload !== null ? (
        <>
          <Section title="题材（取自已有单集分析）">
            <span style={{ ...META, color: tokens.textSecondary }}>
              {payload.genre.value ?? '未测'}
              {payload.genre.episodes.length > 0
                ? ` · 来源第 ${payload.genre.episodes.join('/')} 集`
                : ''}
            </span>
          </Section>
          <MotifChips payload={payload} />
          <CharacterLines payload={payload} />
          <EpisodeLines payload={payload} />
          <PatternLines payload={payload} />
          <UnknownLines payload={payload} />
        </>
      ) : null}
    </div>
  );
}
