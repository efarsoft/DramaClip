/** 云端引擎启用前告知：五个域都必须说清外发类别、计费、关闭与本地替代。 */
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import { CloudDataNotice } from '../CloudDataNotice';

afterEach(cleanup);

describe('CloudDataNotice', () => {
  it.each([
    ['llm', '台词摘录', 'token', '本地端点', 'Ollama'],
    ['asr_cloud', '音频切片', '音频时长', '本地模型', 'Whisper'],
    ['tts_cloud', '克隆参考音频', '字符', '本地引擎', '本地配音'],
    ['image', '画面帧', 'token', '关闭视觉轨', '本地画面理解'],
    ['music_cloud', '风格描述', '生成时长', '本地 ACE-Step', 'ACE-Step'],
    ['image_gen', '成片参考帧', '生成张数', '停用该配置', '真实帧'],
  ])('%s 域告知完整', (domain, payload, billing, disable, local) => {
    render(<CloudDataNotice domain={domain} />);
    expect(screen.getByText('云端外发与计费')).toBeTruthy();
    const text = screen.getByText(/所选服务商/).textContent;
    expect(text).toContain(payload);
    expect(text).toContain(billing);
    expect(text).toContain(disable);
    expect(text).toContain(local);
  });
});
