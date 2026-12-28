import { describe, expect, it } from 'vitest';

import { isFixedEndpointDefault, ttsCloudEngineOf } from '../cloudDomains';

describe('cloudDomains', () => {
  it('treats Bailian native hosts as cosyvoice_cloud, not OpenAI compatible', () => {
    expect(ttsCloudEngineOf('')).toBe('cosyvoice_cloud');
    expect(ttsCloudEngineOf('https://dashscope.aliyuncs.com/api/v1')).toBe(
      'cosyvoice_cloud',
    );
    expect(ttsCloudEngineOf('https://ws.cn-beijing.maas.aliyuncs.com/api/v1')).toBe(
      'cosyvoice_cloud',
    );
    expect(ttsCloudEngineOf('https://api.siliconflow.cn/v1')).toBe('openai_compat');
  });

  it('treats blank and Bailian workspace hosts as the native endpoint shape', () => {
    expect(isFixedEndpointDefault('asr_cloud', '')).toBe(true);
    expect(isFixedEndpointDefault('asr_cloud', '  ')).toBe(true);
    expect(
      isFixedEndpointDefault(
        'asr_cloud',
        'https://ws.cn-beijing.maas.aliyuncs.com/api/v1',
      ),
    ).toBe(true);
    expect(isFixedEndpointDefault('tts_cloud', 'https://api.siliconflow.cn/v1')).toBe(
      false,
    );
  });
});