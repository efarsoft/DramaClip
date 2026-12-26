/**
 * 本剧成片（导出交付台）：渲染中 / 待处理 / 已完成 / 已取消四态。
 *
 * - 失败不把整段 RuntimeError 平铺成墙：人话标题走 jobFailure，原文折叠进「详情」，
 *   认得的环境故障给「去运行环境修复」，同因多条由 dominantFailure 聚成一条横幅。
 * - cancelled 是无产物终态，不能混进「历史成片」（行点不开）。
 * - 已完成是作品而非任务：用成片库同款竖幅海报网格（cover_path 钩帧，缺帧走模式色占位），
 *   卡身给时间、体积、算力/降级留痕与打开目录；在制/失败/取消仍是紧凑状态行。
 */
import { Button, Empty, Popconfirm, Progress, Tag, Tooltip } from 'antd';
import { PlayCircleOutlined } from '@ant-design/icons';
import { useNavigate } from 'react-router-dom';
import { useState, type ReactElement } from 'react';
import type { ExportJob } from '@dramaclip/protocol';
import { modeLabel } from '../../components/modeMeta';
import { PageSection } from '../../components/layout/PageKit';
import { exportApi, mediaUrl, revealInFolder } from '../../services/client';
import { computeLabel } from '../engines/assetState';
import { errorText } from '../engines/errorText';
import { dominantFailure, failureHeadline, failureRoute } from '../jobs/jobFailure';
import { dramaReviewPath } from '../../app/routes';
import { reasonOr } from './poll';
import { durationLabel, formatSize, formatWhen, modeColor } from '../works/worksView';
import './exportsWorkspace.css';

type Bucket = 'active' | 'failed' | 'completed' | 'cancelled';
type Filter = Bucket;

/** 手动筛选之外的默认落桶顺序：先看到交付物，其次在制进度；没有成品/在制时才落到异常。 */
const BUCKET_ORDER: readonly Bucket[] = ['completed', 'active', 'failed', 'cancelled'];

const BUCKET_TITLE: Record<Bucket, string> = {
  failed: '失败与重试',
  active: '渲染队列',
  completed: '历史成片',
  cancelled: '已取消',
};

function isRendering(job: ExportJob): boolean {
  return job.status === 'pending' || job.status === 'running';
}

function bucketOf(job: ExportJob): Bucket {
  if (job.status === 'failed') return 'failed';
  if (job.status === 'completed') return 'completed';
  if (job.status === 'cancelled') return 'cancelled';
  // pending/running 为渲染中；其余未知非成功终态按「已取消/未产出」弱处理，不冒充成片。
  if (isRendering(job)) return 'active';
  return 'cancelled';
}

function countByBucket(exports: readonly ExportJob[]): Record<Bucket, number> {
  const counts: Record<Bucket, number> = { active: 0, failed: 0, completed: 0, cancelled: 0 };
  for (const job of exports) counts[bucketOf(job)] += 1;
  return counts;
}

/** 首次进入且用户未手选时的默认桶（顺序见 BUCKET_ORDER）；exports 非空时必有一桶非零。 */
function autoBucket(counts: Record<Bucket, number>): Bucket {
  for (const bucket of BUCKET_ORDER) {
    if (counts[bucket] > 0) return bucket;
  }
  return 'completed';
}

