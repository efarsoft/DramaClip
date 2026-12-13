/** 提示词右栏：这条何时跑、改坏会怎样、这次改了什么。
 *
 * 原文默认收起（0.2.7 的折叠刀保留）：常规任务是「确认这条管什么」，不是读 prompt。
 * 已改条目多一栏行级 diff —— 默认值与现值都在回包里，比对不需要服务端。
 */
import { DownOutlined, EditOutlined, UndoOutlined, UpOutlined } from '@ant-design/icons';
import { Button } from 'antd';
import { useState, type ReactElement } from 'react';
import type { PromptInfo } from '@dramaclip/protocol';
import { StatusChip } from '../../components/StatusChip';
import { mixins } from '../../styles/mixins';
import { layout, tokens } from '../../styles/theme';
import { diffLines, diffStats, foldDiff, type DiffLine, type FoldRow } from './promptDiff';
import { stageLabel } from './promptCatalog';

/** 展开后的可读区高度：超过就在栏内滚动，不把一屏写成三屏。 */
const BODY_MAX_HEIGHT = 420;

export function PromptDetail({
  info,
  onEdit,
  onReset,
}: {
  info: PromptInfo;
  onEdit: (info: PromptInfo) => void;
  onReset: (info: PromptInfo) => void;
}): ReactElement {
  return (
    <div
      style={{
        flex: 1,
        minWidth: 0,
        display: 'flex',
        flexDirection: 'column',
        gap: tokens.spaceLg,
      }}
    >
      <Head info={info} onEdit={onEdit} onReset={onReset} />
      {info.overridden && <DiffBlock info={info} />}
      <TextBlock info={info} />
    </div>
  );
}

function Head({
  info,
  onEdit,
  onReset,
}: {
  info: PromptInfo;
  onEdit: (info: PromptInfo) => void;
  onReset: (info: PromptInfo) => void;
}): ReactElement {
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceSm }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceSm }}>
        <span
          style={{
            fontSize: tokens.text.cardTitle.size,
            lineHeight: tokens.text.cardTitle.leading,
            fontWeight: tokens.text.cardTitle.weight,
            color: tokens.textPrimary,
          }}
        >
          {info.title}
        </span>
        <span style={mixins.chip()}>{stageLabel(info.stage)}</span>
        {info.overridden && <StatusChip tone="info">已改</StatusChip>}
        <span style={{ marginLeft: 'auto', display: 'flex', gap: tokens.spaceSm }}>
          {info.overridden && (
            <Button
              size="small"
              icon={<UndoOutlined />}
              onClick={() => {
                onReset(info);
              }}
            >
              重置
            </Button>
          )}
          <Button
            size="small"
            icon={<EditOutlined />}
            onClick={() => {
              onEdit(info);
            }}
          >
            编辑
          </Button>
        </span>
      </div>
      <div
        style={{
          fontSize: tokens.text.meta.size,
          lineHeight: tokens.text.meta.leading,
          color: tokens.textSecondary,
          maxWidth: layout.readable.width,
        }}
      >
        {info.description}
      </div>
    </div>
  );
}

/** 行级 diff：只画变化块与上下各 2 行，其余折成「忽略 N 行」。 */
function DiffBlock({ info }: { info: PromptInfo }): ReactElement {
  const lines = diffLines(info.default, info.current);
  const stats = diffStats(lines);
  const rows = foldDiff(lines);
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceSm }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceSm }}>
        <span
          style={{
            fontSize: tokens.text.meta.size,
            lineHeight: tokens.text.meta.leading,
            color: tokens.textSecondary,
          }}
        >
          和默认比，改了 {String(stats.added + stats.removed)} 行
        </span>
        <span
          style={{
            fontFamily: tokens.fontFamilyMono,
            fontSize: tokens.text.badge.size,
            lineHeight: tokens.text.badge.leading,
            color: tokens.textTertiary,
          }}
        >
          +{String(stats.added)} −{String(stats.removed)}
        </span>
      </div>
      <div
        style={{
          maxHeight: BODY_MAX_HEIGHT,
          overflow: 'auto',
          padding: layout.card.padding,
          background: tokens.bgInput,
          borderRadius: tokens.radiusControl,
        }}
      >
        {rows.map((row, index) => (
          <DiffRow key={`${String(index)}-${row.kind}`} row={row} />
        ))}
      </div>
    </div>
  );
}

