/** 阶段·选模式（规格 §6 的 ③）：选模式、定每个模板出几条，发起规划并显示进度。
 *  0.2.9 A/C 批：卡片清单走服务端合并视图（useModeCards，含用户造的变体卡），右上
 *  「管理」改卡名/副标题/显隐/排序、新增/编辑/归档变体；软下架（hidden）的卡不进
 *  网格，历史方案照常渲染。 */
import { useState } from 'react';
import { Alert, Button, Card, Checkbox, Select, Tag } from 'antd';
import { PageSection } from '../../components/layout/PageKit';
import type { ModeCardMeta, ModeRecommendation, NarrationMode, PerformanceHint, PromoTask } from '@dramaclip/protocol';
import { modeLabel, useModeCards } from '../../components/modeMeta';
import { layout, tokens } from '../../styles/theme';
import type { PlanBatch } from './usePlanBatch';
import { ModeManageModal } from './ModeManageModal';
import { StageProgress } from './StageProgress';

/** 与服务端 `_MAX_VARIANTS` 同口径；默认 3 = config 的 narration.variants_per_mode。 */
const K_OPTIONS = [1, 2, 3, 4, 5, 6, 7, 8];

/** 底栏辅助文字（形态/计数/条数）统一的弱化字号。 */
const META_STYLE = {
  fontSize: tokens.text.meta.size,
  lineHeight: tokens.text.meta.leading,
  color: tokens.textTertiary,
} as const;

/** 三种交付物形态（不是运营指标）：投流切片 / 结尾钩子片 / 二创回顾。
 *  名字按「要交什么东西」取，用户一看就知道这条片子拿去干嘛；不设秒数档。
 *  默认单选；多选只走显式的「每种各出一版」，不再默认铺三个可勾芯片。 */
const PROMO_TASK_OPTIONS: readonly { value: PromoTask; label: string; hint: string }[] = [
  { value: 'pull_new', label: '投流切片', hint: '只打一个最强冲突，结尾停在证据' },
  { value: 'follow_next', label: '结尾钩子片', hint: '一集一个证据/身份升级，结尾卡下一集' },
  { value: 'retain', label: '二创回顾', hint: '挑老观众认得的最高光几段，跳因果' },
];

/** 「每种各出一版」的全选形态（顺序与芯片一致）。 */
const ALL_PROMO_TASKS: readonly PromoTask[] = ['pull_new', 'follow_next', 'retain'];

/** 只选了长剧情时底栏的灰字说明：长剧情不接形态轴，换「每条」就是换一段连续三集。 */
const LONG_STORY_ONLY_HINT = '长剧情按连续三集窗口出片，换「每条」就是换几段不同的三集，不按交付形态倍增';

/** 混选了含形态轴的解说模式与长剧情时的豁免说明。 */
const LONG_STORY_EXEMPT_HINT = '长剧情按连续三集窗口出片，不按交付形态倍增';

/** 该模式吃不吃交付形态轴：与服务端 mode_vocab.task_scoped 同源（仅长剧情豁免）。 */
function isTaskScoped(card: ModeCardMeta | undefined): boolean {
  return card?.task_scoped === true;
}

