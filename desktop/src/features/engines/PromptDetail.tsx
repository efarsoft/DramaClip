/** 提示词右栏：先说清这条管什么，正文直接可读；改过的条目在「当前内容 / 改动对比」间切换。
 *
 * 旧版正文默认折叠，右栏只剩一句说明、大片留白；而 diff 与全文上下堆叠又要来回滚动。
 * 这里让正文成为主体并在栏内滚动，差异作为同一块区域的另一个分段，不增加纵向长度。
 * 重置会丢弃自定义，必须二次确认（保存类动作不做无确认的破坏性操作）。
 */
import { EditOutlined, UndoOutlined } from '@ant-design/icons';
import { Button, Popconfirm, Segmented } from 'antd';
import { useState, type ReactElement } from 'react';
import type { PromptInfo } from '@dramaclip/protocol';
import { StatusChip } from '../../components/StatusChip';
import { mixins } from '../../styles/mixins';
import { layout, tokens } from '../../styles/theme';
import { diffLines, diffStats, foldDiff, type DiffLine, type FoldRow } from './promptDiff';
import { stageLabel } from './promptCatalog';

/** 正文/差异区的可读高度：超过就在栏内滚动，不把一屏写成三屏。 */
const BODY_MAX_HEIGHT = 520;

type DetailTab = 'current' | 'diff';

export function PromptDetail({
  info,
  onEdit,
  onReset,
}: {
  info: PromptInfo;
  onEdit: (info: PromptInfo) => void;
  onReset: (info: PromptInfo) => void;
}): ReactElement {
  // 组件由父级按 info.key 重挂载，初始分段只需按「是否改过」决定，不必监听切换。
  const [tab, setTab] = useState<DetailTab>(info.overridden ? 'diff' : 'current');
  return (
    <div
      style={{
        flex: 1,
        minWidth: 0,
        display: 'flex',
        flexDirection: 'column',
        gap: tokens.spaceMd,
      }}
    >
      <Head info={info} onEdit={onEdit} onReset={onReset} />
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
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          gap: tokens.spaceMd,
        }}
      >
        {info.overridden ? (
          <Segmented
            size="small"
            value={tab}
            onChange={(value) => {
              setTab(value as DetailTab);
            }}
            options={[
              { label: '改动对比', value: 'diff' },
              { label: '当前内容', value: 'current' },
            ]}
          />
        ) : (
          <span
            style={{
              fontSize: tokens.text.badge.size,
              color: tokens.textTertiary,
            }}
          >
            内置默认
          </span>
        )}
        <span
          style={{
            marginLeft: 'auto',
            fontFamily: tokens.fontFamilyMono,
            fontSize: tokens.text.badge.size,
            color: tokens.textTertiary,
          }}
        >
          {String(info.current.length)} 字
        </span>
      </div>
      {info.overridden && tab === 'diff' ? (
        <DiffBlock info={info} />
      ) : (
        <TextBlock info={info} />
      )}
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
          <Popconfirm
            title="恢复为内置默认？"
            description="这条的自定义内容会被清除，并立即保存为默认值。"
            okText="确认重置"
            cancelText="取消"
            okButtonProps={{ danger: true }}
            onConfirm={() => {
              onReset(info);
            }}
          >
            <Button size="small" icon={<UndoOutlined />}>
              重置
            </Button>
          </Popconfirm>
        )}
        <Button
          size="small"
          type="primary"
          icon={<EditOutlined />}
          onClick={() => {
            onEdit(info);
          }}
        >
          编辑
        </Button>
      </span>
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

/** 当前正文：默认展开、限高滚动，等宽保留换行。 */
function TextBlock({ info }: { info: PromptInfo }): ReactElement {
  return (
    <div
      style={{
        padding: layout.card.padding,
        maxHeight: BODY_MAX_HEIGHT,
        overflow: 'auto',
        background: tokens.bgInput,
        borderRadius: tokens.radiusControl,
      }}
    >
      <span
        style={{
          fontFamily: tokens.fontFamilyMono,
          fontSize: tokens.text.meta.size,
          lineHeight: tokens.text.meta.leading,
          color: tokens.textSecondary,
          whiteSpace: 'pre-wrap',
          wordBreak: 'break-word',
        }}
      >
        {info.current}
      </span>
    </div>
  );
}
