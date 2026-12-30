/** 只读方案卡（规格 §4.3 四要素 + 重叠率）：用户不挑角度，只判断「K 条是不是 K 个卖点」。
 *  挑方案列表与规划队列共用——队列里完成的行就是这张卡的实时形态。
 *  另带排期预估（时间轴画面窗之和）与文案全文查看（旁白逐段拼读）。 */
import { Button, Card, Checkbox, Modal, Tag, Tooltip } from 'antd';
import { SoundOutlined } from '@ant-design/icons';
import { useEffect, useMemo, useRef, useState, type CSSProperties, type ReactElement } from 'react';
import type { AsrSegment, EpisodeAnalysisResult, NarrationPlan } from '@dramaclip/protocol';
import { analysisApi, mediaUrl, narrationApi } from '../../services/client';
import { CardActionButton } from '../../components/CardActionButton';
import { copyRowsOf } from './copyRows';
import { modeLabel } from '../../components/modeMeta';
import { tokens } from '../../styles/theme';
import { planCardView, copyFindingLabel, type PlanCardView } from './planCards';
import { narrationTextsOf, timelineOf } from './planDataSafe';

/** 成片时长预估（秒）：有旁白按 字数/3.4（与服务端 pace.estimate_duration 同一口径，
 *  回填后段长=实测音频≈此数；旧值 4.2 是行业常识，比 IndexTTS 实测快 ~20%，
 *  会让审查页系统性低估时长）。纯原片没有旁白，画面窗即成片。 */
const CHARS_PER_SECOND = 3.4;

export function estimatedDurationS(plan: NarrationPlan): number {
  const texts = narrationTextsOf(plan.plan_data);
  if (texts.length === 0) {
    return timelineOf(plan.plan_data).reduce((sum, seg) => sum + (seg.end - seg.start), 0);
  }
  return texts.reduce((sum, item) => sum + item.text.length, 0) / CHARS_PER_SECOND;
}

export function formatDuration(seconds: number): string {
  const total = Math.round(seconds);
  const minutes = Math.floor(total / 60);
  const rest = total % 60;
  if (minutes === 0) return `${String(rest)} 秒`;
  if (rest === 0) return `${String(minutes)} 分钟`;
  return `${String(minutes)} 分 ${String(rest)} 秒`;
}

/** 源集封面与集号（音画同步·降级态）：方案卡给出「取材第几集」的画面参考。 */
interface SourceEpisode {
  cover: string | null;
  number: number;
}

/** 紧凑密度下理由/关系证据移到中栏详情，左栏只留钩子与体检结论；
 *  规划队列等非 compact 复用方仍在卡内展示。 */
function PlanCardTextLines({ card, compact }: { card: PlanCardView; compact: boolean }): ReactElement {
  return (
    <>
      {card.hook !== '' && (
        <span style={clampLine(tokens.text.body.size, tokens.text.body.leading, tokens.textPrimary)} title={card.hook}>
          {card.hook}
        </span>
      )}
      {!compact && card.reason !== '' && (
        <span style={clampLine(tokens.text.body.size, tokens.text.body.leading, tokens.textSecondary)} title={card.reason}>
          {card.reason}
        </span>
      )}
      {!compact && card.assets !== '' && (
        <span style={clampLine(tokens.text.meta.size, tokens.text.meta.leading, tokens.textSecondary)} title={card.assets}>
          {card.assets}
        </span>
      )}
      {!compact && card.storyline !== '' && (
        <span style={clampLine(tokens.text.meta.size, tokens.text.meta.leading, tokens.textSecondary)} title={card.storyline}>
          {card.storyline}
        </span>
      )}
    </>
  );
}