function DiffRow({ row }: { row: FoldRow }): ReactElement {
  if (row.kind === 'gap') {
    return (
      <div
        style={{
          paddingInline: tokens.spaceSm,
          fontSize: tokens.text.badge.size,
          lineHeight: tokens.text.badge.leading,
          color: tokens.textTertiary,
          background: tokens.bgElevated,
          borderRadius: tokens.radiusControl,
        }}
      >
        ⋯ 忽略 {String(row.count)} 行 ⋯
      </div>
    );
  }
  return <Line line={row.line} />;
}

function lineTone(kind: DiffLine['kind']): { background: string; color: string } {
  if (kind === 'add') return { background: tokens.successSoft, color: tokens.colorSuccess };
  if (kind === 'del') return { background: tokens.errorSoft, color: tokens.colorError };
  return { background: 'transparent', color: tokens.textSecondary };
}

function markerOf(kind: DiffLine['kind']): string {
  if (kind === 'add') return '+';
  if (kind === 'del') return '−';
  return ' ';
}

function Line({ line }: { line: DiffLine }): ReactElement {
  const tone = lineTone(line.kind);
  return (
    <div style={{ display: 'flex', background: tone.background, borderRadius: tokens.radiusDot }}>
      <span
        style={{
          flexShrink: 0,
          width: layout.masterList.gutter,
          textAlign: 'right',
          fontFamily: tokens.fontFamilyMono,
          fontSize: tokens.text.badge.size,
          lineHeight: tokens.text.badge.leading,
          color: tokens.textTertiary,
        }}
      >
        {line.no === null ? '' : String(line.no)}
      </span>
      <span
        style={{
          flexShrink: 0,
          marginLeft: tokens.spaceSm,
          fontFamily: tokens.fontFamilyMono,
          fontSize: tokens.text.badge.size,
          lineHeight: tokens.text.badge.leading,
          color: tone.color,
        }}
      >
        {markerOf(line.kind)}
      </span>
      <span
        style={{
          minWidth: 0,
          marginLeft: tokens.spaceXs,
          fontFamily: tokens.fontFamilyMono,
          fontSize: tokens.text.badge.size,
          lineHeight: tokens.text.badge.leading,
          color: tone.color,
          whiteSpace: 'pre-wrap',
          wordBreak: 'break-word',
        }}
      >
        {line.text}
      </span>
    </div>
  );
}

/** 原文：默认收起，展开后限宽限高滚动。 */
function TextBlock({ info }: { info: PromptInfo }): ReactElement {
  const [expanded, setExpanded] = useState(false);
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceSm }}>
      <Button
        size="small"
        type="text"
        style={{ alignSelf: 'flex-start' }}
        icon={expanded ? <UpOutlined /> : <DownOutlined />}
        onClick={() => {
          setExpanded((value) => !value);
        }}
      >
        {expanded ? '收起全文' : '查看全文'}
      </Button>
      {expanded && (
        <div
          style={{
            padding: layout.card.padding,
            maxWidth: layout.readable.width,
            maxHeight: BODY_MAX_HEIGHT,
            overflow: 'auto',
            background: tokens.bgInput,
            borderRadius: tokens.radiusControl,
          }}
        >
          <span
            style={{
              fontFamily: tokens.fontFamilyMono,
              fontSize: tokens.text.badge.size,
              lineHeight: tokens.text.badge.leading,
              color: tokens.textSecondary,
              whiteSpace: 'pre-wrap',
            }}
          >
            {info.current}
          </span>
        </div>
      )}
    </div>
  );
}
