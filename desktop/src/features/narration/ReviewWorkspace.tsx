/** 审查方案工作区的中栏详情与右栏检查清单。
 * 只展示规划快照里的真实文案、时间轴和服务端体检结论，不补造配音/渲染检查。 */
import type { ReactElement } from 'react';
import { Button, Empty } from 'antd';
import type { NarrationPlan } from '@dramaclip/protocol';
import { modeLabel, useModeCards } from '../../components/modeMeta';
import { tokens } from '../../styles/theme';
import { copyFindingLabel, planCardView, type PlanCardView } from './planCards';
import { estimatedDurationS, formatDuration, PlanCopyButton } from './PlanCard';
import { SaveTemplateButton } from './SaveTemplateButton';
import { narrationTextsOf, timelineOf } from './planDataSafe';

interface SourceWindow {
  readonly episodeId: string;
  start: number;
  end: number;
}

function pad2(value: number): string {
  return String(value).padStart(2, '0');
}

function clockOf(value: number): string {
  if (!Number.isFinite(value) || value < 0) return '--:--';
  return `${pad2(Math.floor(value / 60))}:${pad2(Math.floor(value % 60))}`;
}

/** 把相邻的原声/环境声切片合并成用户能理解的取材窗口；旁白段不混入窗口时长。 */
function sourceWindowsOf(plan: NarrationPlan): SourceWindow[] {
  const windows: SourceWindow[] = [];
  for (const segment of timelineOf(plan.plan_data)) {
    if (segment.audio === 'narration') continue;
    const last = windows[windows.length - 1];
    if (
      last?.episodeId === segment.episode_id
      && segment.start <= last.end + 1.5
      && segment.end >= last.start
    ) {
      last.end = Math.max(last.end, segment.end);
      continue;
    }
    windows.push({ episodeId: segment.episode_id, start: segment.start, end: segment.end });
  }
  return windows;
}

export function ReviewDetail({
  plan,
  index,
  episodeNumbers,
  rerolling,
  onReroll,
  onForceExport,
  selected = false,
  selectable = true,
  onToggleSelect,
}: {
  plan: NarrationPlan;
  index: number;
  episodeNumbers: Record<string, number>;
  rerolling: boolean;
  onReroll: () => void;
  /** 质量门拦截后的唯一人工出口：打开确认弹窗，带原因放行。 */
  onForceExport?: () => void;
  /** 左栏勾选态在详情栏的镜像；不传则不显示选择按钮（只读调用方）。 */
  selected?: boolean;
  /** 过不了转化门禁时禁用选择，按钮说明原因。 */
  selectable?: boolean;
  onToggleSelect?: () => void;
}): ReactElement {
  const card = planCardView(plan);
  const scripts = narrationTextsOf(plan.plan_data);
  const windows = sourceWindowsOf(plan);
  const visibleWindows = windows.slice(0, 80);

  return (
    <section className="dc-rv-col dc-rv-detail">
      <header className="dc-rv-detail-head">
        <div className="dc-rv-title-wrap">
          <h2>{`${modeLabel(card.mode)} · 方案 ${pad2(index + 1)}`}</h2>
          <div className="dc-rv-subtitle">
            <span>{card.episodes}</span>
            <span>预计 {formatDuration(estimatedDurationS(plan))}</span>
            {card.overlap !== '' && <span>{card.overlap}</span>}
            {card.qualityLabel !== '' && <span>{card.qualityLabel}</span>}
          </div>
        </div>
        <div className="dc-rv-detail-actions">
          {onToggleSelect !== undefined && (
            <Button
              size="small"
              type={selected ? 'default' : 'primary'}
              disabled={!selectable}
              onClick={onToggleSelect}
            >
              {!selectable
                ? card.forceable ? '需强制导出' : '不能出片'
                : selected ? '取消选择' : '加入选择'}
            </Button>
          )}
          <PlanCopyButton plan={plan} />
          <SaveTemplateButton planId={plan.id} label={modeLabel(plan.narration_mode)} />
          <Button size="small" loading={rerolling} onClick={onReroll}>
            重掷此条
          </Button>
          {card.forceable && onForceExport !== undefined && (
            <Button size="small" danger onClick={onForceExport}>
              强制导出（已确认）
            </Button>
          )}
        </div>
      </header>

      <div className="dc-rv-scroll dc-rv-detail-body">
        <NonBlockingHint card={card} />
        {card.reason !== '' && <p className="dc-rv-angle-reason">{card.reason}</p>}
        {card.assets !== '' && <p className="dc-rv-assets">{card.assets}</p>}
        {card.storyline !== '' && <p className="dc-rv-assets">{card.storyline}</p>}
        {card.feasibilityLabel !== '' && (
          <FeasibilityNotice label={card.feasibilityLabel} detail={card.feasibilityDetail} />
        )}
        <QualityFindings issues={card.qualityIssues} />
        <IncrementSection increment={card.increment} />
        <CopyFindings findings={card.copyFindings} />

        <h3>旁白文案</h3>
        {scripts.length === 0 ? (
          <p className="dc-rv-muted">该模式没有旁白文案，将按取材窗口和原片声音生成。</p>
        ) : (
          <div className="dc-rv-script">
            {scripts.map((item, scriptIndex) => (
              <div className="dc-rv-script-line" key={item.id}>
                <span className="dc-rv-slot">{`旁白 ${pad2(scriptIndex + 1)}`}</span>
                <p>{item.text}</p>
              </div>
            ))}
          </div>
        )}

        <h3>取材窗口</h3>
        {visibleWindows.length === 0 ? (
          <Empty
            image={Empty.PRESENTED_IMAGE_SIMPLE}
            description="时间轴里还没有可展示的原声窗口"
            styles={{ image: { height: 44 } }}
          />
        ) : (
          <div className="dc-rv-windows">
            {visibleWindows.map((window, windowIndex) => {
              const episodeNumber = episodeNumbers[window.episodeId];
              const episodeLabel = episodeNumber === undefined
                ? '素材窗口'
                : `EP${pad2(episodeNumber)}`;
              return (
                <div
                  key={`${window.episodeId}-${String(window.start)}-${String(windowIndex)}`}
                  className="dc-rv-window"
                >
                  <span>{`${episodeLabel} ${clockOf(window.start)}–${clockOf(window.end)}`}</span>
                  <span>{`${String(Math.max(0, Math.round(window.end - window.start)))}s`}</span>
                </div>
              );
            })}
            {windows.length > visibleWindows.length && (
              <p className="dc-rv-muted">仅预览前 80 个连续窗口，完整内容可点「文案」核对。</p>
            )}
          </div>
        )}
      </div>
    </section>
  );
}

