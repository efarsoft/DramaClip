/** 阶段·选模式（规格 §6 的 ③）：选模式、定每个模式出几条，发起规划并显示进度。 */
import { Alert, Button, Card, Select, Tag } from 'antd';
import { PageSection } from '../../components/layout/PageKit';
import type { ModeRecommendation, NarrationMode, PromoTask } from '@dramaclip/protocol';
import { MODE_INFO, modeLabel } from '../../components/modeMeta';
import { layout, tokens } from '../../styles/theme';
import type { PlanBatch } from './usePlanBatch';
import { StageProgress } from './StageProgress';

/** 与服务端 `_MAX_VARIANTS` 同口径；默认 3 = config 的 narration.variants_per_mode。 */
const K_OPTIONS = [1, 2, 3, 4, 5, 6, 7, 8];

/** 一剧三版：三种叙事任务，不设秒数档——长度由冲突弧/故事决定。 */
const PROMO_TASK_OPTIONS: readonly { value: PromoTask; label: string; hint: string }[] = [
  { value: 'pull_new', label: '拉新', hint: '只打一个最强冲突，结尾停在证据' },
  { value: 'follow_next', label: '追更', hint: '一集一个证据/身份升级，结尾卡下一集' },
  { value: 'retain', label: '留存', hint: '多集因果完整，让没看过的人也看懂' },
];

