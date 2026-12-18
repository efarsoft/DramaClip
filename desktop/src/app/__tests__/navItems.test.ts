import { describe, expect, it } from 'vitest';
import { NAV_GROUPS, NAV_ITEMS, NAV_SUPPORT_ITEMS, isNavActive, navByGroup } from '../navItems';

describe('导轨清单', () => {
  it('分两组', () => {
    expect(NAV_GROUPS).toEqual(['loop', 'config']);
    expect(navByGroup('loop').map((item) => item.label)).toEqual(['工作台', '剧库', '成片库', '工具箱']);
    expect(navByGroup('config').map((item) => item.label)).toEqual(['资源库', '文案中心', '引擎', '设置']);
    expect(NAV_SUPPORT_ITEMS.map((item) => item.label)).toEqual(['帮助与关于']);
  });

  it('上组全部排在下组之前', () => {
    const groups = NAV_ITEMS.map((item) => item.group);
    expect(groups.lastIndexOf('loop')).toBeLessThan(groups.indexOf('config'));
  });

  it('路径唯一、标签唯一、每项都有图标', () => {
    const paths = NAV_ITEMS.map((item) => item.path);
    expect(new Set(paths).size).toBe(paths.length);
    const labels = NAV_ITEMS.map((item) => item.label);
    expect(new Set(labels).size).toBe(labels.length);
    for (const item of NAV_ITEMS) {
      expect(item.icon, `${item.label} 缺图标`).toBeDefined();
    }
  });

  it('主导航标签不超过四个字，底部支持入口允许完整名称', () => {
    for (const item of NAV_ITEMS) {
      expect(item.label).not.toMatch(/[/／·、]/);
      expect(item.label.length).toBeLessThanOrEqual(item.group === 'support' ? 5 : 4);
    }
  });
});

describe('命中判定', () => {
  const byPath = (path: string) => {
    const item = NAV_ITEMS.find((c) => c.path === path);
    if (item === undefined) throw new Error(`清单里没有 ${path}`);
    return item;
  };

  it('根路径只精确命中', () => {
    const home = byPath('/');
    expect(isNavActive(home, '/')).toBe(true);
    expect(isNavActive(home, '/works')).toBe(false);
    expect(isNavActive(home, '/settings')).toBe(false);
  });

  it('引擎深链保持高亮', () => {
    const engines = byPath('/engines');
    expect(isNavActive(engines, '/engines')).toBe(true);
    expect(isNavActive(engines, '/engines/llm')).toBe(true);
    expect(isNavActive(engines, '/engines/asr')).toBe(true);
  });

  it('进单剧详情保持「剧库」高亮', () => {
    // 详情是 /drama/:id（单数），列表项是 /dramas：段名不同源，靠 alsoActiveFor 别名才亮
    const dramas = byPath('/dramas');
    expect(isNavActive(dramas, '/dramas')).toBe(true);
    expect(isNavActive(dramas, '/drama/abc123')).toBe(true);
  });

  it('前缀按路径段边界匹配', () => {
    const works = byPath('/works');
    expect(isNavActive(works, '/works-archive')).toBe(false);
    expect(isNavActive(works, '/works/anything')).toBe(true);
  });

  it('任一时刻至多一项命中', () => {
    const paths = ['/', '/dramas', '/drama/a', '/works', '/works/e1', '/engines/llm', '/settings'];
    for (const pathname of paths) {
      const hits = NAV_ITEMS.filter((item) => isNavActive(item, pathname));
      expect(hits.length, `${pathname} 命中 ${String(hits.length)} 项`).toBe(1);
    }
  });
});