/** 可生成方案的建议区总提示：避免把 L2 建议和导出阻断混为同一层警告。 */
function NonBlockingHint({ card }: { card: PlanCardView }): ReactElement | null {
  const advisoryCount = card.qualityIssues.length
    + card.copyFindings.length
    + (card.increment.status === 'warn' || card.increment.status === 'fail' ? 1 : 0);
  if (!card.pickable || advisoryCount === 0) return null;
  return (
    <div className="dc-rv-nonblocking">
      当前没有阻断生成的硬问题；以下为写稿与质量建议，可直接加入生成，也可按建议重掷。
    </div>
  );
}

/** 有效增量自检：主观点、指标与问题单（旧方案/关闭档位显示未检测）。 */
function IncrementSection({ increment }: { increment: PlanCardView['increment'] }): ReactElement {
  const held = increment.status !== 'ok';
  const color = increment.status === 'ok'
    ? tokens.colorSuccess
    : increment.status === 'dialogue'
      ? tokens.textTertiary
      : tokens.colorWarning;
  const toneClass = increment.status === 'fail'
    ? 'dc-rv-issue--hold'
    : increment.status === 'ok'
      ? 'dc-rv-issue--ok'
      : 'dc-rv-issue--hint';
  return (
    <div className="dc-rv-findings">
      <div className={`dc-rv-issue ${toneClass}`}>
        <strong style={{ color }}>{increment.label}</strong>
        {increment.thesis !== '' && <p>{`主观点：${increment.thesis}`}</p>}
        {increment.metricsLine !== '' && (
          <p className="dc-rv-muted">{`指标：${increment.metricsLine}`}</p>
        )}
        {increment.issues.map((issue, index) => (
          <p key={`${issue.rule}-${String(index)}`} className="dc-rv-fix">
            {`${issue.rule}：${issue.impact}${issue.fix !== '' ? `｜改法：${issue.fix}` : ''}`}
          </p>
        ))}
        {held && increment.status === 'none' && (
          <p className="dc-rv-muted">本方案未跑有效增量自检（旧方案或档位关闭）。</p>
        )}
      </div>
    </div>
  );
}