function PlanCardFlags({ card }: { card: PlanCardView }): ReactElement {
  return (
    <>
      {card.gate !== '' && (
        <span style={clampLine(tokens.text.meta.size, tokens.text.meta.leading, tokens.colorWarning)} title={card.gate}>
          {card.gate}
        </span>
      )}
      {card.advisories.length > 0 && (
        <span
          style={clampLine(tokens.text.meta.size, tokens.text.meta.leading, tokens.colorWarning)}
          title={`提醒（不影响出片，可在审查中优化）：\n${card.advisories
            .map((item) => `· ${item}`)
            .join('\n')}`}
        >
          {card.advisories[0] ?? ''}
          {card.advisories.length > 1 ? ` 等 ${String(card.advisories.length)} 项` : ''}
        </span>
      )}
      {card.feasibilityLabel !== '' && (
        <span
          style={clampLine(tokens.text.meta.size, tokens.text.meta.leading, tokens.colorWarning)}
          title={`可播性预检（未配音，按字数 3.4 字/秒估算；只提示不阻断）：\n${card.feasibilityDetail}`}
        >
          可播性 · {card.feasibilityLabel}
        </span>
      )}
      <QualityCheckLine card={card} />
      <IncrementLine card={card} />
      <CopyCheckLine card={card} />
      <EvidenceWarningLine warnings={card.evidenceWarnings} />
    </>
  );
}

export function PlanCard({
  plan,
  checked,
  recommended,
  onToggle,
  episodeCovers = {},
  onReroll,
  onFocus,
  active = false,
  rerolling = false,
  compact = false,
}: {
  plan: NarrationPlan;
  checked: boolean;
  recommended: boolean;
  onToggle: () => void;
  episodeCovers?: Record<string, SourceEpisode>;
  /** 重掷此条（规格 §1.3 补救入口）：提供才显示按钮——详情页等只读场合不传。 */
  onReroll?: () => void;
  /** 点击卡片主体或标题时聚焦到详情栏；不承担勾选动作。 */
  onFocus?: () => void;
  /** 是否为中栏当前展示的方案；与勾选态分开表达。 */
  active?: boolean;
  rerolling?: boolean;
  /** 审查左栏的紧凑密度：更小内边距与行距；信息行不删（删行会丢服务端结论）。 */
  compact?: boolean;
}) {
  const card = planCardView(plan);
  const focusable = onFocus !== undefined;
  // 取材集如实展示全集分布（真机误读修正）；封面缩略图已移除——业主裁决：
  // 单张首集画面+集号角标传达不了取材范围，反而误导（2026-10-20）
  const materialNumbers = plan.episode_ids
    .map((id) => episodeCovers[id]?.number)
    .filter((n): n is number => typeof n === 'number')
    .sort((a, b) => a - b);
  const materialsLabel =
    materialNumbers.length === 0
      ? card.episodes
      : materialNumbers.length <= 3
        ? `取材 第${materialNumbers.map(String).join('/')}集`
        : `取材 ${String(materialNumbers.length)} 集`;
  return (
    <Card
      size="small"
      hoverable={focusable}
      onClick={() => {
        onFocus?.();
      }}
      // Card 根节点不要设 display:flex：antd 的 `.ant-card-body` 会变成 flex item，
      // 默认 min-width:auto 不允许收缩到内容最小宽度，卡内的单行截断文本（nowrap）
      // 就会把 body 撑得比卡片还宽，文字直接压到相邻的卡上（1696×1058 实机复现）。
      styles={{
        body: {
          minWidth: 0,
          ...(compact ? { padding: '8px 10px' } : null),
        },
      }}
      style={{
        borderColor: checked
          ? tokens.colorPrimary
          : card.grade === 'blocked'
            ? tokens.colorError
            : card.grade === 'quality'
              ? tokens.colorWarning
              : tokens.border,
        background: checked ? tokens.accentSoft : undefined,
        opacity: card.pickable ? 1 : card.forceable ? 0.82 : 0.55,
        cursor: focusable ? 'pointer' : 'default',
        outline: active ? `1px solid ${tokens.colorPrimary}` : undefined,
        outlineOffset: -1,
      }}
    >
      <div
        style={{
          display: 'flex',
          flexDirection: 'column',
          gap: compact ? 5 : tokens.spaceSm,
          minHeight: compact ? 0 : 130,
          flex: 1,
          minWidth: 0,
        }}
      >
        <CardHeader
          card={card}
          recommended={recommended}
          checked={checked}
          planLabel={card.angle || modeLabel(card.mode)}
          onReroll={onReroll}
          rerolling={rerolling}
          onToggle={onToggle}
          onFocus={onFocus}
        />
        <PlanCardTextLines card={card} compact={compact} />
        <PlanCardFlags card={card} />
        <CardFooter card={card} plan={plan} materialsLabel={materialsLabel} />
      </div>
    </Card>
  );
}

