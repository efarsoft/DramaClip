/** C2 回归：素材行必须三态可辨——失败集绝不能再渲染成「● 待分析」。 */
import { cleanup, render } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { Episode } from '@dramaclip/protocol';
import { EpisodeListRow } from './EpisodeListRow';

// vitest 未开 globals，RTL 的自动 cleanup 不会注册；查询默认打在 document.body 上必须逐条清台。
afterEach(cleanup);

function episode(status: Episode['status']): Episode {
  return {
    id: 'e1',
    episode_number: 3,
    name: 'ep03.mp4',
    source_path: 'D:/x/ep03.mp4',
    duration: 120,
    status,
  };
}

function renderRow(
  target: Episode,
  error = '',
  prescreenScore: number | null = null,
  prescreenHighline = 70,
): ReturnType<typeof render> {
  return render(
    <EpisodeListRow
      episode={target}
      highlightCount={0}
      prescreenScore={prescreenScore}
      prescreenHighline={prescreenHighline}
      active={false}
      checked={false}
      dropTarget={false}
      error={error}
      onActivate={vi.fn()}
      onToggle={vi.fn()}
      onDragStart={vi.fn()}
      onDragOver={vi.fn()}
      onDrop={vi.fn()}
      onMove={vi.fn()}
    />,
  );
}

describe('EpisodeListRow 状态可辨性', () => {
  it('failed 不得显示为「待分析」', () => {
    const { getByText, queryByText } = renderRow(episode('failed'));
    expect(getByText(/分析失败/)).toBeTruthy();
    expect(queryByText(/待分析/)).toBeNull();
  });

  it('done 显示已转写', () => {
    const { getByText } = renderRow(episode('done'));
    expect(getByText(/已转写/)).toBeTruthy();
  });

  it('pending 显示待分析', () => {
    const { getByText } = renderRow(episode('pending'));
    expect(getByText(/待分析/)).toBeTruthy();
  });

  // 业主实测立案：43 集预筛跑十几分钟，整列全是「待分析」→ 被判成「上限没生效、
  // 所有集都进了精转」。预筛过的集必须与没碰过的集分开显示。
  it('prescreened 显示已预筛，不得混进待分析', () => {
    const { getByText, queryByText } = renderRow(episode('prescreened'));
    expect(getByText(/已预筛/)).toBeTruthy();
    expect(queryByText(/待分析/)).toBeNull();
  });
});

describe('预筛分与高分标注（放行按集序，分数只做标注）', () => {
  it('预筛过的集显示预筛分（四舍五入取整）', () => {
    const { getByText } = renderRow(episode('prescreened'), '', 52.4);
    // 标签与数字分属两个文本节点（mono 字体栈没有汉字字形，只包数字），
    // 从数字往回一级就是用户看到的那一行。
    expect(getByText('52').parentElement?.textContent).toBe('预筛 52');
  });

  it('分数达到高分线：标「高分」', () => {
    const { getByText } = renderRow(episode('prescreened'), '', 88, 70);
    expect(getByText('高分')).toBeTruthy();
  });

  it('分数低于高分线：只显示分数，不标高分', () => {
    const { getByText, queryByText } = renderRow(episode('prescreened'), '', 54.2, 70);
    expect(getByText('54').parentElement?.textContent).toBe('预筛 54');
    expect(queryByText('高分')).toBeNull();
  });

  it('没预筛过的集：既无分数也不标高分', () => {
    const { queryByText } = renderRow(episode('pending'));
    expect(queryByText('预筛')).toBeNull();
    expect(queryByText('高分')).toBeNull();
  });
});

describe('缺音轨标记（取不到 ≠ 没有）', () => {
  it('探测过且没有音频轨：行内挂「无音轨」', () => {
    const { getByText } = renderRow({ ...episode('pending'), has_audio: false });
    expect(getByText('无音轨')).toBeTruthy();
  });

  it('探测过且有音轨：不挂', () => {
    const { queryByText } = renderRow({ ...episode('pending'), has_audio: true });
    expect(queryByText('无音轨')).toBeNull();
  });

  it('未重扫的旧集（null/缺省）：不挂——未知不告警', () => {
    const { queryByText } = renderRow({ ...episode('pending'), has_audio: null });
    expect(queryByText('无音轨')).toBeNull();
    const legacy = renderRow(episode('pending'));
    expect(legacy.queryByText('无音轨')).toBeNull();
  });
});

describe('失败原因常驻（H3 §3.1.1：服务端原文是账，不是悬停彩蛋）', () => {
  it('有服务端原文：灯下面直接打原文（非 Tooltip/title）', () => {
    const { getByText } = renderRow(episode('failed'), '音频轨提取失败：ffprobe 退出码 1');
    const line = getByText(/^失败原因：音频轨提取失败/);
    expect(line.closest('[role="tooltip"]')).toBeNull();
    expect(line.hasAttribute('title')).toBe(false);
  });

  it('库里没有原因：如实说没记录并指向日志，不静默只剩四个字', () => {
    const { getByText } = renderRow(episode('failed'), '');
    expect(getByText(/失败原因未入库/)).toBeTruthy();
  });

  it('非失败态不带原因（旧原文不串台）', () => {
    const { queryByText } = renderRow(episode('done'), '上一轮的失败原文');
    expect(queryByText(/上一轮的失败原文/)).toBeNull();
  });
});

describe('封面 NULL 防线（库内 NULL 原样过线）', () => {
  it('cover_path 为 null：走占位，不渲染 img（绝不请求 mediaUrl(null)）', () => {
    const { container } = renderRow({ ...episode('pending'), cover_path: null });
    expect(container.querySelector('img')).toBeNull();
  });

  it('cover_path 有值：正常渲染 img', () => {
    const { container } = renderRow({ ...episode('pending'), cover_path: 'D:/covers/e1.jpg' });
    expect(container.querySelector('img')).not.toBeNull();
  });
});
