/** 左栏·剧集素材列表：封面+文件名+状态，支持拖拽手动排序与多选批量；缺音轨告警行常驻（09-10 §2.3①）。 */
import { memo, type RefObject } from 'react';
import { useState } from 'react';
import { Button, Card, Checkbox } from 'antd';
import type { Episode } from '@dramaclip/protocol';
import { tokens } from '../../styles/theme';
import { missingAudioEpisodes } from './analysisView';
import { EpisodeListRow } from './EpisodeListRow';

interface ListProps {
  orderedIds: string[];
  byId: Map<string, Episode>;
  /** 集 id → 高光条数（摘要计数：每集都有，与「点没点开过」无关）。 */
  highlightCounts: Readonly<Record<string, number>>;
  /** 集 id → 失败原因原文（H3 §3.1.1）；没有原因的集缺席，行内如实说「未入库」。 */
  errors: Record<string, string>;
  activeEpisodeId: string | null;
  selectedIds: readonly string[];
  running: boolean;
  /** 在跑作业类型：预筛与精转的耗时差一个数量级，角标不许都写「分析中」。 */
  jobType: string | undefined;
  /** 首进默认勾选集数（读 `analysis.full_threshold`）：写在表头，勾选范围有出处。 */
  defaultLimit: number;
  /** 集 id → 预筛分（摘要里 `prescreen_score`）；没预筛过的集缺席。 */
  prescreenScores: Readonly<Record<string, number>>;
  /** 预筛高分线：分数 ≥ 它的集在行内标「高分」，只是标注，不决定放行。 */
  prescreenHighline: number;
  onActivate: (id: string) => void;
  onToggle: (id: string, checked: boolean) => void;
  dragIndex: RefObject<number | null>;
  overIndex: number | null;
  setOverIndex: (index: number | null) => void;
  onDragStart: (index: number) => void;
  onDrop: (index: number) => void;
  onMove: (index: number, direction: -1 | 1) => void;
}

/** 剧集素材列表（按手动/智能顺序渲染）。memo 化：分栏拖拽的 mousemove 重渲染
 * 宿主时 props 引用全稳定（见 WorkbenchPage 派生值挂 memo），本面板整段跳过——
 * 宽度动画只该动 wrapper，不该让几十个集行连坐。 */
export const EpisodeListPanel = memo(function EpisodeListPanel(props: ListProps): React.ReactElement {
  const highlightCount = (id: string): number => props.highlightCounts[id] ?? 0;
  const prescreenScore = (id: string): number | null => props.prescreenScores[id] ?? null;
  const missing = missingAudioEpisodes(orderedEpisodes(props.orderedIds, props.byId));
  return (
    <Card
      size="small"
      title={`剧集素材（${String(props.orderedIds.length)}）`}
      styles={{ body: { padding: `${tokens.spaceXs} 0` } }}
    >
      <NoAudioAlert missing={missing} />
      <ListHeader
        allChecked={
          props.orderedIds.length > 0 && props.selectedIds.length === props.orderedIds.length
        }
        running={props.running}
        jobType={props.jobType}
        defaultLimit={props.defaultLimit}
        prescreenHighline={props.prescreenHighline}
        onToggleAll={(checked) => {
          props.orderedIds.forEach((id) => {
            props.onToggle(id, checked);
          });
        }}
      />
      {props.orderedIds.map((id, index) => {
        const episode = props.byId.get(id);
        if (episode === undefined) return null;
        return (
          <EpisodeListRow
            key={id}
            episode={episode}
            highlightCount={highlightCount(id)}
            prescreenScore={prescreenScore(id)}
            prescreenHighline={props.prescreenHighline}
            error={props.errors[id] ?? ''}
            active={props.activeEpisodeId === id}
            checked={props.selectedIds.includes(id)}
            dropTarget={props.overIndex === index && props.dragIndex.current !== null}
            onActivate={() => {
              props.onActivate(id);
            }}
            onToggle={(checked) => {
              props.onToggle(id, checked);
            }}
            onDragStart={() => {
              props.onDragStart(index);
            }}
            onDragOver={() => {
              props.setOverIndex(index);
            }}
            onDrop={() => {
              props.onDrop(index);
            }}
            onMove={(direction) => {
              props.onMove(index, direction);
            }}
          />
        );
      })}
      {props.orderedIds.length === 0 && (
        <div style={{ padding: tokens.spaceLg, fontSize: tokens.text.meta.size, lineHeight: tokens.text.meta.leading, color: tokens.textTertiary }}>暂无剧集</div>
      )}
    </Card>
  );
});