/** 有效增量一行：通过/待加强/未检测；指标与建议放 title。 */
function IncrementLine({ card }: { card: PlanCardView }): ReactElement {
  const inc = card.increment;
  const color = inc.status === 'ok'
    ? tokens.colorSuccess
    : inc.status === 'none' || inc.status === 'untested' || inc.status === 'dialogue'
      ? tokens.textTertiary
      : tokens.colorWarning;
  const detail = [
    inc.thesis !== '' ? `主观点：${inc.thesis}` : '',
    inc.metricsLine,
    ...inc.issues.map((item) => `${item.rule}：${item.impact}${item.fix !== '' ? `｜改法：${item.fix}` : ''}`),
  ].filter((line) => line !== '').join('\n\nn');
  return (
    <span style={clampLine(tokens.text.meta.size, tokens.text.meta.leading, color)} title={detail}>
      {inc.label}
    </span>
  );
}

/** 质量门一行：说明未达标/未测与具体维度问题；完整证据与改法进 title 或详情栏。 */
function QualityCheckLine({ card }: { card: PlanCardView }): ReactElement | null {
  if (card.qualityIssues.length === 0 && card.qualityLabel === '') return null;
  const l1 = card.qualityIssues.filter((issue) => issue.level === 'L1');
  const detail = card.qualityIssues
    .map((issue) => {
      const head = `${issue.level === 'L1' ? '质量门' : '建议'}${issue.dimensionLabel !== '' ? ` · ${issue.dimensionLabel}` : ''}：${issue.rule}`;
      const evidence = issue.evidence.length > 0 ? `｜证据：${issue.evidence.join('；')}` : '';
      return `${head}——${issue.message}${issue.fix !== '' ? `｜改法：${issue.fix}` : ''}${evidence}`;
    })
    .join('\n');
  const label = card.qualityLabel || `质量建议 ${String(card.qualityIssues.length)} 项`;
  const text = l1.length > 0
    ? `${label} · ${l1.slice(0, 2).map((issue) => issue.rule).join(' / ')}${l1.length > 2 ? ` 等 ${String(l1.length)} 项` : ''}`
    : `${label}（仅建议）`;
  return (
    <span
      style={clampLine(tokens.text.meta.size, tokens.text.meta.leading, tokens.colorWarning)}
      title={`质量门（五维）：\n${detail}`}
    >
      {text}
    </span>
  );
}

/** 文案体检一行：只渲染服务端结论（copy_audit.review_plan_copy 的 defects）。
 *  前端不再自带判据——旧库行由服务端读时补算，界面不猜。 */
function CopyCheckLine({ card }: { card: PlanCardView }): ReactElement {
  if (card.copyFindings.length > 0) {
    const labels = card.copyFindings.slice(0, 2).map(copyFindingLabel);
    const rest = card.copyFindings.length - labels.length;
    const detail = card.copyFindings
      .map((f) => `${copyFindingLabel(f)}：${f.message}${f.fix !== '' ? `｜改法：${f.fix}` : ''}`)
      .join('\n');
    return (
      <span
        style={clampLine(tokens.text.meta.size, tokens.text.meta.leading, tokens.colorWarning)}
        title={`文案体检（服务端审查）：\n${detail}`}
      >
        文案体检 · {labels.join(' · ')}
        {rest > 0 ? ` · 另 ${String(rest)} 处` : ''}
      </span>
    );
  }
  return (
    <span style={clampLine(tokens.text.meta.size, tokens.text.meta.leading, tokens.textSecondary)}>
      文案体检通过
    </span>
  );
}