export function ExportsCard({
  exports,
  onRefresh,
  projectId,
}: {
  exports: ExportJob[] | null;
  onRefresh: () => void | Promise<void>;
  /** 剧 id：空态「去审查选方案」深链用；缺省时只给文字，不造假入口。 */
  projectId?: string;
}): ReactElement {
  // null = 尚未加载；加载后用户选择优先，未选择时按数据自动落桶。
  const [picked, setPicked] = useState<Filter | null>(null);
  const [bulkRetrying, setBulkRetrying] = useState(false);

  if (exports === null) {
    return (
      <div className="dc-ex">
        <PageSection title="本剧成片" dense>
          <Empty description="正在读取成片任务…" styles={{ image: { height: 60 } }} />
        </PageSection>
      </div>
    );
  }

  if (exports.length === 0) {
    return <EmptyExports projectId={projectId} />;
  }

  const counts = countByBucket(exports);
  const filter: Filter = picked ?? autoBucket(counts);
  const failedJobs = exports.filter((job) => bucketOf(job) === 'failed');
  // 跨桶失败摘要（成品优先时，失败不占首屏，但根因与入口仍要在成片页可见）。
  const failureGroup = dominantFailure(
    failedJobs.map((job) => reasonOr(job.error, '')).filter((text) => text !== ''),
  );
  const bulkRetry = async (): Promise<void> => {
    setBulkRetrying(true);
    try {
      // 无批量 RPC：逐条提交；单条失败不阻断其余，刷新后未提交成功的仍留在失败桶。
      for (const job of failedJobs) {
        try {
          await exportApi.retry(job.id);
        } catch {
          // 保留在列表，由行内重试错误与下一次刷新反映。
        }
      }
      await onRefresh();
    } finally {
      setBulkRetrying(false);
    }
  };

  const visibleJobs = exports.filter((job) => bucketOf(job) === filter);

  return (
    <div className="dc-ex">
      <ExportSummary
        counts={counts}
        activeFilter={filter}
        onPick={(bucket) => { setPicked(bucket); }}
      />
      <PageSection title="本剧成片" dense>
        {filter === 'failed' && failedJobs.length > 1 && (
          <div className="dc-ex-bar">
            <FailureAggregate jobs={failedJobs} />
            <Popconfirm
              title={`重新提交这 ${String(failedJobs.length)} 条失败任务？`}
              description="会重新合成配音并渲染；若根因是运行环境缺失，建议先修复环境再重试。"
              okText="全部重试"
              cancelText="取消"
              onConfirm={() => void bulkRetry()}
            >
              <Button size="small" loading={bulkRetrying}>
                全部重试（{String(failedJobs.length)}）
              </Button>
            </Popconfirm>
          </div>
        )}

        {/* 非失败桶（默认是成片）下，只给一条可跳转的失败摘要，不把错误墙铺在成品前面。 */}
        {filter !== 'failed' && failedJobs.length > 0 && (
          <FailureNotice
            count={failedJobs.length}
            group={failureGroup}
            onReview={() => { setPicked('failed'); }}
          />
        )}

        <section className="dc-ex-group">
          <h3>
            {BUCKET_TITLE[filter]}
            <span>{String(counts[filter])}</span>
          </h3>
          {counts[filter] > 0 ? (
            filter === 'completed' ? (
              <div className="dc-ex-posters">
                {visibleJobs.map((job) => (
                  <CompletedPosterCard key={job.id} job={job} />
                ))}
              </div>
            ) : (
              <div className="dc-ex-list">
                {visibleJobs.map((job) => (
                  <ExportRow key={job.id} job={job} onRefresh={onRefresh} />
                ))}
              </div>
            )
          ) : (
            <Empty
              image={Empty.PRESENTED_IMAGE_SIMPLE}
              description={emptyHint(filter)}
              styles={{ image: { height: 48 } }}
            />
          )}
        </section>
      </PageSection>
    </div>
  );
}

/** 无任何成片任务的首屏：给唯一主出口回审查选方案；拿不到剧 id 时只保留说明。 */
function EmptyExports({ projectId }: { projectId?: string }): ReactElement {
  const navigate = useNavigate();
  const canLocate = projectId !== undefined && projectId !== '';
  return (
    <div className="dc-ex">
      <PageSection title="本剧成片" dense>
        <Empty
          description="还没有成片记录——到审查方案页选择方案并生成成片"
          styles={{ image: { height: 60 } }}
        >
          {canLocate && (
            <Button
              type="primary"
              onClick={() => {
                void navigate(dramaReviewPath(projectId));
              }}
            >
              去审查选方案
            </Button>
          )}
        </Empty>
      </PageSection>
    </div>
  );
}

function emptyHint(filter: Filter): string {
  if (filter === 'failed') return '没有需要处理的失败任务。';
  if (filter === 'active') return '当前没有排队或渲染中的任务。';
  if (filter === 'completed') return '还没有渲染完成的成片。';
  return '没有已取消的任务。';
}

