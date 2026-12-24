import { describe, expect, it } from 'vitest';
import type { SectionSpec, SettingsMap } from '../sections';
import { computeVisibility } from '../settingsNavigation';

function keysVisible(draft: SettingsMap | null): string[] {
  const sections: SectionSpec[] = [
    {
      id: 'auto',
      title: '自动',
      fields: [
        { key: 'gate', label: '总闸', type: 'switch' },
        { key: 'sub', label: '子开关', type: 'switch' },
        {
          key: 'modes',
          label: '模式',
          type: 'modeMultiSelect',
          revealIfOn: ['gate', 'sub'],
        },
      ],
    },
  ];
  return computeVisibility(sections, draft, '')
    .sections.flatMap((section) => section.normal.map((field) => field.key ?? ''))
    .filter((key) => key !== '');
}

describe('computeVisibility 多键 revealIfOn', () => {
  it('数组条件需全部为开才显示', () => {
    expect(keysVisible({ gate: 'true', sub: 'false' })).not.toContain('modes');
    expect(keysVisible({ gate: 'false', sub: 'true' })).not.toContain('modes');
    expect(keysVisible({ gate: 'true', sub: 'true' })).toContain('modes');
  });

  it('草稿为 null 时不显示条件字段', () => {
    expect(keysVisible(null)).not.toContain('modes');
  });
});
