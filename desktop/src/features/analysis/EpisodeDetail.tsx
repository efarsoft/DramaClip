/** 右栏·复合面板：播放器(高光标记) → 高光列表 → 转写编辑 → 操作。 */
import { tokens } from '../../styles/theme';
import { App as AntdApp, Alert, Card, Empty } from 'antd';
import { memo, useMemo, useState } from 'react';
import type {
  AnalysisPageState,
  AsrSegment,
  Episode,
  EpisodeCastMember,
  VisualFrame,
} from '@dramaclip/protocol';
import { ActionsCard, PlayerHighlightsRow } from './DetailCards';
import { reanalyzeEpisode } from './reanalyze';
import { CurveCard } from './CurveCard';
import { SpeakerMappingCard } from './SpeakerMappingCard';
import { TranscriptCard } from './TranscriptCard';
import { useEpisodeSeek } from './useEpisodeSeek';
import { useRefineEpisode } from './useRefineEpisode';
import { useResyncSemantic } from './useResyncSemantic';
import { useTranscriptSave } from './useTranscriptSave';

interface DetailProps {
  projectId: string;
  episodes: Episode[];
  activeEpisodeId: string | null;
  results: AnalysisPageState | null;
  onReload: () => void;
}

/** 选中剧集的详情面板。memo 化：分栏拖拽的 mousemove 重渲染宿主时本面板
 * props 引用全稳定（results/episodes 来自上层 state），整段跳过。 */
export const EpisodeDetail = memo(function EpisodeDetail({
  projectId,
  episodes,
  activeEpisodeId,
  results,
  onReload,
}: DetailProps): React.ReactElement {
  const { message } = AntdApp.useApp();
  const notifyError = (text: string): void => {
    message.error(text);
  };
  const notifyOk = (text: string): void => {
    message.success(text);
  };
  const { videoRef, seek } = useEpisodeSeek(activeEpisodeId);
  const resync = useResyncSemantic(projectId, activeEpisodeId ?? '', onReload);
  const refine = useRefineEpisode(projectId, activeEpisodeId ?? '', onReload);
  const transcript = transcriptOf(results, activeEpisodeId);
  const saveEdit = useTranscriptSave(projectId, activeEpisodeId, transcript, onReload);
  const episode = episodes.find((item) => item.id === activeEpisodeId) ?? null;
  const clipping = results?.episodes.find((item) => item.episode_id === activeEpisodeId)?.clipping === true;
  const highlights = useMemo(
    () => (activeEpisodeId === null ? [] : (results?.highlights?.[activeEpisodeId] ?? [])),
    [activeEpisodeId, results],
  );
  const conflicts = useMemo(
    () => (activeEpisodeId === null ? [] : (results?.conflict_scores?.[activeEpisodeId] ?? [])),
    [activeEpisodeId, results],
  );
  const visualTrack = useMemo(
    () => (activeEpisodeId === null ? undefined : results?.visual_tracks?.[activeEpisodeId]),
    [activeEpisodeId, results],
  );
  const visualFrames = visualTrack?.frames ?? [];
  // 本集人物表（speaker_identity_flow 落库）：随详情按集补拉，只读展示
  const cast = useMemo(
    () => (activeEpisodeId === null ? [] : (results?.characters?.[activeEpisodeId] ?? [])),
    [activeEpisodeId, results],
  );
  // 真名映射（2.2）：项目级单份，映射卡编辑、转写卡 Chip 显示共用同一份状态
  const [speakerMapping, setSpeakerMapping] = useState<Record<string, string>>({});
  const speakerLabels = useMemo(() => {
    const seen: string[] = [];
    for (const seg of transcript) {
      if (seg.speaker && !seen.includes(seg.speaker)) seen.push(seg.speaker);
    }
    return seen;
  }, [transcript]);

    if (episode === null) return <EmptyDetail />;
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceLg }}>
      {clipping && (
        <Alert
          type="warning"
          showIcon
          title="这集源音频已经削顶。成片限幅只能压电平，不能把平顶长回来。"
        />
      )}
      <PlayerHighlightsRow
        episode={episode}
        highlights={highlights}
        videoRef={videoRef}
        onSeek={seek}
      />
      <CurveCard points={conflicts} onSeek={seek} />
      {visualFrames.length > 0 && (
        <VisualTrackCard frames={visualFrames} engine={visualTrack?.engine} onSeek={seek} />
      )}
      <BottomCards
        transcript={transcript}
        cast={cast}
        resyncing={resync.running}
        refining={refine.running}
        onSeek={seek}
        onSaveEdit={saveEdit}
        onRefine={() => {
          refine.run().catch((error: unknown) => {
            notifyError(error instanceof Error ? error.message : String(error));
          });
        }}
        speakerLabels={speakerLabels}
        speakerMapping={speakerMapping}
        onSpeakerMapping={setSpeakerMapping}
        episodeNumber={episode.episode_number}
        projectId={projectId}
        onReload={onReload}
        onRerun={() => {
          runResync(resync, notifyError);
        }}
        onReanalyze={() => {
          reanalyzeEpisode(projectId, episode.id, episode.episode_number, notifyOk, notifyError);
        }}
      />
    </div>
  );
});

interface BottomProps {
  transcript: readonly AsrSegment[];
  cast: readonly EpisodeCastMember[];
  resyncing: boolean;
  refining: boolean;
  onSeek: (seconds: number) => void;
  onSaveEdit: (index: number, text: string) => void;
  onRefine: () => void;
  speakerLabels: string[];
  speakerMapping: Record<string, string>;
  onSpeakerMapping: (next: Record<string, string>) => void;
  episodeNumber: number;
  projectId: string;
  onReload: () => void;
  onRerun: () => void;
  onReanalyze: () => void;
}

