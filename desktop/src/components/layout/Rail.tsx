/** 全局侧边导航：展开显示分组与名称，收起为图标导轨；导航真相仍来自 navItems。 */
import { MenuFoldOutlined, MenuUnfoldOutlined } from '@ant-design/icons';
import type { ReactElement, ReactNode } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import {
  NAV_GROUPS,
  NAV_ITEMS,
  NAV_SUPPORT_ITEMS,
  isNavActive,
  type NavGroup,
  type NavItem,
} from '../../app/navItems';
import logo from '../../assets/logo.png';
import { useNavBadges } from '../../stores/navBadges';
import { useNavBadgesFeed } from './navBadgesFeed';

const GROUP_LABELS: Record<NavGroup, string> = {
  loop: '创作空间',
  config: '资产与引擎',
};

export function Rail({
  collapsed,
  onToggle,
  createAction,
}: {
  collapsed: boolean;
  onToggle: () => void;
  createAction?: ReactNode;
}): ReactElement {
  // 徽标取数在服务就绪后进行（测试里 serviceState 恒为启动中 → 不发请求）。
  useNavBadgesFeed();
  const badges = useNavBadges();
  const badgeOf = (item: NavItem): { count: number; warn: boolean } | null => {
    if (item.path === '/dramas' && badges.dramas !== null && badges.dramas > 0) {
      return { count: badges.dramas, warn: false };
    }
    if (item.path === '/works' && badges.works !== null && badges.works > 0) {
      return { count: badges.works, warn: false };
    }
    if (item.path === '/engines' && badges.engineAttention !== null && badges.engineAttention > 0) {
      return { count: badges.engineAttention, warn: true };
    }
    return null;
  };
  return (
    <aside className="dc-side" aria-label="全局导航">
      <div className="dc-brand-row">
        <img src={logo} alt="DramaClip" />
        <div className="dc-brand-text">
          <div className="dc-brand-name">DramaClip</div>
          <div className="dc-brand-sub">DRAMA STUDIO</div>
        </div>
        <button
          type="button"
          className="dc-collapse-btn"
          aria-label={collapsed ? '展开侧边栏' : '收起侧边栏'}
          title={collapsed ? '展开侧边栏' : '收起侧边栏'}
          onClick={onToggle}
        >
          {collapsed ? <MenuUnfoldOutlined /> : <MenuFoldOutlined />}
        </button>
      </div>

      {createAction}

      <div className="dc-nav-scroll">
        {NAV_GROUPS.map((group) => (
          <NavGroupView key={group} group={group} collapsed={collapsed} badgeOf={badgeOf} />
        ))}
      </div>

      <nav className="dc-side-bottom" aria-label="帮助与关于">
        {NAV_SUPPORT_ITEMS.map((item) => (
          <NavButton key={item.path} item={item} collapsed={collapsed} badge={null} />
        ))}
      </nav>
    </aside>
  );
}

function NavGroupView({
  group,
  collapsed,
  badgeOf,
}: {
  group: NavGroup;
  collapsed: boolean;
  badgeOf: (item: NavItem) => { count: number; warn: boolean } | null;
}): ReactElement {
  return (
    <nav className="dc-nav-group" aria-label={GROUP_LABELS[group]}>
      {!collapsed && <div className="dc-nav-label">{GROUP_LABELS[group]}</div>}
      {NAV_ITEMS.filter((item) => item.group === group).map((item) => (
        <NavButton key={item.path} item={item} collapsed={collapsed} badge={badgeOf(item)} />
      ))}
    </nav>
  );
}

function NavButton({
  item,
  collapsed,
  badge,
}: {
  item: NavItem;
  collapsed: boolean;
  badge: { count: number; warn: boolean } | null;
}): ReactElement {
  const location = useLocation();
  const navigate = useNavigate();
  const active = isNavActive(item, location.pathname);
  const Icon = item.icon;

  return (
    <button
      type="button"
      className={`dc-nav-item${active ? ' is-active' : ''}`}
      aria-current={active ? 'page' : undefined}
      title={collapsed ? item.label : undefined}
      onClick={() => {
        void navigate(item.path);
      }}
    >
      <span className="dc-nav-icon">
        <Icon />
      </span>
      <span className="dc-nav-label-text">{item.label}</span>
      {badge !== null && (
        <span className={`dc-nav-badge${badge.warn ? ' is-warn' : ''}`}>{String(badge.count)}</span>
      )}
    </button>
  );
}