function ExportSummary({
  counts,
  activeFilter,
  onPick,
}: {
  counts: Record<Bucket, number>;
  activeFilter: Filter;
  onPick: (bucket: Bucket) => void;
}): ReactElement {
  const items: readonly { key: Bucket; label: string; tone: string }[] = [
    { key: 'active', label: '渲染中', tone: 'processing' },
    { key: 'failed', label: '失败需处理', tone: counts.failed > 0 ? 'danger' : 'neutral' },
    { key: 'completed', label: '已完成', tone: 'success' },
    { key: 'cancelled', label: '已取消', tone: 'neutral' },
  ];
  return (
    <div className="dc-ex-kpis">
      {items.map((item) => {
        const active = activeFilter === item.key;
        return (
          <button
            key={item.key}
            type="button"
            className={`dc-ex-kpi dc-ex-kpi-${item.tone}${active ? ' is-on' : ''}`}
            aria-pressed={active}
            onClick={() => { onPick(item.key); }}
          >
            <span>{item.label}</span>
            <strong>{String(counts[item.key])}</strong>
          </button>
        );
      })}
    </div>
  );
}

/** 同因失败聚合横幅：≥2 条同一句话才出现；环境类给真实修复落点。 */
function FailureAggregate({ jobs }: { jobs: ExportJob[] }): ReactElement | null {
  const navigate = useNavigate();
  const group = dominantFailure(
    jobs.map((job) => reasonOr(job.error, '')).filter((text) => text !== ''),
  );
  if (group === null) return null;
  return (
    <div className="dc-ex-banner">
      <div className="dc-ex-banner-body">
        <strong>{`${String(group.count)} 条失败是同一个原因：${group.headline}`}</strong>
        <span>
          {group.route !== null
            ? '可先按右侧入口修复，再重试失败条目，不必从头规划。'
            : '可直接重试失败条目；仍失败的，建议更换当前配音引擎后重新出片。'}
        </span>
      </div>
      {group.route !== null && (
        <Button
          type="primary"
          size="small"
          onClick={() => {
            void navigate(`/engines/${group.route?.tab ?? 'runtime'}`);
          }}
        >
          {group.route.label}
        </Button>
      )}
    </div>
  );
}

/**
 * 非失败桶（默认成片页）顶部的轻量失败提醒：不铺开错误列表，只给规模、主导原因
 * 与「去失败队列」入口；认得的环境故障额外给一键修复落点。
 */
function FailureNotice({
  count,
  group,
  onReview,
}: {
  count: number;
  group: ReturnType<typeof dominantFailure>;
  onReview: () => void;
}): ReactElement {
  const navigate = useNavigate();
  const route = group?.route ?? null;
  return (
    <div className="dc-ex-banner dc-ex-notice">
      <div className="dc-ex-banner-body">
        <strong>
          {group !== null
            ? `${String(count)} 条失败待处理 · ${group.headline}`
            : `${String(count)} 条任务失败，需要处理`}
        </strong>
        <span>
          {route !== null
            ? '可先修复运行环境，或进入失败队列重试。'
            : '可进入失败队列重试；重试按当前配音引擎设置执行。'}
        </span>
      </div>
      <div className="dc-ex-notice-actions">
        {route !== null && (
          <Button
            size="small"
            onClick={() => {
              void navigate(`/engines/${route.tab}`);
            }}
          >
            {route.label}
          </Button>
        )}
        <Button type="primary" size="small" onClick={onReview}>
          {`查看失败（${String(count)}）`}
        </Button>
      </div>
    </div>
  );
}

function ExportRow({
  job,
  onRefresh,
}: {
  job: ExportJob;
  onRefresh: () => void | Promise<void>;
}): ReactElement | null {
  const bucket = bucketOf(job);
  if (bucket === 'failed') return <FailedCard job={job} onRefresh={onRefresh} />;
  if (bucket === 'active') return <ActiveCard job={job} />;
  if (bucket === 'cancelled') return <CancelledCard job={job} />;
  // completed 由海报网格渲染，不会进入这个紧凑行分派。
  return null;
}

