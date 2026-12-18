/** 首页“继续上次”主卡：进入矩阵推荐的当前卡点动作（2026-12 设计稿）。 */
import { ArrowRightOutlined, ClockCircleOutlined, PlayCircleFilled } from '@ant-design/icons';
import { Button } from 'antd';
import type { ReactElement } from 'react';
import { useNavigate } from 'react-router-dom';
import { dramaFocusPath } from '../../app/routes';
import type { MatrixRow } from './matrixRows';
import { whenLabel } from './relativeTime';

export function HomeHero({
  row,
  serverTimeMs,
  analysisKnown,
}: {
  row: MatrixRow;
  serverTimeMs: number;
  analysisKnown: boolean;
}): ReactElement {
  const navigate = useNavigate();
  const description = row.note?.text
    ?? `${String(row.project.episode_count)} 集素材已就位，可继续分析、生成方案或提交渲染。`;

  return (
    <section className="dc-home-hero">
      <div className="dc-home-hero-copy">
        <span className="dc-home-hero-chip"><i />{`继续上次 · ${row.cont.label}`}</span>
        <h2 className="dc-home-hero-title">{row.project.name}</h2>
        <p className="dc-home-hero-desc">{description}</p>
        <div className="dc-home-hero-actions">
          <Button
            type="primary"
            onClick={() => {
              void navigate(row.cont.route);
            }}
          >
            {row.cont.label}<ArrowRightOutlined />
          </Button>
          <Button
            onClick={() => {
              void navigate(dramaFocusPath(row.project.id, 'analysis'));
            }}
          >
            进入素材分析
          </Button>
        </div>
        <div className="dc-home-hero-meta">
          <span><ClockCircleOutlined />{`上次编辑 ${whenLabel(row.lastActivityMs, serverTimeMs)}`}</span>
          <span>
            {`${String(row.project.episode_count)} 集`}
            {analysisKnown ? ` · 已分析 ${String(row.project.analyzed_count ?? 0)} 集` : ''}
          </span>
          {row.lastWorkMs > 0 && <span>{`最近成片 ${whenLabel(row.lastWorkMs, serverTimeMs)}`}</span>}
        </div>
      </div>
      <div className="dc-home-hero-art" aria-hidden="true">
        <div className="dc-home-hero-visual">
          <div className="dc-home-preview second">
            <span className="dc-home-play"><PlayCircleFilled /></span>
          </div>
          <div className="dc-home-preview">
            <span className="dc-home-play"><PlayCircleFilled /></span>
          </div>
          <div className="dc-home-timeline">
            <div className="dc-home-track"><i style={{ width: '34%' }} /><i className="v" style={{ width: '22%' }} /><i style={{ width: '18%' }} /><i className="g" style={{ width: '16%' }} /></div>
            <div className="dc-home-track"><i className="v" style={{ width: '24%' }} /><i style={{ width: '38%' }} /><i className="g" style={{ width: '20%' }} /></div>
            <div className="dc-home-track"><i className="g" style={{ width: '44%' }} /><i className="v" style={{ width: '18%' }} /><i style={{ width: '26%' }} /></div>
            <span className="dc-home-playhead" />
          </div>
        </div>
      </div>
    </section>
  );
}