export function ModePicker({
  batch,
  modes,
  k,
  promoTasks,
  llmConfigured = true,
  generateBlocked = false,
  recommendation = null,
  recLoading = false,
  performanceHint = null,
  onReroll,
  onGenerate,
  onToggleMode,
  onSelectAll,
  onKChange,
  onChangePromoTasks,
}: {
  batch: PlanBatch;
  modes: NarrationMode[];
  k: number;
  /** 已选形态：默认单选一种；「每种各出一版」时三种全选。 */
  promoTasks: PromoTask[];
  /** LLM 配置状态：false=确认未配置才转警示；null=读取失败不误导（按已配置展示）。 */
  llmConfigured?: boolean | null;
  /** 取材范围等生成前参数无效时阻断提交，原因显示在对应设置卡上。 */
  generateBlocked?: boolean;
  recommendation?: ModeRecommendation | null;
  recLoading?: boolean;
  /** 本剧历史回流建议（只读）：有足够回流样本才显示；样本不足/读不到不出现。 */
  performanceHint?: PerformanceHint | null;
  /** 生成方案入口：页面先定格规格（模式×条数×形态）再启动（规格供规划队列画骨架）。 */
  onGenerate: (modes: NarrationMode[], k: number, promoTasks: PromoTask[]) => void;
  onReroll?: () => void;
  onToggleMode: (mode: NarrationMode) => void;
  onSelectAll: () => void;
  onKChange: (k: number) => void;
  onChangePromoTasks: (tasks: PromoTask[]) => void;
}): React.ReactElement {
  const [managing, setManaging] = useState(false);
  return (
    <PageSection
      title="选出片模板，出方案"
      extra={
        <Button
          size="small"
          type="text"
          onClick={() => {
            setManaging(true);
          }}
        >
          管理
        </Button>
      }
    >
      <ModeManageModal
        open={managing}
        onClose={() => {
          setManaging(false);
        }}
      />
      {recommendation !== null && recommendation.modes.length > 0 && (
        <RecommendationLine recommendation={recommendation} recLoading={recLoading} onReroll={onReroll} />
      )}
      {performanceHint !== null && performanceHint.sufficient && performanceHint.lines.length > 0 && (
        <div style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceSm, marginBottom: tokens.spaceMd, flexWrap: 'wrap' }}>
          <Tag color="blue" style={{ marginRight: 0 }}>
            本剧历史
          </Tag>
          <span style={{ fontSize: tokens.text.meta.size, lineHeight: tokens.text.meta.leading, color: tokens.textTertiary, minWidth: 0 }}>
            {performanceHint.lines.join(' · ')}
          </span>
        </div>
      )}
      <ModeGrid modes={modes} onToggleMode={onToggleMode} llmConfigured={llmConfigured} />
      <PlanToolbar
        batch={batch}
        modes={modes}
        k={k}
        promoTasks={promoTasks}
        generateBlocked={generateBlocked}
        onSelectAll={onSelectAll}
        onKChange={onKChange}
        onChangePromoTasks={onChangePromoTasks}
        onGenerate={onGenerate}
      />
      {batch.error !== '' && (
        <Alert
          style={{ marginTop: tokens.spaceMd }}
          type="error"
          showIcon
          title={batch.error}
          action={
            <Button
              size="small"
              danger
              onClick={() => {
                onGenerate(modes, k, promoTasks);
              }}
            >
              按当前选择整批重跑
            </Button>
          }
        />
      )}
    </PageSection>
  );
}

/** 推荐理由行：AI 按题材/高光给出的三个模板与各自依据；重掷显式重算并覆盖勾选。 */
function RecommendationLine({
  recommendation,
  recLoading,
  onReroll,
}: {
  recommendation: ModeRecommendation;
  recLoading: boolean;
  onReroll?: () => void;
}): React.ReactElement {
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceSm, marginBottom: tokens.spaceMd, flexWrap: 'wrap' }}>
      <Tag color="gold" style={{ marginRight: 0 }}>
        AI 推荐
      </Tag>
      <span style={{ fontSize: tokens.text.meta.size, lineHeight: tokens.text.meta.leading, color: tokens.textTertiary, minWidth: 0 }}>
        {recommendation.modes
          .map((item) => `${modeLabel(item.mode)}（${item.reason}）`)
          .join(' · ')}
      </span>
      {onReroll !== undefined && (
        <Button size="small" type="text" loading={recLoading} onClick={onReroll}>
          重新推荐
        </Button>
      )}
    </div>
  );
}