function BottomCards(props: BottomProps): React.ReactElement {
  return (
    <>
      {props.cast.length > 0 && <EpisodeCastCard cast={props.cast} />}
      {props.speakerLabels.length > 0 && (
        <SpeakerMappingCard
          projectId={props.projectId}
          episodeNumber={props.episodeNumber}
          labels={props.speakerLabels}
          mapping={props.speakerMapping}
          onMapping={props.onSpeakerMapping}
          onSaved={props.onReload}
        />
      )}
      <TranscriptCard
        segments={props.transcript}
        resyncing={props.resyncing}
        refining={props.refining}
        onSeek={props.onSeek}
        onSaveEdit={props.onSaveEdit}
        onResync={props.onRerun}
        onRefine={props.onRefine}
        speakerMapping={props.speakerMapping}
        episodeNumber={props.episodeNumber}
      />
      <ActionsCard onReanalyze={props.onReanalyze} />
    </>
  );
}

/** 本集人物表卡（只读）：speaker_identity_flow 自动识别的落库结果；改名走下方人物卡，
 * 这里不提供编辑——同一个信息两处可改必然漂移。没证据的人物只出集内标签（name=null）。 */
export function EpisodeCastCard({ cast }: { cast: readonly EpisodeCastMember[] }): React.ReactElement {
  const mono = { fontFamily: tokens.fontFamilyMono } as const;
  const meta = {
    fontSize: tokens.text.meta.size,
    lineHeight: tokens.text.meta.leading,
  } as const;
  return (
    <Card
      size="small"
      title={
        <span>
          本集人物{' '}
          <span style={{ ...mono, color: tokens.textTertiary }}>{String(cast.length)} 人</span>
        </span>
      }
    >
      <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceXs }}>
        {cast.map((member) => (
          <div
            key={member.label}
            style={{ display: 'flex', gap: tokens.spaceSm, alignItems: 'baseline', minWidth: 0 }}
          >
            <span
              style={{
                ...meta,
                color: tokens.textPrimary,
                fontWeight: 600,
                flexShrink: 0,
              }}
            >
              {member.name ?? member.label}
            </span>
            <span style={{ ...meta, color: tokens.textTertiary, flexShrink: 0 }}>
              {[
                member.name !== null ? member.label : '',
                `${String(member.segments)} 段`,
              ]
                .filter((part) => part !== '')
                .join(' · ')}
            </span>
            {member.sample !== '' && (
              <span
                style={{
                  ...meta,
                  color: tokens.textSecondary,
                  overflow: 'hidden',
                  textOverflow: 'ellipsis',
                  whiteSpace: 'nowrap',
                }}
              >
                「{member.sample}」
              </span>
            )}
          </div>
        ))}
      </div>
    </Card>
  );
}

function EmptyDetail(): React.ReactElement {
  return (
    <Card size="small" style={{ minHeight: 300 }}>
      <Empty description="从左侧选择一集查看详情" />
    </Card>
  );
}

function runResync(
  resync: { run: () => Promise<void> },
  onError: (text: string) => void,
): void {
  resync.run().catch((error: unknown) => {
    onError(error instanceof Error ? error.message : String(error));
  });
}

function transcriptOf(
  results: AnalysisPageState | null,
  activeEpisodeId: string | null,
): readonly AsrSegment[] {
  if (activeEpisodeId === null || results === null) return [];
  return results.asr_segments?.[activeEpisodeId] ?? [];
}

/** 画面轨卡（P2b）：逐帧画面实据，点时间戳跳播；视觉档关闭/未跑的集不出现。 */
function VisualTrackCard({
  frames,
  engine,
  onSeek,
}: {
  frames: readonly VisualFrame[];
  engine?: string;
  onSeek: (seconds: number) => void;
}): React.ReactElement {
  const mono = { fontFamily: tokens.fontFamilyMono } as const;
  return (
    <Card
      size="small"
      title={
        <span>
          画面轨{' '}
          <span style={{ ...mono, color: tokens.textTertiary }}>
            {String(frames.length)} 帧{engine ? ` · ${engine}` : ''}
          </span>
        </span>
      }
    >
      <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceXs }}>
        {frames.map((frame) => (
          <div
            key={`${String(frame.t)}-${frame.scene}`}
            style={{ display: 'flex', gap: tokens.spaceSm, alignItems: 'baseline' }}
          >
            <button
              type="button"
              onClick={() => {
                onSeek(frame.t);
              }}
              style={{
                background: 'none',
                border: 'none',
                color: tokens.colorPrimary,
                cursor: 'pointer',
                padding: 0,
                fontSize: tokens.text.meta.size,
                fontFamily: tokens.fontFamilyMono,
                flexShrink: 0,
              }}
            >
              {`${frame.t.toFixed(1)}s`}
            </button>
            <span style={{ fontSize: tokens.text.meta.size, lineHeight: tokens.text.meta.leading, color: tokens.textSecondary }}>
              {[
                frame.shot,
                frame.scene,
                frame.people,
                frame.action,
                frame.mood ? `（${frame.mood}）` : '',
              ]
                .filter((part) => part !== '')
                .join(' ')}
            </span>
          </div>
        ))}
      </div>
    </Card>
  );
}
