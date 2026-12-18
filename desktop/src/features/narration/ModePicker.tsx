/** 阶段·选模式（规格 §6 的 ③）：选模式、定每个模式出几条，发起规划并显示进度。
 *  0.2.9 A/C 批：卡片清单走服务端合并视图（useModeCards，含用户造的变体卡），右上
 *  「管理」改卡名/副标题/显隐/排序、新增/编辑/归档变体；软下架（hidden）的卡不进
 *  网格，历史方案照常渲染。 */
import { useState } from 'react';
import { Alert, Button, Card, Select, Tag } from 'antd';
import { PageSection } from '../../components/layout/PageKit';
import type { ModeRecommendation, NarrationMode, PromoTask } from '@dramaclip/protocol';
import { modeLabel, useModeCards } from '../../components/modeMeta';
import { layout, tokens } from '../../styles/theme';
import type { PlanBatch } from './usePlanBatch';
import { ModeManageModal } from './ModeManageModal';
import { StageProgress } from './StageProgress';

/** 与服务端 `_MAX_VARIANTS` 同口径；默认 3 = config 的 narration.variants_per_mode。 */
const K_OPTIONS = [1, 2, 3, 4, 5, 6, 7, 8];

/** 三种交付物形态（不是运营指标）：投流切片 / 结尾钩子片 / 二创回顾。
 *  名字按「要交什么东西」取，用户一看就知道这条片子拿去干嘛；不设秒数档。 */
const PROMO_TASK_OPTIONS: readonly { value: PromoTask; label: string; hint: string }[] = [
  { value: 'pull_new', label: '投流切片', hint: '只打一个最强冲突，结尾停在证据' },
  { value: 'follow_next', label: '结尾钩子片', hint: '一集一个证据/身份升级，结尾卡下一集' },
  { value: 'retain', label: '二创回顾', hint: '挑老观众认得的最高光几段，跳因果' },
];

