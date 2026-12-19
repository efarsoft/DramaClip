/**
 * 总览·开工就绪度：四环节（转写→文案→配音→渲染）逐格绿/红 + 待办清单。
 * 格子结论全部来自 workReadiness（设置值 + 校验 + 自检 + 真实渲染版本）；
 * 清单每行按 §10.5 三要素写「现象 + 后果 + 动作」——动作是真按钮（清理残留/迁移/
 * 删副本/自检/校验/重下，由判据召唤，见 RepairActions），按钮名与动作同权重，不做跳转按钮；
 * 「定位」只是真动作之外的补充（切到对应域 tab）。
 */
import { App as AntdApp, Button, Popconfirm } from 'antd';
import { useState, type ReactElement } from 'react';
import type { ModelInfo, SelftestResults } from '@dramaclip/protocol';
import { enginesApi } from '../../services/client';
import { mixins } from '../../styles/mixins';
import { tokens , layout } from '../../styles/theme';
import type { AttentionAsset, EngineTab, Reports } from './assetState';
import { attentionAssets } from './assetState';
import { RepairActions } from './RepairActions';
import { TonePill } from './AssetKit';
import type { ReadinessStep } from './workReadiness';

type GoTab = (tab: EngineTab) => void;

const noop = (): void => undefined;
const noopVerify = (): void => undefined;

const SEVERITY_COLOR = {
  fail: tokens.colorError,
  unconfirmed: tokens.colorWarning,
  warn: tokens.colorWarning,
} as const;

export function ReadinessCard({
  steps,
  models,
  reports,
  selftests,
  onGo,
  onChanged,
  onVerify,
}: {
  steps: readonly ReadinessStep[];
  models: readonly ModelInfo[];
  reports: Reports;
  selftests?: SelftestResults;
  onGo: GoTab;
  onChanged?: () => void;
  onVerify?: (modelId: string) => void;
}): ReactElement {
  const pending = steps.filter((step) => !step.ok);
  const attention = attentionAssets(models, reports, selftests);
  const testable = attention.filter(
    (item) =>
      item.report?.ok === true &&
      item.selftest?.ok !== true &&
      (item.model.kind === 'asr' || item.model.kind === 'tts' || item.model.kind === 'vision'),
  );
  const [expanded, setExpanded] = useState(false);
  const [bulkBusy, setBulkBusy] = useState(false);
  const { message } = AntdApp.useApp();
  const visible = expanded ? attention : attention.slice(0, 3);
  const runAll = async (): Promise<void> => {
    setBulkBusy(true);
    let passed = 0;
    let failed = 0;
    for (const item of testable) {
      try {
        const result = await enginesApi.selftest({ modelId: item.model.model_id });
        if (result.ok) passed += 1;
        else failed += 1;
      } catch {
        failed += 1;
      }
    }
    setBulkBusy(false);
    if (failed === 0) {
      message.success(`全部自检完成：${String(passed)} 件通过`);
    } else {
      message.warning(`全部自检完成：${String(passed)} 件通过，${String(failed)} 件未通过`);
    }
    onChanged?.();
  };
  return (
    <div
      style={{
        padding: `${tokens.spaceMd} ${tokens.spaceLg}`,
        borderRadius: tokens.radiusCard,
        border: `1px solid ${pending.length === 0 && attention.length === 0 ? tokens.borderSecondary : tokens.colorWarning}`,
        background: tokens.bgContainer,
      }}
    >
      <Headline
        pending={pending.length}
        attention={attention.length}
        testableCount={testable.length}
        bulkBusy={bulkBusy}
        onBulk={() => {
          void runAll();
        }}
      />
      <div style={{ display: 'flex', alignItems: 'stretch', gap: tokens.spaceSm }}>
        {steps.map((step, index) => (
          <StepNode key={step.key} step={step} first={index === 0} onGo={onGo} />
        ))}
      </div>
      {attention.length > 0 && (
        <div style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceSm, marginTop: tokens.spaceMd, flexWrap: 'wrap' }}>
          {attention.length > 3 && (
            <Button
              size="small"
              type="text"
              onClick={() => {
                setExpanded((value) => !value);
              }}
            >
              {expanded ? '收起待办' : `展开其余 ${String(attention.length - 3)} 项`}
            </Button>
          )}
          <span style={{ fontSize: tokens.text.badge.size, lineHeight: tokens.text.badge.leading, color: tokens.textTertiary }}>
            自检会真加载权重，不是只看文件
          </span>
        </div>
      )}
      {visible.map((item) => (
        <AttentionRow
          key={item.model.model_id}
          item={item}
          onGo={onGo}
          onChanged={onChanged ?? noop}
          onVerify={onVerify ?? noopVerify}
        />
      ))}
    </div>
  );
}

