/** 工具箱：视频文案提取 / 语音转文字 / 文字转语音三个可独立使用的工具，
 * 顶部流程轨表达「提取→校对→配音→导出」的串联路径，产物在底部本次记录中集中操作；
 * 试跑一条作为低频免文案全链入口收进右上角弹窗。 */
import { RocketOutlined } from '@ant-design/icons';
import { Button, Tabs } from 'antd';
import type { ReactElement } from 'react';
import { useRef, useState } from 'react';
import { PageHeader, PageShell } from '../../components/layout/PageKit';
import { ArtifactPanel } from './ArtifactPanel';
import { AsrTool } from './AsrTool';
import { ExtractTool } from './ExtractTool';
import { ToolFlowRail, type ToolFlowStage } from './ToolFlowRail';
import { TrialRunModal } from './TrialRunModal';
import { TtsTool } from './TtsTool';
import type { ToolArtifact } from './toolShared';

type ToolTab = 'extract' | 'asr' | 'tts';
type CopyKind = 'extract' | 'asr';

const PAGE_DESC =
  '不依赖具体剧的独立小工具：本地视频/音频提取文案、语音转文字、文字转语音；文案可改写后直接送配音，产物在本机留存并可快速打开。';

export function ToolsPage(): ReactElement {
  const [activeTab, setActiveTab] = useState<ToolTab>('extract');
  const [ttsDraft, setTtsDraft] = useState('');
  const [ttsSource, setTtsSource] = useState<string | null>(null);
  const [artifacts, setArtifacts] = useState<ToolArtifact[]>([]);
  const [lastCopyKind, setLastCopyKind] = useState<CopyKind>('extract');
  const [trialOpen, setTrialOpen] = useState(false);
  const artifactRef = useRef<HTMLDivElement | null>(null);

  const sendToTts = (text: string, sourceName?: string): void => {
    setTtsDraft(text);
    setTtsSource(sourceName ?? null);
    setActiveTab('tts');
  };

  const addArtifact = (input: Omit<ToolArtifact, 'id' | 'createdAt'>): void => {
    if (input.kind === 'video') setLastCopyKind('extract');
    if (input.kind === 'audio') setLastCopyKind('asr');
    setArtifacts((prev) => [
      { ...input, id: `${input.kind}-${String(Date.now())}-${String(prev.length)}`, createdAt: Date.now() },
      ...prev,
    ]);
  };

  const hasCopy = artifacts.some((item) => item.kind === 'video' || item.kind === 'audio');
  const hasTts = artifacts.some((item) => item.kind === 'tts');

  const currentStage: ToolFlowStage = activeTab === 'tts' ? (hasTts ? 3 : 2) : hasCopy ? 1 : 0;

  const onFlowSelect = (index: number): void => {
    if (index <= 1) {
      setActiveTab(lastCopyKind);
    } else if (index === 2) {
      setActiveTab('tts');
    } else {
      const el = artifactRef.current;
      if (el && typeof el.scrollIntoView === 'function') {
        el.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
      }
    }
  };

  return (
    <PageShell>
      <PageHeader
        title="工具箱"
        desc={PAGE_DESC}
        actions={
          <Button icon={<RocketOutlined />} onClick={() => { setTrialOpen(true); }}>
            试跑一条成片
          </Button>
        }
      />

      <ToolFlowRail current={currentStage} onSelect={onFlowSelect} />

      <Tabs
        activeKey={activeTab}
        onChange={(key) => { setActiveTab(key as ToolTab); }}
        items={[
          {
            key: 'extract',
            label: '视频文案提取',
            children: <ExtractTool onSendToTts={sendToTts} onArtifact={addArtifact} />,
          },
          {
            key: 'asr',
            label: '语音转文字',
            children: <AsrTool onSendToTts={sendToTts} onArtifact={addArtifact} />,
          },
          {
            key: 'tts',
            label: '文字转语音',
            children: (
              <TtsTool
                draft={ttsDraft}
                onDraft={setTtsDraft}
                sourceName={ttsSource}
                onClearSource={() => { setTtsSource(null); }}
                onArtifact={addArtifact}
              />
            ),
          },
        ]}
      />

      <div ref={artifactRef}>
        <ArtifactPanel artifacts={artifacts} onSendText={sendToTts} />
      </div>

      <TrialRunModal open={trialOpen} onClose={() => { setTrialOpen(false); }} />
    </PageShell>
  );
}
