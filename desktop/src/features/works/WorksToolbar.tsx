/** 成片库工具栏：带计数的自检筛选 chips + 搜索 + 排序 + 列表/海报视图切换。
 *  计数来自当前剧范围（前端聚合），筛选不再请求服务端。 */
import { Input, Segmented, Select } from 'antd';
import { AppstoreOutlined, BarsOutlined, SearchOutlined } from '@ant-design/icons';
import { mixins } from '../../styles/mixins';
import { tokens } from '../../styles/theme';
import {
  WORKS_FILTERS,
  type WorkStateCounts,
  type WorksFilterKey,
  type WorksSortKey,
} from './worksView';

export type WorksViewMode = 'list' | 'grid';

export interface WorksToolbarProps {
  counts: WorkStateCounts;
  filter: WorksFilterKey;
  onFilterChange: (key: WorksFilterKey) => void;
  query: string;
  onQueryChange: (value: string) => void;
  sort: WorksSortKey;
  onSortChange: (value: WorksSortKey) => void;
  view: WorksViewMode;
  onViewChange: (value: WorksViewMode) => void;
  searchPlaceholder?: string;
}

const SORT_OPTIONS = [
  { value: 'recent', label: '最近完成' },
  { value: 'duration', label: '时长最长' },
  { value: 'size', label: '体积最大' },
];

export function WorksToolbar(props: WorksToolbarProps): React.ReactElement {
  const {
    counts, filter, onFilterChange, query, onQueryChange,
    sort, onSortChange, view, onViewChange, searchPlaceholder,
  } = props;
  return (
    <div
      style={{
        display: 'flex',
        alignItems: 'center',
        gap: tokens.spaceMd,
        flexWrap: 'wrap',
        marginBottom: tokens.spaceMd,
      }}
    >
      <div style={{ display: 'flex', gap: 7, flexWrap: 'wrap' }}>
        {WORKS_FILTERS.map((item) => {
          const active = item.key === filter;
          const danger = active && item.key === 'failed';
          const warn = active && item.key === 'partial';
          const palette = danger
            ? { bg: tokens.errorSoft, fg: tokens.colorError, border: tokens.colorError }
            : warn
              ? { bg: tokens.warningSoft, fg: tokens.colorWarning, border: tokens.colorWarning }
              : active
                ? { bg: tokens.accentSoft, fg: tokens.colorPrimary, border: tokens.colorPrimary }
                : { bg: tokens.bgElevated, fg: tokens.textSecondary, border: 'transparent' };
          return (
            <button
              key={item.key}
              type="button"
              aria-pressed={active}
              onClick={() => { onFilterChange(item.key); }}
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
              {item.label}
              <span
                style={{
                  fontFamily: tokens.fontFamilyMono,
                  fontSize: tokens.text.badge.size,
                  opacity: active ? 0.9 : 0.7,
                }}
              >
                {counts[item.key]}
              </span>
            </button>
          );
        })}
      </div>
      <div style={{ marginLeft: 'auto', display: 'flex', gap: tokens.spaceSm, alignItems: 'center' }}>
        <Input
          allowClear
          value={query}
          onChange={(event) => { onQueryChange(event.target.value); }}
          placeholder={searchPlaceholder ?? '搜索标题 / 剧 / 模式'}
          prefix={<SearchOutlined style={{ color: tokens.textTertiary }} />}
          style={{ width: 240, background: tokens.bgInput }}
        />
        <Select
          value={sort}
          onChange={(value) => { onSortChange(value); }}
          options={SORT_OPTIONS}
          variant="filled"
          style={{ width: 128 }}
        />
        <Segmented
          value={view}
          onChange={(value) => { onViewChange(value as WorksViewMode); }}
          options={[
            { value: 'list', icon: <BarsOutlined />, label: '列表' },
            { value: 'grid', icon: <AppstoreOutlined />, label: '海报' },
          ]}
        />
      </div>
    </div>
  );
}
