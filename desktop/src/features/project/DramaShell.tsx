/** 剧空间壳：单路由 /drama/:id，按五段工作区切换面板。
 *
 * 旧 ?focus= 锚点仍可识别：intake/analysis 进分析台，planning 进规划，
 * export 进成片记录。面板切换使用 hidden 保活，避免在分析/规划之间来回时丢掉
 * 表单状态、批次轮询和方案勾选。
 */
import { Alert, Button } from 'antd';
import { LeftOutlined } from '@ant-design/icons';
import { useEffect, type ReactElement, type ReactNode } from 'react';
import { useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { tokens } from '../../styles/theme';
import { dramaTabFromFocus, type DramaTabId } from '../../app/routes';
import { BlockNoteLine } from '../stages/StageMicro';
import { useDramaFacts } from './useDramaFacts';
import { DramaTabBar } from './DramaTabBar';
import './dramaWorkspace.css';

export function DramaShell({
  overview,
  analysis,
  produce,
}: {
  overview: ReactNode;
  analysis: ReactNode;
  produce: ReactNode;
}): ReactElement {
  const { projectId } = useParams();
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const id = projectId ?? '';
  const { state } = useDramaFacts(id);
  const focus = searchParams.get('focus');
  const tab = dramaTabFromFocus(focus);

  // 分析台内部仍保留「素材头 / 分析双栏」两个锚点。切到分析面板后再滚动，
  // 避免在 display:none 面板里 scrollIntoView 不生效。
  useEffect(() => {
    if (tab !== 'analysis') return;
    if (focus !== 'analysis' && focus !== 'intake') return;
    const anchorId = focus === 'intake' ? 'drama-section-intake' : 'drama-section-analysis';
    document.getElementById(anchorId)?.scrollIntoView({ block: 'start' });
  }, [focus, tab]);

  return (
    <div style={{ height: '100%', minHeight: 0, display: 'flex', flexDirection: 'column', gap: tokens.spaceMd }}>
      {state.kind === 'missing' && (
        <Alert
          type="warning"
          showIcon
          title={`这部剧对不上账：${state.reason}`}
          description="下方页面照常渲染，用它自己的数据口径说话；剧库有实时列表。"
          action={
            <Button
              size="small"
              onClick={() => {
                void navigate('/dramas');
              }}
            >
              回剧库
            </Button>
          }
        />
      )}

      {state.kind !== 'missing' && (
        <>
          {state.kind === 'ok' && (
            <DramaProjectHeader
              name={state.project.name}
              episodeCount={state.project.episode_count}
              analyzedCount={state.project.analyzed_count ?? 0}
              tab={tab}
            />
          )}
          <DramaTabBar
            projectId={id}
            current={tab}
            stages={state.kind === 'ok' ? state.stages : null}
            note={state.kind === 'ok' ? state.note : null}
            activeStage={state.kind === 'ok' ? state.activeStage : null}
            activeProgress={state.kind === 'ok' ? state.activeProgress : null}
          />
          {state.kind === 'ok' && state.note !== null && (
            <BlockNoteLine
              note={state.note}
              onAction={(route) => {
                void navigate(route);
              }}
            />
          )}
          {state.kind === 'ok' && state.note === null && state.factsError !== null && (
            <span style={{ fontSize: tokens.text.meta.size, lineHeight: tokens.text.meta.leading, color: tokens.textTertiary }}>
              {`阶段账不可用：${state.factsError}。灯点灰是「取不到」，不是「没进行」。`}
            </span>
          )}
        </>
      )}

      <div
        data-testid="drama-shell-viewport"
        style={{ flex: 1, minHeight: 0, overflow: 'hidden' }}
      >
        <WorkspacePanel active={tab === 'overview'} testId="drama-panel-overview">
          {overview}
        </WorkspacePanel>
        <WorkspacePanel active={tab === 'analysis'} testId="drama-panel-analysis">
          {analysis}
        </WorkspacePanel>
        <WorkspacePanel active={tab === 'planning' || tab === 'review' || tab === 'exports'} testId="drama-panel-produce">
          {produce}
        </WorkspacePanel>
      </div>
    </div>
  );
}

const HEADER_HINT: Record<DramaTabId, string> = {
  overview: '下一步动作以本页推荐为准',
  analysis: '转写、热词和导出操作集中在素材工作条',
  planning: '取材范围与生成参数只作用本次规划',
  review: '确认文案和取材窗口后生成成片',
  exports: '渲染进度、失败重试和历史成片集中在本页',
};

function DramaProjectHeader({
  name,
  episodeCount,
  analyzedCount,
  tab,
}: {
  name: string;
  episodeCount: number;
  analyzedCount: number;
  tab: DramaTabId;
}): ReactElement {
  const navigate = useNavigate();
  const allAnalyzed = episodeCount > 0 && analyzedCount >= episodeCount;
  return (
    <header className="dc-drama-header">
      <Button
        size="small"
        icon={<LeftOutlined />}
        onClick={() => {
          void navigate('/dramas');
        }}
      >
        项目
      </Button>
      <h1>{name}</h1>
      <span className="dc-drama-meta">
        共 <strong>{String(episodeCount)}</strong> 集
      </span>
      <span className="dc-drama-meta">
        已分析 <strong>{String(analyzedCount)}/{String(episodeCount)}</strong>
      </span>
      {allAnalyzed && <span className="dc-drama-tag">分析已齐</span>}
      <span className="dc-drama-header-side">{HEADER_HINT[tab]}</span>
    </header>
  );
}

function WorkspacePanel({
  active,
  testId,
  children,
}: {
  active: boolean;
  testId: string;
  children: ReactNode;
}): ReactElement {
  return (
    <section
      data-testid={testId}
      hidden={!active}
      style={{
        height: '100%',
        minHeight: 0,
        overflowY: 'auto',
        display: active ? 'flex' : 'none',
        flexDirection: 'column',
      }}
    >
      {children}
    </section>
  );
}