/** 标题句（§10.5）：一行只给一个结论词，资产待办另起一行交代。
 *
 * 「可开工 · 3 件资产待处理」把两件不同的事塞进一句，读者得自己拆哪半句管这次出片；
 * 结论与账目分两行，谁拦路谁不拦路就不必猜了。
 */
function Headline({
  pending,
  attention,
  testableCount,
  bulkBusy,
  onBulk,
}: {
  pending: number;
  attention: number;
  testableCount: number;
  bulkBusy: boolean;
  onBulk: () => void;
}): ReactElement {
  const clear = pending === 0 && attention === 0;
  const text = clear
    ? '全绿 · 可提交任务'
    : pending === 0
      ? '可开工'
      : `${String(pending)} 项待办`;
  return (
    <div style={{ marginBottom: tokens.spaceMd }}>
      <div style={{ ...mixins.sectionTitleRow(), flexWrap: 'wrap', rowGap: tokens.spaceSm }}>
        <span style={{ ...mixins.sectionBar(), marginRight: tokens.spaceSm }} />
        <span
          style={{
            fontSize: tokens.text.body.size,
            lineHeight: tokens.text.body.leading,
            fontWeight: 600,
            color: tokens.textPrimary,
          }}
        >
          开工就绪度
        </span>
        <TonePill tone={clear ? 'ok' : 'warn'} dot>
          {text}
        </TonePill>
        <span
          style={{
            marginLeft: tokens.spaceXs,
            fontSize: tokens.text.badge.size,
            lineHeight: tokens.text.badge.leading,
            color: tokens.textTertiary,
          }}
        >
          文件校验 + 能力自检都通过才算就绪
        </span>
        {testableCount > 0 && (
          <span style={{ marginLeft: 'auto' }}>
            <Popconfirm
              title="全部自检"
              description={`顺序真加载 ${String(testableCount)} 件本地资产；CPU 上每件十几秒到几十秒，期间可继续用页面。`}
              okText="开始自检"
              cancelText="取消"
              onConfirm={onBulk}
            >
              <Button size="small" loading={bulkBusy}>
                全部自检（{String(testableCount)}）
              </Button>
            </Popconfirm>
          </span>
        )}
      </div>
      {attention > 0 && (
        <div
          style={{
            marginTop: tokens.spaceXs,
            marginLeft: tokens.spaceMd,
            fontSize: tokens.text.badge.size,
            lineHeight: tokens.text.badge.leading,
            color: tokens.textTertiary,
          }}
        >
          另有 {String(attention)} 件资产待自检或待校验（不影响这次出片，可在下面逐条处理）
        </div>
      )}
    </div>
  );
}

/** 待办行：现象 + 后果写在文案里，修法是真按钮（RepairActions 按判据召唤）+ 校验 + 定位。 */
function AttentionRow({
  item,
  onGo,
  onChanged,
  onVerify,
}: {
  item: AttentionAsset;
  onGo: GoTab;
  onChanged: () => void;
  onVerify: (modelId: string) => void;
}): ReactElement {
  return (
    <div
      style={{
        marginTop: tokens.spaceMd,
        display: 'flex',
        alignItems: 'center',
        gap: tokens.spaceSm,
        minWidth: 0,
        flexWrap: 'wrap',
      }}
    >
      <span style={mixins.statusDot(SEVERITY_COLOR[item.severity])} />
      <span
        style={{
          fontSize: tokens.text.meta.size,
          lineHeight: tokens.text.meta.leading,
          color: tokens.textSecondary,
          minWidth: 0,
          flex: '1 1 260px',
          overflowWrap: 'anywhere',
        }}
        title={`${item.note} —— ${item.consequence}`}
      >
        {item.model.name}：{item.note} —— {item.consequence}
      </span>
      <AttentionActions item={item} onGo={onGo} onChanged={onChanged} onVerify={onVerify} />
    </div>
  );
}

