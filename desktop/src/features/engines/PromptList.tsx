/** 提示词左栏：搜索 + 全部/已改筛选 + 可折叠阶段分组，一行一条只保留挑选所需信息。
 *
 * 字数对「挑哪条」没有帮助（同阶段提示词长短差异主要来自模板本身），已移到右栏详情；
 * 列表里唯一需要强调的状态是「这条被改过」——用文字徽标而不是含义模糊的小圆点。
 */
import { DownOutlined, RightOutlined, SearchOutlined } from '@ant-design/icons';
import { Input, Segmented } from 'antd';
import { useState, type ReactElement } from 'react';
import type { PromptInfo } from '@dramaclip/protocol';
import { mixins } from '../../styles/mixins';
import { layout, tokens } from '../../styles/theme';
import { groupPrompts } from './promptCatalog';

export interface PromptListProps {
  /** 经搜索与「只看已改」过滤后、实际要渲染的列表。 */
  readonly prompts: readonly PromptInfo[];
  readonly activeKey: string | null;
  readonly query: string;
  readonly onlyChanged: boolean;
  /** 仅按搜索（未叠加已改筛选）命中的总数，给「全部」分段计数。 */
  readonly totalCount: number;
  /** 搜索命中集合中被改过的条数，给「已修改」分段计数。 */
  readonly changedCount: number;
  readonly onQuery: (text: string) => void;
  readonly onOnlyChanged: (value: boolean) => void;
  readonly onPick: (key: string) => void;
}

export function PromptList(props: PromptListProps): ReactElement {
  const groups = groupPrompts(props.prompts);
  // 折叠是纯浏览偏好：搜索或只看已改时强制展开，否则命中项可能藏在收起的组里。
  const [collapsed, setCollapsed] = useState<ReadonlySet<string>>(new Set());
  const forceExpand = props.query.trim() !== '' || props.onlyChanged;
  const toggle = (stage: string): void => {
    setCollapsed((prev) => {
      const next = new Set(prev);
      if (next.has(stage)) next.delete(stage);
      else next.add(stage);
      return next;
    });
  };
  return (
    <div
      style={{
        width: layout.masterList.width,
        flexShrink: 0,
        background: tokens.bgContainer,
        border: `1px solid ${tokens.borderSecondary}`,
        borderRadius: tokens.radiusCard,
        overflow: 'hidden',
      }}
    >
      <div
        style={{
          display: 'flex',
          flexDirection: 'column',
          gap: tokens.spaceSm,
          padding: tokens.spaceMd,
          borderBottom: `1px solid ${tokens.borderSecondary}`,
        }}
      >
        <Input
          size="small"
          allowClear
          prefix={<SearchOutlined />}
          placeholder="搜标题、说明、正文或键"
          value={props.query}
          onChange={(event) => {
            props.onQuery(event.target.value);
          }}
        />
        <Segmented
          size="small"
          block
          value={props.onlyChanged ? 'changed' : 'all'}
          onChange={(value) => {
            props.onOnlyChanged(value === 'changed');
          }}
          options={[
            { label: `全部 ${String(props.totalCount)}`, value: 'all' },
            { label: `已修改 ${String(props.changedCount)}`, value: 'changed' },
          ]}
        />
      </div>
      {groups.length === 0 ? (
        <div
          style={{
            padding: tokens.spaceMd,
            fontSize: tokens.text.meta.size,
            lineHeight: tokens.text.meta.leading,
            color: tokens.textTertiary,
          }}
        >
          没有匹配的提示词
        </div>
      ) : (
        groups.map((group) => {
          const isCollapsed = !forceExpand && collapsed.has(group.stage);
          const changedInGroup = group.items.filter((item) => item.overridden).length;
          return (
            <div key={group.stage}>
              <GroupHeader
                label={group.label}
                count={group.items.length}
                changedCount={changedInGroup}
                collapsed={isCollapsed}
                onToggle={() => {
                  toggle(group.stage);
                }}
              />
              {!isCollapsed &&
                group.items.map((info) => (
                  <PromptRow
                    key={info.key}
                    info={info}
                    active={info.key === props.activeKey}
                    onPick={props.onPick}
                  />
                ))}
            </div>
          );
        })
      )}
    </div>
  );
}

/** 组头：折叠箭头 + 中文组名 + 已改数/总数；整行是按钮，点击折叠。 */
function GroupHeader({
  label,
  count,
  changedCount,
  collapsed,
  onToggle,
}: {
  label: string;
  count: number;
  changedCount: number;
  collapsed: boolean;
  onToggle: () => void;
}): ReactElement {
  return (
    <button
      type="button"
      onClick={onToggle}
      aria-expanded={!collapsed}
      style={{
        display: 'flex',
        alignItems: 'center',
        gap: tokens.spaceXs,
        width: '100%',
        padding: `${tokens.spaceXs} ${tokens.spaceMd}`,
        background: tokens.bgLayout,
        border: 'none',
        cursor: 'pointer',
        textAlign: 'left',
        fontSize: tokens.text.badge.size,
        lineHeight: tokens.text.badge.leading,
        color: tokens.textTertiary,
      }}
    >
      {collapsed ? (
        <RightOutlined style={{ fontSize: tokens.glyph.icon }} />
      ) : (
        <DownOutlined style={{ fontSize: tokens.glyph.icon }} />
      )}
      <span>{label}</span>
      <span style={{ marginLeft: 'auto', display: 'inline-flex', gap: tokens.spaceSm }}>
        {changedCount > 0 && (
          <span style={{ color: tokens.colorWarning }}>{changedCount} 改</span>
        )}
        <span style={{ fontFamily: tokens.fontFamilyMono }}>{String(count)}</span>
      </span>
    </button>
  );
}

/** 一行：标题（省略号）+ 仅在被覆盖时出现的「已改」徽标。 */
function PromptRow({
  info,
  active,
  onPick,
}: {
  info: PromptInfo;
  active: boolean;
  onPick: (key: string) => void;
}): ReactElement {
  return (
    <div style={mixins.listRow({ active })}>
      <span
        role="button"
        tabIndex={0}
        onClick={() => {
          onPick(info.key);
        }}
        onKeyDown={(event) => {
          if (event.key === 'Enter' || event.key === ' ') onPick(info.key);
        }}
        style={{
          flex: 1,
          minWidth: 0,
          cursor: 'pointer',
          overflow: 'hidden',
          textOverflow: 'ellipsis',
          whiteSpace: 'nowrap',
          fontSize: tokens.text.body.size,
          lineHeight: tokens.text.body.leading,
          fontWeight: active ? tokens.text.body.weightActive : tokens.text.body.weight,
          color: active ? tokens.textPrimary : tokens.textSecondary,
        }}
      >
        {info.title}
      </span>
      {info.overridden && (
        <span
          style={{
            flexShrink: 0,
            padding: `0 ${tokens.spaceXs}`,
            borderRadius: tokens.radiusDot,
            background: tokens.warningSoft,
            color: tokens.colorWarning,
            fontSize: tokens.text.badge.size,
            lineHeight: tokens.text.badge.leading,
          }}
        >
          已改
        </span>
      )}
    </div>
  );
}