function ModeGlyph({ tone }: { tone: 'ok' | 'err' | 'run' | 'off' }): ReactElement {
  return (
    <span className={`dc-ex-glyph dc-ex-glyph-${tone}`} aria-hidden>
      {tone === 'ok' ? (
        <svg viewBox="0 0 24 24" width="18" height="18" fill="currentColor"><path d="M8 5.5v13l11-6.5z" /></svg>
      ) : tone === 'err' ? (
        <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round"><path d="M12 7v6" /><circle cx="12" cy="16.5" r="1.2" fill="currentColor" stroke="none" /></svg>
      ) : tone === 'run' ? (
        <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round"><path d="M21 12a9 9 0 1 1-6.2-8.55" /></svg>
      ) : (
        <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round"><path d="M8 8l8 8M16 8l-8 8" /></svg>
      )}
    </span>
  );
}

function ModeLine({
  job,
  tag,
  onOpen,
}: {
  job: ExportJob;
  tag: ReactElement;
  /** 成功且有落盘路径时，模式名是键盘可达的详情入口（整行点击的无障碍等价物）。 */
  onOpen?: () => void;
}): ReactElement {
  const label = modeLabel(job.narration_mode);
  return (
    <div className="dc-ex-title">
      {onOpen !== undefined ? (
        <button
          type="button"
          className="dc-ex-mode dc-ex-mode-btn"
          aria-label={`打开成片详情：${label}`}
          onClick={(event) => {
            event.stopPropagation();
            onOpen();
          }}
        >
          <i className="dc-ex-dot" style={{ background: modeColor(job.narration_mode) }} aria-hidden />
          {label}
        </button>
      ) : (
        <span className="dc-ex-mode">
          <i className="dc-ex-dot" style={{ background: modeColor(job.narration_mode) }} aria-hidden />
          {label}
        </span>
      )}
      {tag}
    </div>
  );
}

function FailedCard({
  job,
  onRefresh,
}: {
  job: ExportJob;
  onRefresh: () => void | Promise<void>;
}): ReactElement {
  const navigate = useNavigate();
  const [retrying, setRetrying] = useState(false);
  const [retryProblem, setRetryProblem] = useState('');
  const [showRaw, setShowRaw] = useState(false);

  const raw = reasonOr(job.error, '服务端未给出原因');
  const headline = failureHeadline(raw);
  const route = failureRoute(raw);
  const when = formatWhen(job.completed_at ?? job.created_at);
  // 关联方案键：成片详情用 narration_plan_id，提交链路也可能只落 plan_id。
  const linkedPlanId = job.narration_plan_id ?? job.plan_id ?? '';

  const retry = (): void => {
    if (retrying) return;
    setRetrying(true);
    setRetryProblem('');
    exportApi
      .retry(job.id)
      .then(() => {
        // 刷新是父级注入的异步动作；这里显式忽略其回执，retry 自身的成败由本链 catch 兜底。
        void onRefresh();
      })
      .catch((error: unknown) => { setRetryProblem(errorText(error, '服务端未给出原因')); })
      .finally(() => { setRetrying(false); });
  };

  return (
    <article className="dc-ex-card dc-ex-card-err">
      <ModeGlyph tone="err" />
      <div className="dc-ex-main">
        <ModeLine job={job} tag={<Tag color="error">失败</Tag>} />
        <p className="dc-ex-headline">{headline}</p>
        {retryProblem !== '' && <p className="dc-ex-retry-err">{`重试失败：${retryProblem}`}</p>}
        {/* 完整原文常驻 DOM（规格 §3.1.4：不能只剩「原因」两个字）；视觉上限高，
            长异常链默认不铺成墙，需要时再展开。headline 已是全文时不重复渲染。 */}
        {raw !== headline && (
          <pre className={showRaw ? 'dc-ex-raw is-open' : 'dc-ex-raw'}>{raw}</pre>
        )}
        <div className="dc-ex-meta">
          {when !== '' && <span>{when}</span>}
          {job.duration_s !== undefined && job.duration_s > 0 && (
            <span>{durationLabel(job.duration_s)}</span>
          )}
          {raw !== headline && (
            <button type="button" className="dc-ex-link" onClick={() => { setShowRaw((v) => !v); }}>
              {showRaw ? '收起完整错误' : '展开完整错误'}
            </button>
          )}
        </div>
      </div>
      <div className="dc-ex-actions">
        {linkedPlanId !== '' && (
          <Button
            size="small"
            title="到审查页查看这条方案的文案与取材窗口"
            onClick={() => {
              void navigate(dramaReviewPath(job.project_id, linkedPlanId));
            }}
          >
            查看方案
          </Button>
        )}
        {route !== null && (
          <Button
            size="small"
            onClick={() => {
              void navigate(`/engines/${route.tab}`);
            }}
          >
            {route.label}
          </Button>
        )}
        <Button size="small" type="primary" loading={retrying} onClick={retry}>
          重试
        </Button>
      </div>
    </article>
  );
}

