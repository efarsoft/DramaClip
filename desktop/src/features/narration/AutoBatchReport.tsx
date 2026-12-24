/**
 * 自动批量导出回执：把服务端的 submitted/deduped/skipped/rejected/failures 分组
 * 讲成人话，并给出唯一的人工动作——内容类拒绝回审查定位，环境/致命类只陈述原因。
 *
 * advisory（开场偏短、证据待核等）默认不拦，只在对应条目下打琥珀标记；这里不做
 * 「升级为强制确认」的设置矩阵（见实施方案默认决策二）。
 */
import { Alert, Button, Tag } from 'antd';
import type {
  AutoBatchItem,
  AutoBatchResult,
  NarrationPlan,
} from '@dramaclip/protocol';
import { modeLabel } from '../../components/modeMeta';
import { tokens } from '../../styles/theme';
import { rejectionCanLocate } from './exportRejections';

/** 成本/熔断软闸的稳定跳过码 → 短标签；未知码不猜，直接用后端原因原文。 */
const SKIP_LABELS: Record<string, string> = {
  duplicate_overlap: '高重叠跳过',
  batch_limit: '达到每批上限',
  chain_stopped: '批次已停止',
};

const FATAL_STOP_TEXT = '命中额度、登录鉴权或磁盘等致命问题，已停止提交后续方案；已入队的导出不受影响。';

export function AutoBatchReport({
  report,
  plans,
  onLocatePlan,
  onClose,
}: {
  report: AutoBatchResult;
  plans: readonly NarrationPlan[];
  /** 内容类拒绝项「查看方案」回审查定位；环境类问题不给这个动作。 */
  onLocatePlan?: (planId: string) => void;
  onClose?: () => void;
}): React.ReactElement {
  const { summary, stop_reason: stopReason } = report;
  const fatal = stopReason === 'fatal_error' || report.failures.some((item) => item.fatal);
  const blocked = summary.rejected + summary.failed_transient + summary.failed_fatal;

  const title =
    `已提交 ${String(summary.submitted)} 条` +
    (summary.deduped > 0 ? `（含在途复用 ${String(summary.deduped)}）` : '') +
    (summary.skipped > 0 ? ` · 跳过 ${String(summary.skipped)}` : '') +
    (summary.rejected > 0 ? ` · 未通过 ${String(summary.rejected)}` : '') +
    (summary.failed_transient + summary.failed_fatal > 0
      ? ` · 失败 ${String(summary.failed_transient + summary.failed_fatal)}`
      : '');

  const alertType = fatal ? 'error' : blocked > 0 ? 'warning' : 'success';

  return (
    <Alert
      style={{ marginTop: tokens.spaceMd, alignItems: 'flex-start' }}
      type={alertType}
      showIcon
      title={title}
      closable={onClose ? { onClose } : false}
      description={
        <div data-testid="auto-batch-report">
          {stopReason === 'fatal_error' && (
            <div style={{ color: tokens.colorError, marginBottom: tokens.spaceSm }}>
              {FATAL_STOP_TEXT}
            </div>
          )}

          {report.exports.length > 0 && (
            <ReportGroup label="已进入出片队列">
              {report.exports.map((item) => (
                <div key={`${item.plan_id}-${item.export_id}`} style={rowStyle}>
                  <span style={{ flex: 1 }}>
                    <PlanLabel planId={item.plan_id} plans={plans} />
                    {item.deduped || item.status === 'deduped' ? (
                      <Tag color="default" style={{ marginInlineStart: 8 }}>在途复用</Tag>
                    ) : (
                      <Tag color="processing" style={{ marginInlineStart: 8 }}>已提交</Tag>
                    )}
                    <AdvisoryLines items={item.warnings} />
                  </span>
                </div>
              ))}
            </ReportGroup>
          )}

          {report.skipped.length > 0 && (
            <ReportGroup label="自动跳过（不花渲染成本）">
              {report.skipped.map((item) => (
                <SkipRow key={item.plan_id} item={item} plans={plans} />
              ))}
            </ReportGroup>
          )}

          {report.rejected.length > 0 && (
            <ReportGroup label="未进入队列，需要处理">
              {report.rejected.map((item) => (
                <div key={item.plan_id} style={rowStyle}>
                  <span style={{ flex: 1 }}>
                    <PlanLabel planId={item.plan_id} plans={plans} />
                    {item.reason ? `—${item.reason}` : ''}
                    <AdvisoryLines items={item.advisories} />
                  </span>
                  {onLocatePlan && rejectionCanLocate(item.reason_code) && (
                    <LocateButton planId={item.plan_id} onLocatePlan={onLocatePlan} />
                  )}
                </div>
              ))}
            </ReportGroup>
          )}

          {report.failures.length > 0 && (
            <ReportGroup label="提交失败">
              {report.failures.map((item) => (
                <div key={item.plan_id} style={rowStyle}>
                  <span style={{ flex: 1 }}>
                    <PlanLabel planId={item.plan_id} plans={plans} />
                    <Tag color={item.fatal ? 'error' : 'warning'} style={{ marginInlineStart: 8 }}>
                      {item.fatal ? '致命，已停批' : '可重试'}
                    </Tag>
                    {item.error ? ` ${item.error}` : ''}
                  </span>
                  {onLocatePlan && rejectionCanLocate(item.reason_code) && (
                    <LocateButton planId={item.plan_id} onLocatePlan={onLocatePlan} />
                  )}
                </div>
              ))}
            </ReportGroup>
          )}

          <div style={{ marginTop: tokens.spaceSm, color: tokens.textTertiary, fontSize: tokens.text.meta.size }}>
            内容类问题修好后再次点击「自动导出」即可；已提交或在途的方案不会重复提交，也不会重复渲染。
          </div>
        </div>
      }
    />
  );
}

