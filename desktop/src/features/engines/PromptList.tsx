/** 提示词左栏：按链路分组，一行一条 = 标题 + 状态点 + 字数。
 *
 * 为什么不是十张卡竖排：卡面 100–140px，一屏 3 张，找一条要滚三屏，改过的还散在中间。
 * 这里只保留「挑哪条」需要的信息，正文交给右栏。
 */
import { SearchOutlined } from '@ant-design/icons';
import { Input, Switch } from 'antd';
import type { ReactElement } from 'react';
import type { PromptInfo } from '@dramaclip/protocol';
import { mixins } from '../../styles/mixins';
import { layout, tokens } from '../../styles/theme';
import { groupPrompts } from './promptCatalog';

export interface PromptListProps {
  /** 已过滤的列表（过滤在容器里做，左栏只负责画）。 */
  readonly prompts: readonly PromptInfo[];
  readonly activeKey: string | null;
  readonly query: string;
  readonly onlyChanged: boolean;
  readonly onQuery: (text: string) => void;
  readonly onOnlyChanged: (value: boolean) => void;
  readonly onPick: (key: string) => void;
}

export function PromptList(props: PromptListProps): ReactElement {
  const groups = groupPrompts(props.prompts);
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
          placeholder="搜标题、说明或键"
          value={props.query}
          onChange={(event) => {
            props.onQuery(event.target.value);
          }}
        />
        <label
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: tokens.spaceXs,
            fontSize: tokens.text.badge.size,
            lineHeight: tokens.text.badge.leading,
            color: tokens.textTertiary,
          }}
        >
          <Switch
            size="small"
            checked={props.onlyChanged}
            onChange={props.onOnlyChanged}
          />
          只看已修改
        </label>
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
        groups.map((group) => (
          <div key={group.stage}>
            <GroupHeader label={group.label} count={group.items.length} />
            {group.items.map((info) => (
              <PromptRow
                key={info.key}
                info={info}
                active={info.key === props.activeKey}
                onPick={props.onPick}
              />
            ))}
          </div>
        ))
      )}
    </div>
  );
}

/** 组头：中文组名 + 条数（条数走 mono，中文留在界面字体里）。 */
function GroupHeader({ label, count }: { label: string; count: number }): ReactElement {
  return (
    <div
      style={{
        display: 'flex',
        alignItems: 'center',
        gap: tokens.spaceSm,
        padding: `${tokens.spaceXs} ${tokens.spaceMd}`,
        background: tokens.bgLayout,
      }}
    >
      <span
        style={{
          fontSize: tokens.text.badge.size,
          lineHeight: tokens.text.badge.leading,
          color: tokens.textTertiary,
        }}
      >
        {label}
      </span>
      <span
        style={{
          fontFamily: tokens.fontFamilyMono,
          fontSize: tokens.text.badge.size,
          lineHeight: tokens.text.badge.leading,
          color: tokens.textTertiary,
          marginLeft: 'auto',
        }}
      >
        {String(count)}
      </span>
    </div>
  );
}

/** 一行：标题（省略号）+ 状态点 + 字数。 */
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
      <span
        style={mixins.statusDot(info.overridden ? tokens.colorWarning : tokens.textTertiary)}
        title={info.overridden ? '已修改' : '默认'}
      />
      <span style={{ flexShrink: 0, display: 'flex', alignItems: 'center', gap: tokens.spaceXs }}>
        <span
          style={{
            fontFamily: tokens.fontFamilyMono,
            fontSize: tokens.text.badge.size,
            lineHeight: tokens.text.badge.leading,
            color: tokens.textTertiary,
          }}
        >
          {String(info.current.length)}
        </span>
        <span
          style={{
            fontSize: tokens.text.badge.size,
            lineHeight: tokens.text.badge.leading,
            color: tokens.textTertiary,
          }}
        >
          字
        </span>
      </span>
    </div>
  );
}
