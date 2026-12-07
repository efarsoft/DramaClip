import { describe, expect, it } from 'vitest';
import type { PlatformPack } from '@dramaclip/protocol';
import { buildPublishCopy, CHECKLIST_ITEMS } from '../publishCopy';

const PACK: PlatformPack = {
  title: '选中标题',
  caption: '钩子文案 免费看全集，点主页链接一次追完',
  tags: ['爽剧', '好剧推荐'],
  cta_id: 'iaa_free',
  cta_line: '免费看全集，点主页链接一次追完',
  cta_options: [{ id: 'iaa_free', label: '免费看全集（红果/免费剧）' }],
  platforms: {},
  checklist: [],
};

describe('buildPublishCopy（单参 pack：两个复制面同一份服务端快照）', () => {
  it('标题/文案/话题取服务端发布包（含话题注入与话术）', () => {
    const text = buildPublishCopy(PACK);
    expect(text).toContain('【标题】选中标题');
    expect(text).toContain('【文案】钩子文案 免费看全集');
    expect(text).toContain('#好剧推荐');
    expect(text).toContain('【发布前自查】');
    for (const item of CHECKLIST_ITEMS) expect(text).toContain(`□ ${item}`);
  });

  it('空字段不演成空段', () => {
    const text = buildPublishCopy({ ...PACK, title: '', caption: null, tags: [] });
    expect(text).not.toContain('【标题】');
    expect(text).not.toContain('【文案】');
    expect(text).not.toContain('【话题】');
    expect(text).toContain('【发布前自查】');
  });
});