/** 证据待核一行：仅 warn 证据档产生。问题引文已在服务端移出证据，这里只提示人工核对，
 *  不阻断出片；完整原因挂 title。与文案体检分开，避免被当成文案缺陷计数。 */
function EvidenceWarningLine({
  warnings,
}: {
  warnings: readonly string[];
}): ReactElement | null {
  if (warnings.length === 0) return null;
  const detail = warnings.map((item) => `· ${item}`).join('\n');
  return (
    <span
      style={clampLine(tokens.text.meta.size, tokens.text.meta.leading, tokens.colorWarning)}
      title={`证据待核（选题期未能逐句接地，已移出证据）：\n${detail}`}
    >
      证据待核 · {warnings.length} 条（悬停查看）
    </span>
  );
}

/** 卡头：角度标签 + 模式名 + 推荐/已选/不可出片徽章。 */function CardHeader({
  card,
  recommended,
  checked,
  planLabel,
  onReroll,
  rerolling,
  onToggle,
  onFocus,
}: {
  card: PlanCardView;
  recommended: boolean;
  checked: boolean;
  planLabel: string;
  onReroll?: () => void;
  rerolling?: boolean;
  onToggle: () => void;
  onFocus?: () => void;
}): ReactElement {
  const title = (
    <strong style={{ color: tokens.textPrimary, fontSize: tokens.text.body.size, lineHeight: tokens.text.body.leading }}>
      {modeLabel(card.mode)}
    </strong>
  );
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceSm, flexWrap: 'wrap' }}>
      <span onClick={(event) => { event.stopPropagation(); }}>
        <Checkbox
          checked={checked}
          disabled={!card.pickable}
          onChange={(event) => {
            event.stopPropagation();
            onToggle();
          }}
          aria-label={`${checked ? '取消选择' : '选择'}方案：${planLabel}`}
        />
      </span>
      {card.angle !== '' && (
        <Tag color="gold" style={{ marginRight: 0 }}>
          {card.angle}
        </Tag>
      )}
      {card.task !== '' && (
        <Tag color="blue" style={{ marginRight: 0 }}>
          {card.task}
        </Tag>
      )}
      {card.arc !== '' && (
        <Tag color="purple" style={{ marginRight: 0 }}>
          {card.arc}
        </Tag>
      )}
      {onFocus !== undefined ? (
        <CardActionButton
          ariaLabel={`在右侧详情栏展示：${planLabel}`}
          onClick={onFocus}
          style={{ display: 'inline-flex' }}
        >
          {title}
        </CardActionButton>
      ) : title}
      <CardBadges
        recommended={recommended}
        checked={checked}
        pickable={card.pickable}
        forceable={card.forceable}
        qualityLabel={card.qualityLabel}
      />
      {onReroll !== undefined && (
        <Button size="small" loading={rerolling === true} onClick={(e) => { e.stopPropagation(); onReroll(); }}>
          重掷
        </Button>
      )}
    </div>
  );
}

/** 卡脚（压底）：取材/时长预估/重叠率/丢弃数 + 文案全文入口；模式名只在卡头出现一次。 */
function CardFooter({
  card,
  plan,
  materialsLabel,
}: {
  card: PlanCardView;
  plan: NarrationPlan;
  materialsLabel: string;
}): ReactElement {
  return (
    <span
      style={{
        display: 'flex',
        flexWrap: 'wrap',
        alignItems: 'center',
        columnGap: tokens.spaceMd,
        rowGap: tokens.spaceXs,
        marginTop: 'auto',
        fontSize: tokens.text.badge.size,
        lineHeight: tokens.text.badge.leading,
        color: tokens.textTertiary,
      }}
    >
      <span>{materialsLabel}</span>
      <span>预计 {formatDuration(estimatedDurationS(plan))}</span>
      <span>{card.overlap}</span>
      {card.dropped !== '' && <span style={{ color: tokens.colorWarning }}>{card.dropped}</span>}
      <PlanCopyButton plan={plan} />
    </span>
  );
}

