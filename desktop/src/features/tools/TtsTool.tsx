/** 工具三：文字转语音。文案可由提取/转写/改写一键带入；音色走资源库音色卡，长文引擎内分块。 */
import { App as AntdApp, Button } from 'antd';
import type { VoiceProfileView } from '@dramaclip/protocol';
import type { ReactElement } from 'react';
import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { toolsApi, voiceApi } from '../../services/client';
import { PageSection } from '../../components/layout/PageKit';
import { tokens } from '../../styles/theme';
import { TtsComposeCard } from './TtsComposeCard';
import { TtsResultSection } from './TtsResultSection';
import type { SynthResult } from './SynthResultCard';
import { baseNameOf, type ToolArtifact } from './toolShared';
import { VoicePicker } from './VoicePicker';

export function TtsTool({
  draft,
  onDraft,
  sourceName,
  onClearSource,
  onArtifact,
}: {
  readonly draft: string;
  readonly onDraft: (text: string) => void;
  /** 文案来源名（提取/改写稿）；null 表示手动粘贴。 */
  readonly sourceName: string | null;
  readonly onClearSource: () => void;
  readonly onArtifact: (artifact: Omit<ToolArtifact, 'id' | 'createdAt'>) => void;
}): ReactElement {
  const { message } = AntdApp.useApp();
  const navigate = useNavigate();
  const [voices, setVoices] = useState<VoiceProfileView[]>([]);
  const [voicesLoading, setVoicesLoading] = useState(true);
  const [profileId, setProfileId] = useState('');
  const [synthesizing, setSynthesizing] = useState(false);
  const [result, setResult] = useState<SynthResult | null>(null);

  useEffect(() => {
    let stopped = false;
    void voiceApi
      .list()
      .then((list) => {
        if (!stopped) setVoices(list);
      })
      .catch(() => {
        // 音色库取不到不阻塞默认合成：留空列表，用户仍可用引擎默认音色。
        if (!stopped) setVoices([]);
      })
      .finally(() => {
        if (!stopped) setVoicesLoading(false);
      });
    return () => {
      stopped = true;
    };
  }, []);

  const charCount = draft.replace(/\s/g, '').length;
  const selectedName =
    profileId === '' ? '引擎默认音色' : voices.find((voice) => voice.id === profileId)?.name ?? '指定音色';

  const onSynthesize = (): void => {
    if (draft.trim() === '') {
      message.warning('先粘贴文案');
      return;
    }
    setSynthesizing(true);
    // 默认音色保持单参调用（与旧契约一致）；选定音色卡才带 profileId。
    const request = profileId === '' ? toolsApi.tts(draft) : toolsApi.tts(draft, { profileId });
    void request
      .then((r) => {
        setResult({ path: r.path, engine: r.engine, chars: r.chars, voiceName: selectedName });
        message.success(`合成完成（${String(r.chars)} 字 · ${selectedName}）`);
        onArtifact({
          kind: 'tts',
          sourceName: baseNameOf(r.path),
          meta: `${String(r.chars)} 字 · ${selectedName}`,
          audioPath: r.path,
        });
      })
      .catch((error: unknown) => {
        message.error(error instanceof Error ? error.message : String(error));
      })
      .finally(() => {
        setSynthesizing(false);
      });
  };

  return (
    <div
      style={{
        display: 'grid',
        gridTemplateColumns: 'minmax(0, 1fr) 340px',
        gap: tokens.spaceLg,
        alignItems: 'start',
      }}
    >
      <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceLg }}>
        <TtsComposeCard
          draft={draft}
          onDraft={onDraft}
          sourceName={sourceName}
          onClearSource={onClearSource}
          synthesizing={synthesizing}
          charCount={charCount}
          onSynthesize={onSynthesize}
        />

        <PageSection
          title="配音音色"
          extra={
            <Button
              size="small"
              type="text"
              onClick={() => {
                void navigate('/assets');
              }}
            >
              管理音色 →
            </Button>
          }
        >
          <VoicePicker voices={voices} loading={voicesLoading} profileId={profileId} onSelect={setProfileId} />
        </PageSection>
      </div>

      <TtsResultSection result={result} />
    </div>
  );
}