function PlanToolbar({
  batch,
  modes,
  k,
  promoTasks,
  generateBlocked,
  onSelectAll,
  onKChange,
  onChangePromoTasks,
  onGenerate,
}: {
  batch: PlanBatch;
  modes: NarrationMode[];
  k: number;
  promoTasks: PromoTask[];
  generateBlocked: boolean;
  onSelectAll: () => void;
  onKChange: (k: number) => void;
  onChangePromoTasks: (tasks: PromoTask[]) => void;
  onGenerate: (modes: NarrationMode[], k: number, promoTasks: PromoTask[]) => void;
}): React.ReactElement {
  const cards = useModeCards();
  const selectable = cards.filter((card) => !card.hidden);
  const cardOf = (mode: NarrationMode): ModeCardMeta | undefined => cards.find((entry) => entry.mode === mode);
  // 长剧情不吃形态轴（只出 k 条），其余模式（含纯原片剪辑）按已选形态数倍增；与服务端同口径。
  const countOf = (mode: NarrationMode): number => (isTaskScoped(cardOf(mode)) ? promoTasks.length : 1) * k;
  const total = modes.reduce((sum, mode) => sum + countOf(mode), 0);
  const scopedModes = modes.filter((mode) => isTaskScoped(cardOf(mode)));
  const hasScoped = scopedModes.length > 0;
  const hasExempt = hasScoped && scopedModes.length < modes.length;
  const multi = promoTasks.length > 1;
  const activeHint = multi
    ? `每种各出一版：同一模板按三种形态各出 ${String(k)} 条，批量更大`
    : (PROMO_TASK_OPTIONS.find((item) => item.value === promoTasks[0])?.hint ?? '');
  const hintLine = hasScoped
    ? [activeHint, hasExempt ? LONG_STORY_EXEMPT_HINT : '']
      .filter((part) => part !== '')
      .join(' · ')
    : '';
  const multiple = modes.length > 1;
  const breakdown = `（${modes.map((mode) => `${cardOf(mode)?.label ?? modeLabel(mode)} ${String(countOf(mode))}`).join(' + ')}）`;
  const firstMode = modes[0];
  const firstCount = firstMode === undefined ? 0 : countOf(firstMode);
  const allSameCount = modes.every((mode) => countOf(mode) === firstCount);
  const countSummary = !multiple
    ? ''
    : allSameCount
      ? `${String(modes.length)} 种模板各 ${String(firstCount)} 条`
      : `${String(modes.length)} 种模板`;
  return (
    <>
      <div
        style={{
          marginTop: tokens.spaceLg,
          borderTop: `1px solid ${tokens.border}`,
          paddingTop: tokens.spaceMd,
          display: 'flex',
          flexDirection: 'column',
          gap: tokens.spaceSm,
        }}
      >
        {/* 第一层：选什么——形态（只对吃形态轴的已选模式有效）+ 已选模式数/全选 */}
        <div style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceSm, flexWrap: 'wrap' }}>
          {modes.length > 0 && (
            <PromoTaskField
              promoTasks={promoTasks}
              scoped={hasScoped}
              planning={batch.planning}
              onChange={onChangePromoTasks}
            />
          )}
          {modes.length === 0 && (
            <span style={{ fontSize: tokens.text.meta.size, lineHeight: tokens.text.meta.leading, color: tokens.colorWarning }}>
              先勾选至少一个模板
            </span>
          )}
          <span style={{ flex: 1 }} />
          <span style={META_STYLE}>
            已选 {String(modes.length)} / {String(selectable.length)} 个模板
          </span>
          <Button
            size="small"
            type="text"
            disabled={batch.planning || modes.length === selectable.length}
            title="勾上全部模板（形态与条数保持当前选择）"
            onClick={onSelectAll}
          >
            全选
          </Button>
        </div>
        {hasScoped && (
          <div style={{ ...META_STYLE, maxWidth: 640 }}>{hintLine}</div>
        )}
        {modes.length > 0 && !hasScoped && (
          <div style={{ ...META_STYLE, maxWidth: 640 }}>{LONG_STORY_ONLY_HINT}</div>
        )}

        {/* 第二层：出多少 & 执行——条数/公式/生成 */}
        <CountAndGenerateBar
          modes={modes}
          k={k}
          batch={batch}
          hasScoped={hasScoped}
          total={total}
          countSummary={countSummary}
          breakdown={breakdown}
          multiple={multiple}
          promoTasks={promoTasks}
          generateBlocked={generateBlocked}
          onKChange={onKChange}
          onGenerate={onGenerate}
        />
      </div>
      {batch.planning && <StageProgress percent={batch.percent} stageText={batch.stageText} />}
    </>
  );
}

