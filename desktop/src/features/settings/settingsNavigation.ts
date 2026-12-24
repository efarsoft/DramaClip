/** 设置页搜索过滤、锚点模型与滚动高亮（纯逻辑 + 一个小 hook）。 */
import { useEffect, useState } from 'react';
import type { FieldSpec, SectionSpec, SettingsMap } from './sections';

export const SETTINGS_ANCHORS: readonly { id: string; label: string }[] = [
  { id: 'sec-export', label: '出片与声音' },
  { id: 'sec-autopilot', label: '自动出片' },
  { id: 'sec-production', label: '文案与解说' },
  { id: 'sec-analysis', label: '素材分析' },
  { id: 'sec-subtitle', label: '字幕' },
  { id: 'sec-network', label: '网关与下载' },
  { id: 'sec-hardware', label: '性能与硬件' },
  { id: 'sec-storage', label: '存储与目录' },
];

/** 客户端能力卡片的搜索关键词（这些卡片不是字段 spec，单独给可检索文本）。 */
export const EXTRA_SEARCH: Readonly<Record<string, string>> = {
  storage: '存储 数据目录 剩余空间 占用 清理 缓存 迁移 磁盘 工具产物',
  exportDir: '成片 导出 输出目录 保存位置 output 自定义目录',
  paths: '常用目录 成品 数据库 模型 日志 回收站 outputs models logs trash',
  backup: '备份 导入 导出 配置 json 迁移 换机',
};

export function switchOn(value: string | undefined): boolean {
  return ['1', 'true', 'on', 'yes'].includes((value ?? '').trim().toLowerCase());
}

function fieldMatches(field: FieldSpec, q: string): boolean {
  if (q === '') return true;
  return [field.label, field.help, field.key, field.placeholder]
    .filter((text): text is string => typeof text === 'string')
    .some((text) => text.toLowerCase().includes(q));
}

export interface SectionVisibility {
  normal: FieldSpec[];
  advanced: FieldSpec[];
  anchorId: string;
}

export interface SettingsVisibility {
  sections: SectionVisibility[];
  anchorIds: Set<string>;
  extra: (key: string) => boolean;
  anyResult: boolean;
}

/** 计算当前搜索词 + 条件联动（AIGC 编码行）下每个分区可见字段。 */
export function computeVisibility(
  allSections: readonly SectionSpec[],
  draft: SettingsMap | null,
  query: string,
): SettingsVisibility {
  const q = query.trim().toLowerCase();
  const extra = (key: string): boolean =>
    q === '' || (EXTRA_SEARCH[key] ?? '').toLowerCase().includes(q);

  const sections: SectionVisibility[] = [];
  const anchorIds = new Set<string>();

  for (const section of allSections) {
    const pass = (field: FieldSpec): boolean => {
      if (!fieldMatches(field, q)) return false;
      if (field.revealIfOn !== undefined) {
        const reveal = field.revealIfOn;
        const required: readonly string[] =
          typeof reveal === 'string' ? [reveal] : reveal;
        if (!required.every((key) => switchOn(draft?.[key]))) return false;
      }
      return true;
    };
    const normal = section.fields.filter((f) => f.advanced !== true && pass(f));
    const advanced = section.fields.filter((f) => f.advanced === true && pass(f));
    const anchorId = section.id === 'production' ? 'sec-production' : `sec-${section.id}`;
    if (normal.length + advanced.length > 0) {
      sections.push({ normal, advanced, anchorId });
      anchorIds.add(anchorId);
    }
  }

  const storageVisible = ['storage', 'exportDir', 'paths', 'backup'].some((k) => extra(k));
  if (storageVisible) anchorIds.add('sec-storage');

  const anyResult = sections.length > 0 || storageVisible;

  return { sections, anchorIds, extra, anyResult };
}

/** IntersectionObserver 滚动高亮；targets 变化（搜索过滤）后重新观察。 */
export function useActiveAnchor(targetIds: readonly string[], enabled: boolean): string {
  const [active, setActive] = useState(SETTINGS_ANCHORS[0]?.id ?? 'sec-export');
  useEffect(() => {
    if (!enabled) return;
    const observer = new IntersectionObserver(
      (entries) => {
        const top = entries
          .filter((entry) => entry.isIntersecting)
          .sort((a, b) => a.boundingClientRect.top - b.boundingClientRect.top)[0];
        if (top?.target.id) setActive(top.target.id);
      },
      { rootMargin: '-20% 0px -70% 0px' },
    );
    for (const id of targetIds) {
      const el = document.getElementById(id);
      if (el) observer.observe(el);
    }
    return () => { observer.disconnect(); };
  }, [targetIds, enabled]);
  return active;
}

export function scrollToAnchor(id: string): void {
  document.getElementById(id)?.scrollIntoView({ behavior: 'smooth', block: 'start' });
}
