/** 文字转语音右栏：本次合成结果或诚实空态（不放假音频行）。 */
import { SoundOutlined } from '@ant-design/icons';
import type { ReactElement } from 'react';
import { PageSection } from '../../components/layout/PageKit';
import { tokens } from '../../styles/theme';
import { SynthResultCard, type SynthResult } from './SynthResultCard';

export function TtsResultSection({ result }: { readonly result: SynthResult | null }): ReactElement {
  return (
    <PageSection title="合成结果" extra={<SoundOutlined style={{ color: tokens.textTertiary }} />}>
      {result === null ? (
        <div
          style={{
            border: `1px dashed ${tokens.borderSecondary}`,
            borderRadius: tokens.radiusControl,
            padding: `${tokens.spaceXl} ${tokens.spaceLg}`,
            textAlign: 'center',
            color: tokens.textTertiary,
            fontSize: tokens.text.meta.size,
          }}
        >
          还没有合成音频。
          <br />
          选好音色、粘贴文案后点「合成语音」。
        </div>
      ) : (
        <SynthResultCard result={result} />
      )}
    </PageSection>
  );
}