/** 底栏第二层：条数/公式与生成按钮（从 PlanToolbar 拆出，控制单函数行数）。 */
function CountAndGenerateBar({
  modes,
  k,
  batch,
  hasScoped,
  total,
  countSummary,
  breakdown,
  multiple,
  promoTasks,
  generateBlocked,
  onKChange,
  onGenerate,
}: {
  modes: NarrationMode[];
  k: number;
  batch: PlanBatch;
  hasScoped: boolean;
  total: number;
  countSummary: string;
  breakdown: string;
  multiple: boolean;
  promoTasks: PromoTask[];
  generateBlocked: boolean;
  onKChange: (k: number) => void;
  onGenerate: (modes: NarrationMode[], k: number, promoTasks: PromoTask[]) => void;
}): React.ReactElement {
  return (
    <div
      style={{
        display: 'flex',
        alignItems: 'center',
        gap: tokens.spaceSm,
        flexWrap: 'wrap',
        borderTop: `1px solid ${tokens.border}`,
        paddingTop: tokens.spaceSm,
      }}
    >
      <span
        style={META_STYLE}
        title={hasScoped ? '每个已选形态各出这么多条' : '长剧情按连续三集窗口出片，每条 = 一段不同的连续三集'}
      >
        {hasScoped ? '每个形态' : '每条'}
      </span>
      <Select
        size="small"
        style={{ width: 92 }}
        disabled={batch.planning}
        value={k}
        onChange={(value: number) => {
          onKChange(value);
        }}
        options={K_OPTIONS.map((n) => ({ value: n, label: `${String(n)} 条` }))}
      />
      <span style={META_STYLE} title={multiple ? `按模板拆开：${breakdown}` : undefined}>
        共 {String(total)} 条
      </span>
      {countSummary !== '' && (
        <span style={META_STYLE} title={multiple ? `按模板拆开：${breakdown}` : undefined}>
          · {countSummary}
        </span>
      )}
      <Button
        style={{ marginLeft: 'auto' }}
        disabled={modes.length === 0 || generateBlocked}
        loading={batch.planning}
        onClick={() => {
          onGenerate(modes, k, promoTasks);
        }}
      >
        {batch.planning ? '规划中…' : '生成方案'}
      </Button>
      {batch.planning && (
        <Button
          onClick={() => {
            void batch.cancel();
          }}
        >
          取消规划
        </Button>
      )}
    </div>
  );
}

/** 交付形态：默认三选一（单选替换），说明常显在底栏下一行；多选只走显式的「每种各出一版」。
 *  只选长剧情（不吃形态轴）时不渲染芯片，由父级给一行灰字说明。 */
function PromoTaskField({
  promoTasks,
  scoped,
  planning,
  onChange,
}: {
  promoTasks: PromoTask[];
  scoped: boolean;
  planning: boolean;
  onChange: (tasks: PromoTask[]) => void;
}): React.ReactElement | null {
  if (!scoped) return null;
  const multi = promoTasks.length > 1;
  return (
    <>
      <span title="只锁形态/素材范围/结尾，不锁时长" style={META_STYLE}>
        形态
      </span>
      {PROMO_TASK_OPTIONS.map((item) => {
        const active = promoTasks.includes(item.value);
        return (
          <Tag.CheckableTag
            key={item.value}
            checked={active}
            onChange={() => {
              if (!planning) onChange([item.value]);
            }}
            style={{
              marginInlineEnd: 0,
              opacity: planning ? 0.5 : 1,
              border: `1px solid ${active ? tokens.colorPrimary : tokens.border}`,
              background: active ? tokens.accentSoft : 'transparent',
              color: active ? tokens.colorPrimary : tokens.textSecondary,
              fontWeight: active ? 600 : 400,
            }}
          >
            <span title={item.hint}>{active ? `✓ ${item.label}` : item.label}</span>
          </Tag.CheckableTag>
        );
      })}
      <Checkbox
        checked={multi}
        disabled={planning}
        onChange={(event) => {
          if (event.target.checked) {
            onChange([...ALL_PROMO_TASKS]);
          } else {
            onChange([promoTasks[0] ?? 'pull_new']);
          }
        }}
      >
        <span style={META_STYLE}>每种各出一版</span>
      </Checkbox>
    </>
  );
}

