/** 剧库工具条：聚合芯片即筛选器 + 搜剧名 + 排序 + 海报/列表密度档。
 *
 * 视觉与成片库工具条对齐（chip 计数、右侧控件组），但排序只有三个短项，
 * 继续用 Segmented；密度档带图标。密度偏好由 localStorage 记忆。
 */
import { AppstoreOutlined, BarsOutlined, SearchOutlined } from '@ant-design/icons';
import { Input, Segmented } from 'antd';
import type { ReactElement } from 'react';
import { mixins } from '../../styles/mixins';
import { tokens } from '../../styles/theme';
import { FILTERS, type MatrixFilter } from '../home/matrixRows';
import type { LibraryDensity } from '../../stores/libraryDensity';
import type { LibraryQuery, SortKey } from './libraryRows';

// Segmented 要可变数组（SegmentedOptions 不吃 readonly），这里不冻
const SORT_OPTIONS: { label: string; value: SortKey }[] = [
  { label: '最近动静', value: 'activity' },
  { label: '最近创建', value: 'created' },
  { label: '名称', value: 'name' },
];

export function LibraryToolbar({
  query,
  counts,
  density,
  onChange,
  onDensityChange,
}: {
  query: LibraryQuery;
  counts: Readonly<Record<MatrixFilter, number>>;
  density: LibraryDensity;
  onChange: (next: LibraryQuery) => void;
  onDensityChange: (next: LibraryDensity) => void;
}): ReactElement {
  return (
    <div
      style={{
        display: 'flex',
        alignItems: 'center',
        gap: tokens.spaceMd,
        flexWrap: 'wrap',
      }}
    >
      <div style={{ display: 'flex', gap: 7, flexWrap: 'wrap' }}>
        {FILTERS.map((spec) => {
          const active = query.filter === spec.key;
          const danger = active && spec.key === 'failed';
          const palette = danger
            ? { bg: tokens.errorSoft, fg: tokens.colorError, border: tokens.colorError }
            : active
              ? { bg: tokens.accentSoft, fg: tokens.colorPrimary, border: tokens.colorPrimary }
              : { bg: tokens.bgElevated, fg: tokens.textSecondary, border: 'transparent' };
          return (
            <button
              key={spec.key}
              type="button"
              aria-pressed={active}
              aria-label={`${spec.label} ${String(counts[spec.key])}`}
              onClick={() => {
                onChange({ ...query, filter: spec.key });
              }}
              style={{
                ...mixins.chip(),
                cursor: 'pointer',
                background: palette.bg,
                color: palette.fg,
                border: `1px solid ${palette.border}`,
                display: 'inline-flex',
                alignItems: 'center',
                gap: 6,
              }}
            >
              {spec.label}
              <span
                style={{
                  fontFamily: tokens.fontFamilyMono,
                  fontSize: tokens.text.badge.size,
                  opacity: active ? 0.9 : 0.7,
                }}
              >
                {counts[spec.key]}
              </span>
            </button>
          );
        })}
      </div>

      <div
        style={{
          marginLeft: 'auto',
          display: 'flex',
          alignItems: 'center',
          gap: tokens.spaceSm,
          flexWrap: 'wrap',
        }}
      >
        <Input
          placeholder="搜剧名"
          allowClear
          prefix={<SearchOutlined style={{ color: tokens.textTertiary }} />}
          value={query.search}
          onChange={(event) => {
            onChange({ ...query, search: event.target.value });
          }}
          style={{ width: 200, background: tokens.bgInput }}
        />
        <Segmented
          value={query.sort}
          options={SORT_OPTIONS}
          onChange={(value) => {
            onChange({ ...query, sort: value });
          }}
        />
        <Segmented
          value={density}
          onChange={(value) => {
            onDensityChange(value as LibraryDensity);
          }}
          options={[
            { value: 'grid', icon: <AppstoreOutlined />, label: '海报' },
            { value: 'list', icon: <BarsOutlined />, label: '列表' },
          ]}
        />
      </div>
    </div>
  );
}
