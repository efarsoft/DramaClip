/** 转写卡片：分段文本可点击定位、行内编辑（回车提交、Esc 取消、失焦提交非空修改；清空回车删段）。 */
import { Button, Card, Space } from 'antd';
import { useState } from 'react';
import type { AsrSegment } from '@dramaclip/protocol';
import { StatusChip } from '../../components/StatusChip';
import { layout, tokens } from '../../styles/theme';
import { castTermsOf } from './castTerms';
import { speakerNameOf } from './speakerKeys';

export function TranscriptCard({
  segments,
  resyncing,
  refining,
  onSeek,
  onSaveEdit,
  onResync,
  onRefine,
  speakerMapping,
  episodeNumber,
}: {
  segments: readonly AsrSegment[];
  resyncing: boolean;
  /** 精修进行中（含首次下载模型的时长）。 */
  refining: boolean;
  onSeek: (seconds: number) => void;
  onSaveEdit: (index: number, text: string) => void;
  onResync: () => void;
  onRefine: () => void;
  /** 真名映射（2.2）：Chip 显示真名，颜色仍按原标签稳定散列。 */
  speakerMapping?: Record<string, string>;
  /** 当前集号：映射键按「集|标签」查（角色号是集内编号，跨集不可比）。 */
  episodeNumber?: number;
}): React.ReactElement {
  // 本集叫法（只给词、不给归属）：用户判断「这人到底是谁」的入口，比逐行找名字快。
  const cast = castTermsOf(segments.map((segment) => segment.text));
  return (
    <Card
      size="small"
      title="ASR 转写（点击文本修正：回车提交、Esc 取消、失焦提交改动；清空回车删除该段）"
      extra={
        <Space size={8}>
          <Button size="small" loading={refining} disabled={segments.length === 0} onClick={onRefine}>
            精修本集
          </Button>
          <Button size="small" loading={resyncing} onClick={onResync}>
            重跑语义
          </Button>
        </Space>
      }
    >
      {cast.length > 0 && (
        <div style={{ fontSize: tokens.text.meta.size, lineHeight: tokens.text.meta.leading, color: tokens.textSecondary, marginBottom: tokens.spaceSm }}>
          这集怎么喊人：{cast.join('、')}
          <span style={{ color: tokens.textTertiary }}>（台词里的叫法，谁是谁要看台词判断）</span>
        </div>
      )}
      {segments.length === 0 ? (
        <span style={{ fontSize: tokens.text.meta.size, lineHeight: tokens.text.meta.leading, color: tokens.textTertiary }}>尚未转写</span>
      ) : (
        <div
          style={{
            maxHeight: 260,
            overflowY: 'auto',
            display: 'flex',
            flexDirection: 'column',
            gap: tokens.spaceSm,
          }}
        >
          {segments.map((segment, index) => (
            <SegmentRow
              key={`${String(segment.start)}-${String(index)}`}
              segment={segment}
              index={index}
              onSeek={onSeek}
              onSaveEdit={onSaveEdit}
              speakerMapping={speakerMapping}
              episodeNumber={episodeNumber}
            />
          ))}
        </div>
      )}
    </Card>
  );
}

const INPUT_STYLE = {
  flex: 1,
  borderRadius: tokens.radiusThumb,
  border: `1px solid ${tokens.colorPrimary}`,
  background: tokens.bgInput,
  color: tokens.textPrimary,
  fontSize: tokens.text.body.size,
  lineHeight: tokens.text.body.leading,
  padding: `${String(layout.inlineInput.paddingBlock)}px ${layout.inlineInput.paddingInline}`,
  // outline 不抹：全局 :focus-visible 焦点环是键盘可达性的唯一真相（§2.4）
} as const;

function SegmentRow({
  segment,
  index,
  onSeek,
  onSaveEdit,
  speakerMapping,
  episodeNumber,
}: {
  segment: AsrSegment;
  index: number;
  onSeek: (seconds: number) => void;
  onSaveEdit: (index: number, text: string) => void;
  speakerMapping: Record<string, string> | undefined;
  episodeNumber: number | undefined;
}): React.ReactElement {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState('');

  if (!editing) {
    return (
      <div style={{ display: 'flex', gap: tokens.spaceSm, fontSize: tokens.text.body.size, lineHeight: tokens.text.body.leading, alignItems: 'baseline' }}>
        <SeekButton seconds={segment.start} onSeek={onSeek} />
        <span style={{ fontFamily: tokens.fontFamilyMono, fontSize: tokens.text.badge.size, lineHeight: tokens.text.badge.leading, color: tokens.textTertiary, flexShrink: 0 }}>
          -{formatClock(segment.end)}
        </span>
        <SourceBadge source={segment.source} />
        <SpeakerChip
          speaker={segment.speaker}
          mapping={speakerMapping}
          episodeNumber={episodeNumber}
        />
        <span
          style={{ color: tokens.textPrimary, cursor: 'text' }}
          onClick={() => {
            setDraft(segment.text);
            setEditing(true);
          }}
        >
          {segment.text}
        </span>
      </div>
    );
  }
  return (
    <div style={{ display: 'flex', gap: tokens.spaceSm }}>
      <input
        value={draft}
        autoFocus
        style={INPUT_STYLE}
        onChange={(event) => {
          setDraft(event.target.value);
        }}
        onKeyDown={(event) => {
          if (event.key === 'Escape') {
            // 显式取消：明确表达「不要这次修改」，与失焦的「顺手提交」是两回事
            setEditing(false);
            return;
          }
          if (event.key !== 'Enter') return;
          onSaveEdit(index, draft.trim());
          setEditing(false);
        }}
        onBlur={() => {
          // 失焦提交非空改动（修「失焦静默丢弃」，09-10 §4.3②）；
          // 删段是显式动作（清空回车），失焦不误删——清空后失焦视为放弃这次编辑。
          const next = draft.trim();
          setEditing(false);
          if (next !== '' && next !== segment.text) onSaveEdit(index, next);
        }}
      />
    </div>
  );
}