function ModeGrid({
  modes,
  onToggleMode,
  llmConfigured,
}: {
  modes: NarrationMode[];
  onToggleMode: (mode: NarrationMode) => void;
  llmConfigured: boolean | null;
}): React.ReactElement {
  const selectable = useModeCards().filter((card) => !card.hidden);
  const builtin = selectable.filter((card) => card.template_of === null || card.source === 'builtin');
  const mine = selectable.filter((card) => card.template_of !== null && card.source !== 'builtin');
  const renderGrid = (cards: typeof selectable): React.ReactElement => (
    <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(200px, 1fr))', gap: tokens.spaceMd }}>
      {cards.map((item) => (
        <ModeTile
          key={item.mode}
          label={item.label}
          desc={item.desc}
          templateOf={item.template_of}
          source={item.source}
          needs={item.needs}
          llmConfigured={llmConfigured}
          checked={modes.includes(item.mode)}
          onToggle={() => {
            onToggleMode(item.mode);
          }}
        />
      ))}
    </div>
  );
  return (
    <div style={{ display: 'grid', gap: tokens.spaceSm }}>
      <span style={{ ...META_STYLE, fontWeight: 600 }}>内置模板</span>
      {renderGrid(builtin)}
      {mine.length > 0 && (
        <>
          <span style={{ ...META_STYLE, fontWeight: 600, marginTop: tokens.spaceSm }}>我的模板</span>
          {renderGrid(mine)}
        </>
      )}
    </div>
  );
}

function ModeTile({
  label,
  desc,
  templateOf,
  source,
  needs,
  llmConfigured,
  checked,
  onToggle,
}: {
  label: string;
  desc: string;
  /** 模板卡的基础模式；内置身份模板为 null。 */
  templateOf: string | null;
  source?: 'builtin' | 'user';
  needs: readonly ('copy' | 'voice')[];
  llmConfigured: boolean | null;
  checked: boolean;
  onToggle: () => void;
}): React.ReactElement {
  // 变体卡的副标题前缀「基于：X」：一眼看出它沿用的是哪个模板，用户起的名不必自带这层信息
  const subline = templateOf === null ? desc : `基于：${modeLabel(templateOf)}${desc === '' ? '' : ` · ${desc}`}`;
  return (
    <Card
      size="small"
      hoverable
      role="button"
      tabIndex={0}
      onClick={onToggle}
      onKeyDown={(event) => {
        if (event.key === 'Enter' || event.key === ' ') {
          onToggle();
        }
      }}
      style={{
        borderColor: checked ? tokens.colorPrimary : tokens.border,
        background: checked ? tokens.accentSoft : undefined,
      }}
    >
      <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceSm }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceSm }}>
          <strong style={{ color: tokens.textPrimary, fontSize: tokens.text.body.size, lineHeight: tokens.text.body.leading }}>{label}</strong>
          {templateOf !== null && (
            <Tag
              color={source === 'user' ? 'purple' : 'default'}
              style={{ marginRight: 0 }}
              title="出片模板：沿用基础模式的编排与出片流程，只改「每个槽写什么」与「按什么出片参数」"
            >
              {source === 'user' ? '我的模板' : '内置模板'}
            </Tag>
          )}
          {checked && (
            <Tag color="blue" style={{ marginRight: 0 }}>
              已选
            </Tag>
          )}
        </div>
        <span style={{ fontSize: tokens.text.meta.size, lineHeight: tokens.text.meta.leading, color: tokens.textTertiary }}>{subline}</span>
        <span style={{ display: 'flex', gap: tokens.spaceSm, marginTop: 'auto' }}>
          {needs.includes('copy') ? (
            llmConfigured === false ? (
              <NeedBadge text="含 AI 文案 · 需先配置文案 LLM" warn />
            ) : (
              <NeedBadge text="含 AI 文案" />
            )
          ) : (
            <NeedBadge text="无需文案" muted />
          )}
          {needs.includes('voice') ? <NeedBadge text="含 AI 配音" /> : <NeedBadge text="原声" muted />}
        </span>
      </div>
    </Card>
  );
}

function NeedBadge({
  text,
  muted = false,
  warn = false,
}: {
  text: string;
  muted?: boolean;
  warn?: boolean;
}): React.ReactElement {
  return (
    <span
      style={{
        fontSize: tokens.text.badge.size,
        lineHeight: tokens.text.badge.leading,
        padding: `${String(layout.chip.paddingBlock)}px ${layout.chip.paddingInline}`,
        borderRadius: tokens.radiusChip,
        color: warn
          ? tokens.colorWarning
          : muted
            ? tokens.textTertiary
            : tokens.colorSuccess,
        border: `1px solid ${tokens.border}`,
        background: muted ? 'transparent' : tokens.successSoft,
      }}
    >
      {text}
    </span>
  );
}