/** 行内动作区：校验（能自动档）+ 判据召唤的修复 + 定位（切对应 tab，补充不是替代）。 */
function AttentionActions({
  item,
  onGo,
  onChanged,
  onVerify,
}: {
  item: AttentionAsset;
  onGo: GoTab;
  onChanged: () => void;
  onVerify: (modelId: string) => void;
}): ReactElement {
  return (
    <span style={{ marginLeft: 'auto', display: 'flex', alignItems: 'center', gap: tokens.spaceSm, flexShrink: 0 }}>
      {item.report === undefined && (
        <Button
          size="small"
          onClick={() => {
            onVerify(item.model.model_id);
          }}
        >
          校验
        </Button>
      )}
      <RepairActions
        model={item.model}
        report={item.report}
        selftest={item.selftest}
        onChanged={onChanged}
        onVerify={onVerify}
      />
      <Button
        size="small"
        type="text"
        onClick={() => {
          onGo(item.tab);
        }}
      >
        {locateLabel(item)}
      </Button>
    </span>
  );
}

/** 定位按钮说清楚去哪儿：配乐/画面理解现在都有自己的域，不再一律叫「定位」。 */
function locateLabel(item: AttentionAsset): string {
  if (item.model.kind === 'tts' && /voice|音色/i.test(item.note)) return '去配置音色';
  if (item.model.kind === 'vision') return '去画面理解';
  return '定位';
}

function StepNode({
  step,
  first,
  onGo,
}: {
  step: ReadinessStep;
  first: boolean;
  onGo: GoTab;
}): ReactElement {
  const toneName = step.tone ?? (step.ok ? 'ok' : 'bad');
  const tone =
    toneName === 'ok'
      ? tokens.colorSuccess
      : toneName === 'warn'
        ? tokens.colorWarning
        : tokens.colorError;
  const toneSoft =
    toneName === 'ok'
      ? tokens.bgElevated
      : toneName === 'warn'
        ? tokens.warningSoft
        : tokens.errorSoft;
  const tab = step.tab;
  return (
    <>
      {!first && (
        <span style={{ alignSelf: 'center', color: tokens.textTertiary, fontSize: tokens.text.body.size, lineHeight: tokens.text.body.leading }}>›</span>
      )}
      <div
        role={tab !== null ? 'button' : undefined}
        tabIndex={tab !== null ? 0 : undefined}
        aria-label={tab !== null ? `${step.index} ${step.label}：${step.detail}` : undefined}
        onClick={
          tab === null
            ? undefined
            : () => {
                onGo(tab);
              }
        }
        onKeyDown={
          tab === null
            ? undefined
            : (event) => {
                if (event.key !== 'Enter' && event.key !== ' ') return;
                event.preventDefault();
                onGo(tab);
              }
        }
        style={{
          flex: 1,
          minWidth: 0,
          padding: `${tokens.spaceSm} ${tokens.spaceMd}`,
          borderRadius: tokens.radiusControl,
          border: `1px solid ${step.ok ? tokens.borderSecondary : tone}`,
          background: toneSoft,
          cursor: step.tab === null ? 'default' : 'pointer',
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceXs }}>
          <span style={mixins.statusDot(tone)} />
          <span style={{ fontSize: tokens.text.meta.size, lineHeight: tokens.text.meta.leading, fontWeight: 600, color: tokens.textPrimary }}>
            {step.index} {step.label}
          </span>
        </div>
        <div
          style={{
            marginTop: layout.nudge.badgeTop,
            fontSize: tokens.text.badge.size,
            lineHeight: tokens.text.badge.leading,
            color: step.ok ? tokens.textSecondary : tone,
            whiteSpace: 'nowrap',
            overflow: 'hidden',
            textOverflow: 'ellipsis',
          }}
        >
          {step.detail}
        </div>
      </div>
    </>
  );
}
