/** 剧空间壳（W3·档3 结构手术 §3.2-1）：单路由 /drama/:id，两块内容上下堆叠。
 *
 * 0.2.8 B 线：滚动容器最顶部多一块「概览」（`overview`），**不是第五盏阶段灯**
 * （加灯会污染矩阵的四阶段比较）。它是只读聚合，与两段内容互不依赖。
 *
 * 阶段条是纯锚点：?focus= 由 StageBar/入口路径携带（overview/analysis/intake → 分析区块，
 * planning/export → 出片区块内部锚由 useFocusScroll 接管），滚动监听把「当前段」
 * 归到真实滚动位置——①④ 可达性问题由构造消失（旧双路由把 ①②③④ 切歪）。
 * 剧找不到时横幅压顶但区块照渲染：壳是加法，不替域页做「渲染与否」的决定。
 */
import { Alert, Button } from 'antd';
import { useEffect, useRef, useState, type ReactElement, type ReactNode } from 'react';
import { useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { tokens } from '../../styles/theme';
import { StageBar } from '../stages/StageBar';
import { type StageKey } from '../stages/stageState';
import { useDramaFacts } from './useDramaFacts';

/** 四段在真实内容里的落点：① 素材头 / ② 分析双栏 / ③ 规划 / ④ 出片。 */
const STAGE_ANCHORS: readonly (readonly [StageKey, string])[] = [
  ['intake', 'drama-section-intake'],
  ['analysis', 'drama-section-analysis'],
  ['planning', 'drama-section-planning'],
  ['export', 'drama-section-export'],
];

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
  const containerRef = useRef<HTMLDivElement | null>(null);
  const focus = searchParams.get('focus');
  const [current, setCurrent] = useState<StageKey>(
    focus === 'analysis' ? 'analysis' : focus === 'planning' || focus === 'export' ? 'planning' : 'intake',
  );

  // focus 锚点：overview / intake / analysis 滚到各自子区块；③④ 由出片页内部的
  // useFocusScroll 接管（它读同一 query），这里只负责滚到区块骨架。
  useEffect(() => {
    if (focus !== 'analysis' && focus !== 'intake' && focus !== 'overview') return;
    const anchors: Readonly<Record<string, string>> = {
      overview: 'drama-section-overview',
      intake: 'drama-section-intake',
      analysis: 'drama-section-analysis',
    };
    document.getElementById(anchors[focus] ?? focus)?.scrollIntoView({ block: 'start' });
  }, [focus]);

  // 滚动监听 → current（§3.2-1：current 由实际滚动子区块决定，不由路由后缀）。
  // 四段各有锚点后 ①④ 才可能成为当前位置；锚点缺席（如域页占位）回退到两段口径。
  const onScroll = (): void => {
    const container = containerRef.current;
    if (container === null) return;
    const boundary = container.getBoundingClientRect().top + 96;
    let best: StageKey = 'intake';
    for (const [key, anchor] of STAGE_ANCHORS) {
      const element = document.getElementById(anchor);
      if (element !== null && element.getBoundingClientRect().top <= boundary) best = key;
    }
    const production = document.getElementById('drama-section-produce-block');
    if (production !== null && production.getBoundingClientRect().top <= boundary) {
      if (best === 'intake' || best === 'analysis') best = 'planning';
    } else if (best === 'planning' || best === 'export') {
      best = 'analysis';
    }
    setCurrent(best);
  };

  return (
    <div style={{ height: '100%', minHeight: 0, display: 'flex', flexDirection: 'column', gap: tokens.spaceLg }}>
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
        <StageBar
          projectId={id}
          stages={state.kind === 'ok' ? state.stages : null}
          note={state.kind === 'ok' ? state.note : null}
          factsError={state.kind === 'ok' ? state.factsError : null}
          current={current}
          activeStage={state.kind === 'ok' ? state.activeStage : null}
          activeProgress={state.kind === 'ok' ? state.activeProgress : null}
        />
      )}
      <div
        ref={containerRef}
        data-testid="drama-shell-scroll"
        onScroll={onScroll}
        style={{ flex: 1, minHeight: 0, overflowY: 'auto', display: 'flex', flexDirection: 'column', gap: tokens.space2xl }}
      >
        <section id="drama-section-overview-block" style={{ display: 'flex', flexDirection: 'column' }}>
          {overview}
        </section>
        <section id="drama-section-analysis-block" style={{ display: 'flex', flexDirection: 'column' }}>
          {analysis}
        </section>
        <section id="drama-section-produce-block" style={{ display: 'flex', flexDirection: 'column' }}>
          {produce}
        </section>
      </div>
    </div>
  );
}