/** 单行截断的卡面文本：完整内容留在 title，卡片不因为一句长理由被撑高。 */
function clampLine(
  fontSize: CSSProperties['fontSize'],
  lineHeight: CSSProperties['lineHeight'],
  color: CSSProperties['color'],
): CSSProperties {
  return {
    display: 'block',
    maxWidth: '100%',
    minWidth: 0,
    fontSize,
    lineHeight,
    color,
    whiteSpace: 'nowrap',
    overflow: 'hidden',
    textOverflow: 'ellipsis',
  };
}

/** 文案全文查看：旁白逐段拼读（段 id 只给运维对账用，正文不打扰阅读）。 */
export function PlanCopyButton({ plan }: { plan: NarrationPlan }): ReactElement {
  const [open, setOpen] = useState(false);
  return (
    <>
      <Button
        size="small"
        type="text"
        style={{ marginLeft: 'auto', padding: 0 }}
        onClick={(event) => {
          event.stopPropagation();
          setOpen(true);
        }}
      >
        文案
      </Button>
      <PlanCopyModal plan={plan} open={open} onClose={() => { setOpen(false); }} />
    </>
  );
}

function clockOf(t: number): string {
  const minutes = Math.floor(t / 60);
  const seconds = t - minutes * 60;
  return minutes > 0 ? `${String(minutes)}分${seconds.toFixed(1)}秒` : `${seconds.toFixed(1)}秒`;
}

function PlanCopyModal({ plan, open, onClose }: { plan: NarrationPlan; open: boolean; onClose: () => void }): ReactElement {
  const [episodes, setEpisodes] = useState<readonly EpisodeAnalysisResult[]>([]);
  const [asrSegments, setAsrSegments] = useState<Readonly<Record<string, AsrSegment[]>>>({});
  // 本方案涉及的集：弹窗只要这些集的台词。分析页早已按集分拆，弹窗没理由再走
  // analysis.results 把全剧 ASR + 画面轨一次拖回来（16MB 传输上限事故的最后
  // 一个残留入口，2026-12-09 审查 §4-P1-5）。
  const wantedIds = useMemo(
    () => [...new Set(timelineOf(plan.plan_data).map((segment) => segment.episode_id))],
    [plan.plan_data],
  );
  useEffect(() => {
    if (!open) {
      return;
    }
    let alive = true;
    analysisApi
      .episodes(plan.project_id)
      .then((summary) => {
        if (!alive) {
          return;
        }
        setEpisodes(summary.episodes);
        const known = new Set(summary.episodes.map((episode) => episode.episode_id));
        const targets = wantedIds.filter((id) => known.has(id));
        return Promise.all(
          targets.map((id) =>
            analysisApi
              .episodeDetail(id)
              .then((detail) => [id, detail.asr_segments] as const)
              // 单集详情拉不到就退该集纯旁白视图，不挡整个弹窗
              .catch(() => [id, [] as AsrSegment[]] as const),
          ),
        ).then((pairs) => {
          if (alive) {
            setAsrSegments(Object.fromEntries(pairs));
          }
        });
      })
      .catch(() => {
        /* 摘要都取不到就退化为纯旁白视图（旧行为），弹窗不该因此报错 */
      });
    return () => {
      alive = false;
    };
  }, [open, plan.project_id, wantedIds]);

  const rows = copyRowsOf(plan.plan_data, episodes, asrSegments);

  return (
    <Modal
      title="完整文案"
      open={open}
      onCancel={onClose}
      footer={null}
      width={680}
      styles={{ body: { maxHeight: '60vh', overflow: 'auto' } }}
    >
      <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceMd }}>
        <span style={{ color: tokens.textTertiary, fontSize: tokens.text.badge.size }}>
          旁白行可点「草稿音」即时试听（快引擎出声，只判文案与断句）；出片仍走克隆音色。
        </span>
        {rows.map((row, index) => (
          <div key={index}>
            <div style={{ marginBottom: tokens.spaceXs, display: 'flex', gap: tokens.spaceSm, alignItems: 'center' }}>
              <Tag color={row.kind === 'original' ? 'gold' : 'blue'}>
                {row.kind === 'original' ? '原声' : '旁白'}
              </Tag>
              {row.episodeNumber !== null && (
                <span style={{ color: tokens.textSecondary, fontSize: tokens.text.badge.size }}>
                  第{row.episodeNumber}集 {clockOf(row.start)}-{clockOf(row.end)}
                </span>
              )}
              {row.kind === 'narration' && row.narrationId !== undefined && (
                <DraftPlayButton planId={plan.id} narrationId={row.narrationId} />
              )}
            </div>
            <div
              style={{
                whiteSpace: 'pre-wrap',
                wordBreak: 'break-all',
                fontSize: tokens.text.body.size,
                lineHeight: tokens.text.body.leading,
                color: row.kind === 'original' ? tokens.textSecondary : tokens.textPrimary,
              }}
            >
              {row.text}
            </div>
          </div>
        ))}
      </div>
    </Modal>
  );
}