/** 质量门问题单：阻断项、未测项与优化建议使用不同视觉层级。 */
function QualityFindings({ issues }: { issues: PlanCardView['qualityIssues'] }): ReactElement | null {
  if (issues.length === 0) return null;
  return (
    <div className="dc-rv-findings">
      {issues.map((issue, issueIndex) => {
        const untested = issue.id.endsWith('_untested');
        const toneClass = issue.level === 'L2'
          ? 'dc-rv-issue--hint'
          : untested
            ? 'dc-rv-issue--neutral'
            : 'dc-rv-issue--hold';
        const groupLabel = issue.level === 'L2'
          ? '优化建议'
          : untested
            ? '质检未测'
            : '需处理';
        return (
          <div key={`${issue.id}-${String(issueIndex)}`} className={`dc-rv-issue ${toneClass}`}>
            <strong>
              {`${groupLabel}${issue.dimensionLabel !== '' ? ` · ${issue.dimensionLabel}` : ''} · ${issue.rule}`}
            </strong>
            <p>{issue.message}</p>
            {issue.evidence.length > 0 && (
              <p className="dc-rv-muted">{`证据：${issue.evidence.join('；')}`}</p>
            )}
            {issue.fix !== '' && <p className="dc-rv-fix">{`改法：${issue.fix}`}</p>}
          </div>
        );
      })}
    </div>
  );
}

/** 文案体检问题单：只渲染服务端 copy 结论；这些是写稿反馈，不与质量门阻断混色。 */
function CopyFindings({ findings }: { findings: PlanCardView['copyFindings'] }): ReactElement | null {
  if (findings.length === 0) return null;
  return (
    <div className="dc-rv-findings">
      {findings.map((finding, findingIndex) => (
        <div
          key={`${finding.rule}-${finding.where}-${String(findingIndex)}`}
          className="dc-rv-issue dc-rv-issue--hint"
        >
          <strong>{`写稿建议 · ${copyFindingLabel(finding)}`}</strong>
          <p>{finding.message}</p>
          {finding.fix !== '' && <p className="dc-rv-fix">改法：{finding.fix}</p>}
        </div>
      ))}
    </div>
  );
}

/** 可播性预检提示条（规划期纯计算，只提示不阻断出片）。 */
function FeasibilityNotice({ label, detail }: { label: string; detail: string }): ReactElement {
  return (
    <div className="dc-rv-findings">
      <div className="dc-rv-issue dc-rv-issue--hint">
        <strong>可播性预检 · {label}</strong>
        {detail !== '' && <p>{detail}</p>}
        <p className="dc-rv-fix">只提示不阻断：未配音，按字数 3.4 字/秒估算；出片时仍会先自动收短重配。</p>
      </div>
    </div>
  );
}

export function ReviewChecks({
  selectedCount,
  dirtyCount,
  selectedModes,
}: {
  selectedCount: number;
  dirtyCount: number;
  selectedModes: readonly NarrationPlan['narration_mode'][];
}): ReactElement {
  const modeCards = useModeCards();
  const voiceNeeded = selectedModes.some((mode) =>
    modeCards.find((card) => card.mode === mode)?.needs.includes('voice'),
  );

  return (
    <div className="dc-rv-checks">
      <h3>生成前检查</h3>
      <div className="dc-rv-check-list">
        <CheckRow
          tone={selectedCount > 0 ? 'ok' : 'warn'}
          text={selectedCount > 0 ? `已选择 ${String(selectedCount)} 条方案进入生成队列。` : '先在左侧勾选至少一条可生成方案。'}
        />
        <CheckRow
          tone={dirtyCount > 0 ? 'warn' : 'ok'}
          text={dirtyCount > 0
            ? `选中方案中有 ${String(dirtyCount)} 条带服务端文案提示，建议重掷或打开文案确认。`
            : '选中方案当前没有未处理的文案体检提示。'}
        />
        <CheckRow
          tone="neutral"
          text={voiceNeeded
            ? '含旁白模式：提交成片时会使用当前项目音色合成配音。'
            : '当前选择不包含需要克隆音色的旁白模式；纯原片不会产生 TTS 合成。'}
        />
        <CheckRow
          tone="neutral"
          text="提交后进入本剧渲染队列；失败任务可在「成片」页查看原因并重试。"
        />
      </div>
    </div>
  );
}

function CheckRow({ tone, text }: { tone: 'ok' | 'warn' | 'neutral'; text: string }): ReactElement {
  const symbol = tone === 'ok' ? '✓' : tone === 'warn' ? '!' : '·';
  return (
    <div className="dc-rv-check-row">
      <span className={`dc-rv-dot dc-rv-dot-${tone}`}>{symbol}</span>
      <span>{text}</span>
    </div>
  );
}