function ActiveCard({ job }: { job: ExportJob }): ReactElement {
  const percent = Math.max(0, Math.min(100, Math.round(job.progress)));
  return (
    <article className="dc-ex-card">
      <ModeGlyph tone="run" />
      <div className="dc-ex-main">
        <ModeLine
          job={job}
          tag={<Tag color="processing">{job.status === 'pending' ? '排队中' : '进行中'}</Tag>}
        />
        <div className="dc-ex-progress-row">
          <Progress percent={percent} size="small" className="dc-ex-progress" />
        </div>
      </div>
      <div className="dc-ex-side-num">{`${String(percent)}%`}</div>
    </article>
  );
}

function CancelledCard({ job }: { job: ExportJob }): ReactElement {
  const when = formatWhen(job.completed_at ?? job.created_at);
  return (
    <article className="dc-ex-card dc-ex-card-off">
      <ModeGlyph tone="off" />
      <div className="dc-ex-main">
        <ModeLine job={job} tag={<Tag>已取消</Tag>} />
        <div className="dc-ex-meta">{when !== '' && <span>{when}</span>}</div>
      </div>
    </article>
  );
}

function CompletedPosterCard({ job }: { job: ExportJob }): ReactElement {
  const navigate = useNavigate();
  const first = job.compute?.[0];
  const runtime = computeLabel(first);
  const degraded = job.degraded_notes ?? [];
  const when = formatWhen(job.completed_at ?? job.created_at);
  const outputPath = job.output_path;
  const openable = outputPath !== undefined && outputPath !== '';
  const cover = job.cover_path;
  // 时长是成片核心度量位，量不到显式「—」，不留空；0/负值同样视为量不到。
  const durationText = job.duration_s !== undefined ? durationLabel(job.duration_s) || '—' : '—';
  const openDetail = (): void => {
    // 成功但没有落盘路径时不进详情，避免点进一间黑房子。
    if (openable) void navigate(`/works/${job.id}`);
  };
  const openFolder = (): void => {
    if (outputPath !== undefined && outputPath !== '') void revealInFolder(outputPath);
  };

  return (
    <article
      className={`dc-ex-poster-card${openable ? ' is-openable' : ''}`}
      onClick={openable ? openDetail : undefined}
    >
      <div className="dc-ex-poster">
        {cover ? (
          <img className="dc-ex-poster-img" src={mediaUrl(cover)} alt="" loading="lazy" />
        ) : (
          <PlayCircleOutlined
            className="dc-ex-poster-glyph"
            style={{ color: modeColor(job.narration_mode) }}
          />
        )}
        <span className="dc-ex-poster-scrim" aria-hidden />
        <span className="dc-ex-poster-duration">{durationText}</span>
      </div>
      <div className="dc-ex-poster-body">
        <ModeLine
          job={job}
          tag={<Tag color="success">完成</Tag>}
          onOpen={openable ? openDetail : undefined}
        />
        <div className="dc-ex-meta">
          {when !== '' && <span>{when}</span>}
          <span>{formatSize(job.size_bytes)}</span>
          {runtime !== undefined && (
            <span className={first?.fallback === true ? 'dc-ex-warn' : ''}>{runtime}</span>
          )}
          {degraded.length > 0 && (
            <Tooltip
              title={degraded.map((note, index) => (
                <div key={`${String(note.at)}-${String(index)}`}>
                  {note.subject}：{note.outcome}
                </div>
              ))}
            >
              <span className="dc-ex-warn">{`降级 ${String(degraded.length)}`}</span>
            </Tooltip>
          )}
        </div>
        {openable && (
          <div
            className="dc-ex-poster-actions"
            onClick={(event) => { event.stopPropagation(); }}
          >
            <Button size="small" onClick={openFolder}>
              打开文件夹
            </Button>
          </div>
        )}
      </div>
    </article>
  );
}