/** 草稿音试听：快引擎（edge / audio.cpp 预置音色）即时出声，只回答「这句读着顺不顺、断句对不对」。
 *  音色不是克隆音、出片仍走 tts.engine，所以按钮写「草稿音」而不写「试听成片」——
 *  失败原因（模型缺、引擎不可用）原样摆在提示里，不换个引擎糊过去。 */
function DraftPlayButton({
  planId,
  narrationId,
}: {
  planId: string;
  narrationId: string;
}): ReactElement {
  const [busy, setBusy] = useState(false);
  const [engine, setEngine] = useState<string | null>(null);
  const [failed, setFailed] = useState<string | undefined>(undefined);
  const playing = useRef<HTMLAudioElement | null>(null);
  useEffect(() => {
    return () => {
      playing.current?.pause();
    };
  }, []);
  const start = (event: { stopPropagation: () => void }): void => {
    event.stopPropagation();
    setBusy(true);
    setFailed(undefined);
    narrationApi
      .draftAudio(planId, [narrationId])
      .then(
        (result) => {
          const item = result.items[0];
          if (item === undefined) {
            setFailed('这段还没有草稿音');
            return;
          }
          setEngine(result.engine);
          playing.current?.pause(); // 两句叠着放就成了杂音，听不出断句
          const element = new Audio(mediaUrl(item.path));
          playing.current = element;
          void Promise.resolve(element.play()).catch(() => undefined);
        },
        (error: unknown) => {
          setFailed(error instanceof Error ? error.message : '草稿音失败');
        },
      )
      .finally(() => {
        setBusy(false);
      });
  };
  const hint =
    failed ?? (engine === null ? '快引擎即时出声，不是成片音' : `草稿音引擎：${engine}（不是成片音）`);
  return (
    <Tooltip title={hint}>
      <Button
        size="small"
        type="text"
        icon={<SoundOutlined />}
        loading={busy}
        onClick={start}
        style={{ padding: 0, height: 'auto', color: failed === undefined ? tokens.textTertiary : tokens.colorError }}
      >
        草稿音
      </Button>
    </Tooltip>
  );
}

function CardBadges({
  recommended,
  checked,
  pickable,
  forceable,
  qualityLabel,
}: {
  recommended: boolean;
  checked: boolean;
  pickable: boolean;
  forceable: boolean;
  qualityLabel: string;
}): ReactElement {
  return (
    <span style={{ display: 'inline-flex', alignItems: 'center', gap: tokens.spaceSm, marginLeft: 'auto' }}>
      {recommended && (
        <Tag color="gold" style={{ marginRight: 0 }}>
          推荐
        </Tag>
      )}
      {checked && (
        <Tag color="blue" style={{ marginLeft: 'auto', marginRight: 0 }}>
          已选
        </Tag>
      )}
      {qualityLabel !== '' && (
        <Tag color="warning" style={{ marginRight: 0 }}>
          {qualityLabel}
        </Tag>
      )}
      {!pickable && !forceable && (
        <Tag color="warning" style={{ marginRight: 0 }}>
          不能出片
        </Tag>
      )}
    </span>
  );
}