export function ModePicker({
  batch,
  modes,
  k,
  promoTask,
  llmConfigured = true,
  recommendation = null,
  recLoading = false,
  onReroll,
  onGenerate,
  onToggleMode,
  onSelectAll,
  onKChange,
  onPromoTaskChange,
}: {
  batch: PlanBatch;
  modes: NarrationMode[];
  k: number;
  promoTask: PromoTask;
  /** LLM 配置状态：false=确认未配置才转警示；null=读取失败不误导（按已配置展示）。 */
  llmConfigured?: boolean | null;
  recommendation?: ModeRecommendation | null;
  recLoading?: boolean;
  /** 生成方案入口：页面先定格规格（模式×条数×叙事任务）再启动（规格供规划队列画骨架）。 */
  onGenerate: (modes: NarrationMode[], k: number, promoTask: PromoTask) => void;
  onReroll?: () => void;
  onToggleMode: (mode: NarrationMode) => void;
  onSelectAll: () => void;
  onKChange: (k: number) => void;
  onPromoTaskChange: (task: PromoTask) => void;
}) {
  return (
    <PageSection title="选模式，出方案">
      {recommendation !== null && recommendation.modes.length > 0 && (
        <RecommendationLine recommendation={recommendation} recLoading={recLoading} onReroll={onReroll} />
      )}
      <PromoTaskPicker
        task={promoTask}
        disabled={batch.planning}
        onChange={onPromoTaskChange}
      />
      <ModeGrid modes={modes} onToggleMode={onToggleMode} llmConfigured={llmConfigured} />
      <PlanToolbar
        batch={batch}
        modes={modes}
        k={k}
        promoTask={promoTask}
        onSelectAll={onSelectAll}
        onKChange={onKChange}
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
                onGenerate(modes, k, promoTask);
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

/** 叙事任务选择：三张并列的任务卡直接说清拉新/追更/留存，不再藏在下拉框里。 */
function PromoTaskPicker({
  task,
  disabled,
  onChange,
}: {
  task: PromoTask;
  disabled: boolean;
  onChange: (task: PromoTask) => void;
}): React.ReactElement {
  return (
    <div style={{ marginBottom: tokens.spaceMd }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceSm, marginBottom: tokens.spaceXs, flexWrap: 'wrap' }}>
        <span style={{ fontSize: tokens.text.meta.size, lineHeight: tokens.text.meta.leading, color: tokens.textTertiary }}>
          这条片要干什么
        </span>
        <span style={{ fontSize: tokens.text.meta.size, lineHeight: tokens.text.meta.leading, color: tokens.textTertiary }}>
          只锁任务/素材范围/结尾，不锁时长
        </span>
      </div>
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(190px, 1fr))', gap: tokens.spaceSm }}>
        {PROMO_TASK_OPTIONS.map((item) => {
          const active = item.value === task;
          return (
            <button
              key={item.value}
              type="button"
              aria-pressed={active}
              disabled={disabled}
              onClick={() => {
                onChange(item.value);
              }}
              style={{
                display: 'flex',
                flexDirection: 'column',
                alignItems: 'flex-start',
                gap: tokens.spaceXs,
                padding: `${tokens.spaceSm} ${tokens.spaceMd}`,
                borderRadius: tokens.radiusControl,
                border: `1px solid ${active ? tokens.colorPrimary : tokens.border}`,
                background: active ? tokens.accentSoft : tokens.bgContainer,
                color: 'inherit',
                font: 'inherit',
                textAlign: 'left',
                cursor: disabled ? 'not-allowed' : 'pointer',
                opacity: disabled ? 0.55 : 1,
              }}
            >
              <span
                style={{
                  fontSize: tokens.text.body.size,
                  lineHeight: tokens.text.body.leading,
                  fontWeight: 600,
                  color: active ? tokens.colorPrimary : tokens.textPrimary,
                }}
              >
                {item.label}
              </span>
              <span style={{ fontSize: tokens.text.meta.size, lineHeight: tokens.text.meta.leading, color: tokens.textTertiary }}>
                {item.hint}
              </span>
            </button>
          );
        })}
      </div>
    </div>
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
  promoTask,
  onSelectAll,
  onKChange,
  onGenerate,
}: {
  batch: PlanBatch;
  modes: NarrationMode[];
  k: number;
  promoTask: PromoTask;
  onSelectAll: () => void;
  onKChange: (k: number) => void;
  onGenerate: (modes: NarrationMode[], k: number, promoTask: PromoTask) => void;
}) {
  return (
    <>
      <div style={{ display: 'flex', alignItems: 'center', marginTop: tokens.spaceLg, gap: tokens.spaceMd, flexWrap: 'wrap' }}>
        <span style={{ fontSize: tokens.text.meta.size, lineHeight: tokens.text.meta.leading, color: tokens.textTertiary }}>
          已选 {String(modes.length)} / {String(MODE_INFO.length)} 个模式
        </span>
        {modes.length === 0 && (
          <span style={{ fontSize: tokens.text.meta.size, lineHeight: tokens.text.meta.leading, color: tokens.colorWarning }}>
            先勾选至少一个模式
          </span>
        )}
        <Button size="small" disabled={batch.planning} onClick={onSelectAll}>
          全选
        </Button>
        <span style={{ fontSize: tokens.text.meta.size, lineHeight: tokens.text.meta.leading, color: tokens.textTertiary, marginLeft: tokens.spaceMd }}>每个模式</span>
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
        <Button
          style={{ marginLeft: 'auto' }}
          disabled={modes.length === 0}
          loading={batch.planning}
          onClick={() => {
            onGenerate(modes, k, promoTask);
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
  return (
    <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(200px, 1fr))', gap: tokens.spaceMd }}>
      {MODE_INFO.map((item) => (
        <ModeTile
          key={item.mode}
          label={item.label}
          desc={item.desc}
          needs={item.needs}
          llmConfigured={llmConfigured}
          checked={modes.includes(item.mode as NarrationMode)}
          onToggle={() => {
            onToggleMode(item.mode as NarrationMode);
          }}
        />
      ))}
    </div>
  );
}

function ModeTile({
  label,
  desc,
  needs,
  llmConfigured,
  checked,
  onToggle,
}: {
  label: string;
  desc: string;
  needs: ('copy' | 'voice')[];
  llmConfigured: boolean | null;
  checked: boolean;
  onToggle: () => void;
}) {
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
          {checked && (
            <Tag color="blue" style={{ marginRight: 0 }}>
              已选
            </Tag>
          )}
        </div>
        <span style={{ fontSize: tokens.text.meta.size, lineHeight: tokens.text.meta.leading, color: tokens.textTertiary }}>{desc}</span>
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