/** 按当前顺序取回集对象（缺 id 的槽位跳过——列表与数据短暂不同步时不炸）。 */
function orderedEpisodes(orderedIds: readonly string[], byId: Map<string, Episode>): Episode[] {
  return orderedIds.flatMap((id) => {
    const episode = byId.get(id);
    return episode === undefined ? [] : [episode];
  });
}

/** 缺音频轨告警行：这些集转写必失败——先说出口，不让它们在分析里静默变红。 */
function NoAudioAlert({ missing }: { missing: readonly Episode[] }): React.ReactElement | null {
  const [expanded, setExpanded] = useState(false);
  if (missing.length === 0) return null;
  return (
    <div
      style={{
        margin: `0 ${tokens.spaceMd} ${tokens.spaceSm}`,
        padding: tokens.spaceSm,
        background: tokens.warningSoft,
        borderRadius: tokens.radiusThumb,
        display: 'flex',
        flexDirection: 'column',
        gap: tokens.spaceXs,
      }}
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceSm }}>
        <span style={{ fontSize: tokens.text.meta.size, lineHeight: tokens.text.meta.leading, color: tokens.colorWarning }}>
          ⚠ {String(missing.length)} 集缺音频轨，无法转写
        </span>
        <button
          type="button"
          style={{
            marginLeft: 'auto',
            background: 'none',
            border: 'none',
            padding: 0,
            cursor: 'pointer',
            fontSize: tokens.text.meta.size,
            lineHeight: tokens.text.meta.leading,
            color: tokens.colorPrimary,
          }}
          onClick={() => {
            setExpanded((prev) => !prev);
          }}
        >
          {expanded ? '收起清单' : '查看清单'}
        </button>
      </div>
      {expanded &&
        missing.map((episode) => (
          <span
            key={episode.id}
            style={{ fontSize: tokens.text.meta.size, lineHeight: tokens.text.meta.leading, color: tokens.textSecondary }}
          >
            第{String(episode.episode_number)}集 · {episode.name === '' ? '（未命名）' : episode.name}
          </span>
        ))}
    </div>
  );
}

function ListHeader({
  allChecked,
  running,
  jobType,
  defaultLimit,
  prescreenHighline,
  onToggleAll,
}: {
  allChecked: boolean;
  running: boolean;
  jobType: string | undefined;
  defaultLimit: number;
  prescreenHighline: number;
  onToggleAll: (checked: boolean) => void;
}): React.ReactElement {
  const meta = { fontSize: tokens.text.badge.size, lineHeight: tokens.text.badge.leading, color: tokens.textTertiary };
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceSm, padding: `${tokens.spaceXs} ${tokens.spaceMd} ${tokens.spaceSm}` }}>
      <Checkbox
        checked={allChecked}
        onChange={(event) => {
          onToggleAll(event.target.checked);
        }}
      >
        <span style={meta}>全选</span>
      </Checkbox>
      <span style={meta}>拖拽行可调顺序</span>
      {/* 默认勾选有出处（`analysis.full_threshold`）：不写这句，「43 集只勾了 15 集」
          会被读成界面漏勾，写出来才是产品规则。 */}
      <span style={meta}>默认勾前 {String(defaultLimit)} 个未完成集</span>
      {/* 高分线要有人读，否则设置页那个数字就是假旋钮：这里明写它只标注。 */}
      <span style={meta}>预筛分 ≥ {String(prescreenHighline)} 标「高分」（仅标注）</span>
      {running && (
        <Button size="small" type="primary" style={{ marginLeft: 'auto' }} loading>
          {jobType === 'prescreen' ? '预筛中' : '分析中'}
        </Button>
      )}
    </div>
  );
}
