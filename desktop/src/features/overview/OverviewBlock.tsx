/** 剧空间第一屏（概览五块）：打开一部剧，先回答「这剧在做什么、缺什么、下一步点哪」。
 *
 * 挂载在 `DramaShell` 滚动容器最顶部（`id=drama-section-overview`），**不是第五盏阶段灯**
 * （方案 §13.2：加灯会污染工作台矩阵的四阶段比较）。只读聚合，LLM 只在梗概那一块出现。
 */
import { App as AntdApp } from 'antd';
import type { ReactElement } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { PageSection } from '../../components/layout/PageKit';
import { tokens } from '../../styles/theme';
import { stepIsOnPage, stepPath, topCast } from './overviewView';
import {
  CastRow,
  GenreRow,
  LoglineRow,
  NextStepRow,
  OverviewPlaceholder,
  ProgressRow,
} from './OverviewRows';
import { useOverview } from './useOverview';

const STALE_NOTE = {
  fontSize: tokens.text.badge.size,
  lineHeight: tokens.text.badge.leading,
  color: tokens.colorWarning,
} as const;

export function OverviewBlock({ projectId }: { projectId?: string }): ReactElement {
  const params = useParams();
  const id = projectId ?? params.projectId ?? '';
  const navigate = useNavigate();
  const { message } = AntdApp.useApp();
  const overview = useOverview(id);
  const data = overview.data;

  if (data === null) {
    return (
      <section id="drama-section-overview">
        <PageSection title="概览">
          <OverviewPlaceholder
            error={overview.error}
            onRetry={() => {
              void overview.reload();
            }}
          />
        </PageSection>
      </section>
    );
  }

  const generate = (force: boolean): void => {
    overview.generate(force).then(
      () => {
        message.success(force ? '梗概已按当前分析重写' : '梗概写好了');
      },
      (error: unknown) => {
        message.error(`梗概没写成：${String(error)}`);
      },
    );
  };

  const goNext = (): void => {
    if (stepIsOnPage(data.next_step)) {
      document.getElementById('drama-section-intake')?.scrollIntoView({ block: 'start' });
      return;
    }
    void navigate(stepPath(id, data.next_step));
  };

  const stale = data.narrative.stale === true || data.bible?.stale === true;
  return (
    <section id="drama-section-overview">
      <PageSection
        title="概览"
        extra={stale ? <span style={STALE_NOTE}>分析变过，下面有旧内容</span> : null}
      >
        <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceLg }}>
          <LoglineRow
            data={data}
            generating={overview.generating}
            onGenerate={() => {
              generate(data.narrative.state !== 'empty');
            }}
          />
          <CastRow cast={topCast(data.bible?.payload?.characters)} />
          <GenreRow data={data} />
          <ProgressRow data={data} />
          <NextStepRow data={data} onNext={goNext} />
        </div>
      </PageSection>
    </section>
  );
}