function formatClock(seconds: number): string {
  // 负值钳 0：funasr 的 VAD 边界偶发 -0.09s 级微负，格式化成 "-1:-1" 纯属吓人
  const clamped = Math.max(0, seconds);
  return `${String(Math.floor(clamped / 60)).padStart(2, '0')}:${String(
    Math.floor(clamped % 60),
  ).padStart(2, '0')}`;
}

function SeekButton({
  seconds,
  onSeek,
}: {
  seconds: number;
  onSeek: (seconds: number) => void;
}): React.ReactElement {
  const text = formatClock(seconds);
  return (
    <button
      type="button"
      onClick={() => {
        onSeek(seconds);
      }}
      style={{
        background: 'none',
        border: 'none',
        color: tokens.textTertiary,
        fontFamily: tokens.fontFamilyMono,
        fontSize: tokens.text.badge.size,
        lineHeight: tokens.text.badge.leading,
        cursor: 'pointer',
        padding: 0,
        flexShrink: 0,
      }}
    >
      {text}
    </button>
  );
}

/** 字幕来源三档走状态芯片的空心态：它们说明「这句字幕是怎么来的」，不是强调，
 *  所以只用描边不用底色（有底色会跟说话人标签抢眼）。说话人标签仍是散列色，
 *  那是身份不是状态，继续用本地 Chip。 */
function SourceBadge({ source }: { source: string | undefined }): React.ReactElement | null {
  if (source === 'ocr_fixed') {
    return (
      <StatusChip tone="success" variant="outline">
        字幕补字
      </StatusChip>
    );
  }
  if (source === 'llm_refined') {
    return (
      <StatusChip tone="info" variant="outline">
        AI 校对
      </StatusChip>
    );
  }
  if (source === 'review') {
    return (
      <StatusChip tone="warning" variant="outline">
        待复核
      </StatusChip>
    );
  }
  return null;
}

/** 说话人标签行前缀（云端 diarization / 本地聚类都是「角色X」形态）：显示真名映射
 * （2.2），颜色仍按原标签稳定散列——映射前后同一角色不变色。
 *
 * 查表先查「集号|标签」（自动识别人物写的就是这一种键），再回落到裸标签（老的人工
 * 映射）。角色号是集内编号，同一部剧第 1 集的角色A 与第 9 集的角色A 不是同一个人，
 * 只查裸标签会把名字套错到别人身上。 */
function SpeakerChip({
  speaker,
  mapping,
  episodeNumber,
}: {
  speaker: string | undefined;
  mapping: Record<string, string> | undefined;
  episodeNumber: number | undefined;
}): React.ReactElement | null {
  if (!speaker) {
    return null;
  }
  return (
    <Chip
      text={speakerNameOf(mapping, episodeNumber, speaker) ?? speaker}
      color={speakerColor(speaker)}
    />
  );
}

const SPEAKER_PALETTE = tokens.speakerPalette;

function speakerColor(label: string): string {
  let hash = 0;
  for (let i = 0; i < label.length; i += 1) {
    hash = (hash * 31 + label.charCodeAt(i)) >>> 0;
  }
  const index = hash % SPEAKER_PALETTE.length;
  return SPEAKER_PALETTE[index] ?? tokens.colorPrimary;
}

function Chip({ text, color }: { text: string; color: string }): React.ReactElement {
  return (
    <span
      style={{
        flexShrink: 0,
        fontSize: tokens.text.badge.size,
        lineHeight: tokens.text.badge.leading,
        padding: `${String(layout.badgeChip.paddingBlock)}px ${String(layout.badgeChip.paddingInline)}px`,
        borderRadius: tokens.radiusChip,
        border: `1px solid ${color}`,
        color,
      }}
    >
      {text}
    </span>
  );
}
