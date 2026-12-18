/** 成片库剧 Tabs：只列已有成片的剧，按项目创建时间倒序（新剧在前）。
 *  剧多溢出时两侧箭头滚动，选中项自动滚入可视区；计数与异常胶囊和原型同构。 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { LeftOutlined, RightOutlined } from '@ant-design/icons';
import { tokens } from '../../styles/theme';
import type { WorkDramaTab } from './worksView';

export interface DramaTabsProps {
  tabs: readonly WorkDramaTab[];
  active: string;
  allCount: number;
  allFailed: number;
  onChange: (projectId: string) => void;
}

interface EdgeState {
  overflow: boolean;
  left: boolean;
  right: boolean;
}

export function DramaTabs({ tabs, active, allCount, allFailed, onChange }: DramaTabsProps): React.ReactElement {
  const scrollerRef = useRef<HTMLDivElement>(null);
  const [edges, setEdges] = useState<EdgeState>({ overflow: false, left: false, right: false });

  const updateEdges = useCallback(() => {
    const el = scrollerRef.current;
    if (el === null) return;
    const maxScroll = el.scrollWidth - el.clientWidth;
    setEdges({
      overflow: maxScroll > 2,
      left: el.scrollLeft > 2,
      right: el.scrollLeft < maxScroll - 2,
    });
  }, []);

  useEffect(() => {
    updateEdges();
  }, [tabs, active, updateEdges]);

  useEffect(() => {
    window.addEventListener('resize', updateEdges);
    return () => { window.removeEventListener('resize', updateEdges); };
  }, [updateEdges]);

  // 切换剧后把选中 Tab 滚进可视区（仅在它被溢出遮挡时 nearest 滚动）。
  useEffect(() => {
    const el = scrollerRef.current?.querySelector<HTMLElement>('[data-active="true"]');
    if (el !== undefined && el !== null && typeof el.scrollIntoView === 'function') {
      el.scrollIntoView({ behavior: 'smooth', inline: 'nearest', block: 'nearest' });
    }
  }, [active]);

  const scrollBy = (delta: number): void => {
    scrollerRef.current?.scrollBy({ left: delta, behavior: 'smooth' });
  };

  return (
    <div
      style={{
        display: 'flex',
        alignItems: 'stretch',
        gap: tokens.spaceSm,
        borderBottom: `1px solid ${tokens.borderSecondary}`,
        margin: `${tokens.spaceXs} 0 ${tokens.spaceMd}`,
      }}
    >
      <div
        ref={scrollerRef}
        onScroll={updateEdges}
        style={{
          flex: 1,
          minWidth: 0,
          display: 'flex',
          alignItems: 'stretch',
          gap: 2,
          overflowX: 'auto',
          scrollbarWidth: 'none',
          marginBottom: -1,
        }}
      >
        <DramaTab
          label="全部剧"
          count={allCount}
          failed={allFailed}
          active={active === 'all'}
          onClick={() => { onChange('all'); }}
        />
        {tabs.map((tab) => (
          <DramaTab
            key={tab.projectId}
            label={tab.name}
            count={tab.count}
            failed={tab.failed}
            gray={tab.failed > 0 ? 0 : tab.gray}
            active={active === tab.projectId}
            onClick={() => { onChange(tab.projectId); }}
          />
        ))}
      </div>
      {edges.overflow && (
        <div style={{ display: 'flex', alignItems: 'center', gap: 4, flex: 'none', paddingBottom: 1 }}>
          <NavArrow direction="left" disabled={!edges.left} onClick={() => { scrollBy(-260); }} />
          <NavArrow direction="right" disabled={!edges.right} onClick={() => { scrollBy(260); }} />
        </div>
      )}
    </div>
  );
}

function DramaTab({
  label,
  count,
  failed = 0,
  gray = 0,
  active,
  onClick,
}: {
  label: string;
  count: number;
  failed?: number;
  gray?: number;
  active: boolean;
  onClick: () => void;
}): React.ReactElement {
  return (
    <button
      type="button"
      data-active={active ? 'true' : 'false'}
      onClick={onClick}
      title={label}
      style={{
        appearance: 'none',
        background: 'none',
        border: 0,
        borderBottom: `2px solid ${active ? tokens.colorPrimary : 'transparent'}`,
        marginBottom: -1,
        cursor: 'pointer',
        color: active ? tokens.textPrimary : tokens.textTertiary,
        fontWeight: active ? tokens.text.body.weightActive : tokens.text.body.weight,
        fontSize: tokens.text.meta.size,
        lineHeight: tokens.text.meta.leading,
        padding: '9px 13px 11px',
        whiteSpace: 'nowrap',
        display: 'inline-flex',
        alignItems: 'center',
        gap: 7,
        maxWidth: 260,
      }}
    >
      <span style={{ overflow: 'hidden', textOverflow: 'ellipsis' }}>{label}</span>
      <span style={{ fontFamily: tokens.fontFamilyMono, fontSize: tokens.text.badge.size, color: active ? tokens.textSecondary : tokens.textTertiary }}>
        {count}
      </span>
      {failed > 0 && <CountBadge tone="error">{failed}</CountBadge>}
      {failed === 0 && gray > 0 && <CountBadge tone="warning">{gray}</CountBadge>}
    </button>
  );
}

function CountBadge({ tone, children }: { tone: 'error' | 'warning'; children: number }): React.ReactElement {
  const palette = tone === 'error'
    ? { bg: tokens.errorSoft, fg: tokens.colorError }
    : { bg: tokens.warningSoft, fg: tokens.colorWarning };
  return (
    <span
      style={{
        minWidth: 16,
        height: 16,
        padding: '0 4px',
        borderRadius: tokens.radiusChip,
        background: palette.bg,
        color: palette.fg,
        fontSize: tokens.text.badge.size,
        fontWeight: 700,
        fontFamily: tokens.fontFamilyMono,
        display: 'inline-grid',
        placeItems: 'center',
      }}
    >
      {children}
    </span>
  );
}

function NavArrow({
  direction,
  disabled,
  onClick,
}: {
  direction: 'left' | 'right';
  disabled: boolean;
  onClick: () => void;
}): React.ReactElement {
  return (
    <button
      type="button"
      aria-label={direction === 'left' ? '更早的剧' : '更新的剧'}
      disabled={disabled}
      onClick={onClick}
      style={{
        width: 26,
        height: 26,
        borderRadius: tokens.radiusControl,
        border: `1px solid ${tokens.borderSecondary}`,
        background: tokens.bgInput,
        color: tokens.textTertiary,
        display: 'grid',
        placeItems: 'center',
        cursor: disabled ? 'default' : 'pointer',
        opacity: disabled ? 0.3 : 1,
      }}
    >
      {direction === 'left'
        ? <LeftOutlined style={{ fontSize: tokens.text.control.size }} />
        : <RightOutlined style={{ fontSize: tokens.text.control.size }} />}
    </button>
  );
}