export function ModePicker({
  batch,
  modes,
  k,
  promoTasks,
  llmConfigured = true,
  generateBlocked = false,
  recommendation = null,
  recLoading = false,
  onReroll,
  onGenerate,
  onToggleMode,
  onSelectAll,
  onKChange,
  onTogglePromoTask,
}: {
  batch: PlanBatch;
  modes: NarrationMode[];
  k: number;
  /** 已选形态，可多选：每种形态各出 k 条（2 种形态 = 每模式 2 条）。 */
  promoTasks: PromoTask[];
  /** LLM 配置状态：false=确认未配置才转警示；null=读取失败不误导（按已配置展示）。 */
  llmConfigured?: boolean | null;
  /** 取材范围等生成前参数无效时阻断提交，原因显示在对应设置卡上。 */
  generateBlocked?: boolean;
  recommendation?: ModeRecommendation | null;
  recLoading?: boolean;
  /** 生成方案入口：页面先定格规格（模式×条数×形态）再启动（规格供规划队列画骨架）。 */
  onGenerate: (modes: NarrationMode[], k: number, promoTasks: PromoTask[]) => void;
  onReroll?: () => void;
  onToggleMode: (mode: NarrationMode) => void;
  onSelectAll: () => void;
  onKChange: (k: number) => void;
  onTogglePromoTask: (task: PromoTask) => void;
}) {
  const [managing, setManaging] = useState(false);
  return (
    <PageSection
      title="选预设，出方案"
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
      <ModeGrid modes={modes} onToggleMode={onToggleMode} llmConfigured={llmConfigured} />
      <PlanToolbar
        batch={batch}
        modes={modes}
        k={k}
        promoTasks={promoTasks}
        generateBlocked={generateBlocked}
        onSelectAll={onSelectAll}
        onKChange={onKChange}
        onTogglePromoTask={onTogglePromoTask}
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

/** 推荐理由行：AI 按题材/高光给出的三个模式与各自依据；重掷显式重算并覆盖勾选。 */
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
  onTogglePromoTask,
  onGenerate,
}: {
  batch: PlanBatch;
  modes: NarrationMode[];
  k: number;
  promoTasks: PromoTask[];
  generateBlocked: boolean;
  onSelectAll: () => void;
  onKChange: (k: number) => void;
  onTogglePromoTask: (task: PromoTask) => void;
  onGenerate: (modes: NarrationMode[], k: number, promoTasks: PromoTask[]) => void;
}) {
  const cards = useModeCards();
  const selectable = cards.filter((card) => !card.hidden);
  const metaStyle = {
    fontSize: tokens.text.meta.size,
    lineHeight: tokens.text.meta.leading,
    color: tokens.textTertiary,
  } as const;
  // 纯剪辑/字幕流没有旁白，形态对它不生效（只出 k 条）：总数与服务端 task_axis_of 同口径
  const total = modes.reduce((sum, mode) => {
    const item = cards.find((entry) => entry.mode === mode);
    const scoped = item !== undefined && item.task_scoped && item.needs.includes('copy');
    return sum + (scoped ? promoTasks.length : 1) * k;
  }, 0);
  return (
    <>
      <div style={{ display: 'flex', alignItems: 'center', marginTop: tokens.spaceLg, gap: tokens.spaceSm, flexWrap: 'wrap' }}>
        {/* 形态收进底栏：和「出几条」同属生成前的规格，不再和模式网格争视觉权重。
            三种形态做成可见芯片（不是下拉）：多选看着就成立，点一下即知选了哪几个。 */}
        <span title="只锁形态/素材范围/结尾，不锁时长" style={metaStyle}>
          形态
        </span>
        {PROMO_TASK_OPTIONS.map((item) => {
          const active = promoTasks.includes(item.value);
          return (
            <Tag.CheckableTag
              key={item.value}
              checked={active}
              onChange={() => {
                if (!batch.planning) onTogglePromoTask(item.value);
              }}
              style={{
                marginInlineEnd: 0,
                opacity: batch.planning ? 0.5 : 1,
                border: `1px solid ${active ? tokens.colorPrimary : tokens.border}`,
                background: active ? tokens.accentSoft : 'transparent',
                color: active ? tokens.colorPrimary : tokens.textSecondary,
                fontWeight: active ? 600 : 400,
              }}
            >
              {/* 口径解释挂在 chip 上（悬停可读），底栏不铺第三行说明 */}
              <span title={item.hint}>{active ? `✓ ${item.label}` : item.label}</span>
            </Tag.CheckableTag>          );
        })}
        <span style={{ ...metaStyle, marginLeft: tokens.spaceMd }}>
          已选 {String(modes.length)} / {String(selectable.length)} 个模式
        </span>
        {modes.length === 0 && (
          <span style={{ fontSize: tokens.text.meta.size, lineHeight: tokens.text.meta.leading, color: tokens.colorWarning }}>
            先勾选至少一个模式
          </span>
        )}
        <Button
          size="small"
          disabled={
            batch.planning
            || (modes.length === selectable.length && promoTasks.length === PROMO_TASK_OPTIONS.length)
          }
          title="勾上全部模式与三种形态"
          onClick={onSelectAll}
        >
          全选
        </Button>
        <span style={{ ...metaStyle, marginLeft: tokens.spaceSm }} title="每个已选形态各出这么多条">
          每个形态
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
        <span style={metaStyle}>共 {String(total)} 条</span>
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
      {batch.planning && <StageProgress percent={batch.percent} stageText={batch.stageText} />}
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
}) {
  const selectable = useModeCards().filter((card) => !card.hidden);
  return (
    <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(200px, 1fr))', gap: tokens.spaceMd }}>
      {selectable.map((item) => (
        <ModeTile
          key={item.mode}
          label={item.label}
          desc={item.desc}
          templateOf={item.template_of}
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
}

function ModeTile({
  label,
  desc,
  templateOf,
  needs,
  llmConfigured,
  checked,
  onToggle,
}: {
  label: string;
  desc: string;
  /** 变体卡的基础模式；内置卡为 null。 */
  templateOf: string | null;
  needs: readonly ('copy' | 'voice')[];
  llmConfigured: boolean | null;
  checked: boolean;
  onToggle: () => void;
}) {
  // 变体卡的副标题前缀「基于：X」：一眼看出它沿用的是哪个模式，用户起的名不必自带这层信息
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
            <Tag color="purple" style={{ marginRight: 0 }} title="出片预设：沿用基础模式的编排与出片流程，只改「每个槽写什么」与「按什么出片参数」">
              出片预设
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