const rowStyle: React.CSSProperties = {
  display: 'flex',
  alignItems: 'flex-start',
  gap: 8,
  marginTop: 4,
};

function ReportGroup({ label, children }: { label: string; children: React.ReactNode }): React.ReactElement {
  return (
    <div style={{ marginTop: tokens.spaceSm }}>
      <div style={{ fontWeight: 600, marginBottom: 2 }}>{label}</div>
      {children}
    </div>
  );
}

function SkipRow({ item, plans }: { item: AutoBatchItem; plans: readonly NarrationPlan[] }): React.ReactElement {
  const tag = item.reason_code ? SKIP_LABELS[item.reason_code] : undefined;
  return (
    <div style={rowStyle}>
      <span style={{ flex: 1 }}>
        <PlanLabel planId={item.plan_id} plans={plans} />
        {tag ? <Tag style={{ marginInlineStart: 8 }}>{tag}</Tag> : null}
        {item.reason ? <span>{tag ? ` ${item.reason}` : `—${item.reason}`}</span> : null}
        <AdvisoryLines items={item.advisories} />
      </span>
    </div>
  );
}

function AdvisoryLines({ items }: { items?: readonly string[] }): React.ReactElement | null {
  if (!items || items.length === 0) return null;
  return (
    <>
      {items.map((text, index) => (
        <div
          key={`${String(index)}-${text}`}
          style={{ color: tokens.colorWarning, fontSize: tokens.text.meta.size, marginTop: 2 }}
        >
          {`提醒：${text}`}
        </div>
      ))}
    </>
  );
}

function LocateButton({
  planId,
  onLocatePlan,
}: {
  planId: string;
  onLocatePlan: (planId: string) => void;
}): React.ReactElement {
  return (
    <Button
      type="link"
      size="small"
      style={{ padding: 0, flexShrink: 0 }}
      onClick={() => { onLocatePlan(planId); }}
    >
      查看方案
    </Button>
  );
}

function PlanLabel({ planId, plans }: { planId: string; plans: readonly NarrationPlan[] }): React.ReactElement {
  const mode = plans.find((plan) => plan.id === planId)?.narration_mode;
  const label = mode ? modeLabel(mode) : `方案 ${planId.slice(0, 6)}`;
  return <span>{label}</span>;
}
