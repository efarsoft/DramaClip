/** 本机运行条件面板：GPU / 内存 / 磁盘 / 视觉档位摘要——位于统一运行环境页。 */
import { useCallback, useEffect, useState, type ReactElement } from 'react';
import { Button, Popover } from 'antd';
import type { DeviceProfile, HealthResult, ModelInfo } from '@dramaclip/protocol';
import { systemApi } from '../../services/client';
import { tokens, layout } from '../../styles/theme';
import { FIT_VERDICT_COLOR, FIT_VERDICT_LABEL, judgeMachine, parseSizeGb, specsFromHealth } from './machineFit';
import { errorText } from './errorText';

function SectionCard({ children }: { children: React.ReactNode }): ReactElement {
  return (
    <div
      style={{
        padding: `${tokens.spaceMd} ${tokens.spaceLg}`,
        borderRadius: tokens.radiusCard,
        border: `1px solid ${tokens.borderSecondary}`,
        background: tokens.bgContainer,
      }}
    >
      {children}
    </div>
  );
}

/** 总览页·本机运行条件卡。 */
export function MachinePanel({ models }: { models: readonly ModelInfo[] }): ReactElement {
  const [health, setHealth] = useState<HealthResult | null>(null);
  const [healthProblem, setHealthProblem] = useState('');
  const [probing, setProbing] = useState(true);
  const [refreshSeq, setRefreshSeq] = useState({ tick: 0, force: false });
  useEffect(() => {
    let stopped = false;
    setProbing(true);
    void systemApi
      .recheck(refreshSeq.force)
      .then((result) => {
        if (stopped) return;
        setHealth(result.health);
        setHealthProblem('');
      })
      .catch((error: unknown) => {
        // 取数失败是终局无数，不许留成「还在测」的省略号，也不许留成上一次的数。
        if (stopped) return;
        setHealth(null);
        setHealthProblem(errorText(error, '服务端未给出原因'));
      })
      .finally(() => {
        if (!stopped) setProbing(false);
      });
    return () => {
      stopped = true;
    };
  }, [refreshSeq]);
  const recheck = useCallback((): void => {
    setRefreshSeq((seq) => ({ tick: seq.tick + 1, force: true }));
  }, []);
  const retry = useCallback((): void => {
    setRefreshSeq((seq) => ({ tick: seq.tick + 1, force: false }));
  }, []);
  const specs = specsFromHealth(health);
  const maxSizeGb = maxLocalModelSizeGb(models);
  const verdict = judgeMachine(specs, maxSizeGb);
  const cells = specCellsOf(health, probing);
  return (
    <SectionCard>
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: tokens.spaceSm }}>
        <div style={{ fontSize: tokens.text.body.size, lineHeight: tokens.text.body.leading, fontWeight: 600, color: tokens.textPrimary }}>
          本机运行条件
        </div>
        <Button size="small" type="text" loading={probing} onClick={recheck}>
          重新检测
        </Button>
      </div>
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, minmax(0, 1fr))', gap: tokens.spaceLg, marginTop: tokens.spaceMd }}>
        {cells.map((cell) => (
          <SpecCell key={cell.label} label={cell.label} value={cell.value} />
        ))}
      </div>
      {healthProblem !== '' && (
        <div
          style={{
            marginTop: tokens.spaceSm,
            display: 'flex',
            alignItems: 'center',
            gap: tokens.spaceSm,
          }}
        >
          <span
            style={{
              fontSize: tokens.text.meta.size,
              lineHeight: tokens.text.meta.leading,
              color: tokens.errorText,
            }}
          >
            {`本机信息取不到：${healthProblem}`}
          </span>
          <Button size="small" onClick={retry}>
            重试
          </Button>
        </div>
      )}
      {health?.device_profile !== undefined && <TierLine profile={health.device_profile} />}
      {verdict.verdict !== 'unknown' && <VerdictLine verdict={verdict} maxSizeGb={maxSizeGb} />}
      <ScopeNote />
    </SectionCard>
  );
}

/** 卡底口径：只留一句结论，完整分工收进弹层，避免正文被四行小字压住。 */
function ScopeNote(): ReactElement {
  return (
    <div
      style={{
        marginTop: tokens.spaceSm,
        paddingTop: tokens.spaceSm,
        borderTop: `1px solid ${tokens.borderSecondary}`,
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'space-between',
        gap: tokens.spaceSm,
        fontSize: tokens.text.badge.size,
        lineHeight: tokens.text.badge.leading,
        color: tokens.textTertiary,
      }}
    >
      <span>只报检测结果，不替安装后的状态打包票</span>
      <Popover
        trigger="click"
        placement="topRight"
        content={
          <div
            style={{
              maxWidth: 320,
              display: 'flex',
              flexDirection: 'column',
              gap: tokens.spaceXs,
              fontSize: tokens.text.badge.size,
              lineHeight: tokens.text.badge.leading,
              color: tokens.textSecondary,
            }}
          >
            <span>本卡回答硬件「装得下 / 跑得动」与视觉推理档位建议。</span>
            <span>语音与视觉运行时统一在下方两张卡片安装、切换或从离线包导入。</span>
          </div>
        }
      >
        <Button type="link" size="small" style={{ padding: 0, height: 'auto' }}>
          判定口径
        </Button>
      </Popover>
    </div>
  );
}

/** 硬件三格文案：显卡 / 内存 / 数据盘。 */
function specCellsOf(health: HealthResult | null, probing: boolean): { label: string; value: string }[] {
  const gpu = health?.gpu_info;
  const lost = health === null && !probing;
  const unfilled = health === null ? '—' : '— · 服务端未给出';
  return [
    {
      label: '显卡',
      value: lost
        ? '—'
        : !gpu?.ready
          ? '显卡待检测…'
          : gpu.vendor === 'none'
            ? '未检测到独立显卡 · 走 CPU'
            : gpu.vendor === 'nvidia'
              ? `${gpu.name}${gpu.memory_total_mb > 0 ? ` · ${String(Math.round(gpu.memory_total_mb / 1024))}GB` : ''}${gpu.max_cuda_version !== '' ? ` · CUDA ${gpu.max_cuda_version}` : ''}`
              : gpu.name !== ''
                ? `${gpu.name} · 驱动 ${gpu.driver_version}`
                : '独立显卡 · 驱动未读到',
    },
    {
      label: '内存',
      value:
        health?.ram_total_gb !== undefined
          ? `${String(health.ram_free_gb ?? '—')} / ${String(health.ram_total_gb)} GB 可用`
          : probing
            ? '…'
            : unfilled,
    },
    {
      label: '数据盘可用',
      value:
        health?.disk_free_gb !== undefined
          ? `${String(health.disk_free_gb)} GB`
          : probing
            ? '…'
            : unfilled,
    },
  ];
}

function SpecCell({ label, value }: { label: string; value: string }): ReactElement {
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: layout.stack.tight, minWidth: 0 }}>
      <span style={{ fontSize: tokens.text.badge.size, lineHeight: tokens.text.badge.leading, color: tokens.textTertiary }}>{label}</span>
      <span
        style={{
          fontSize: tokens.text.meta.size,
          lineHeight: tokens.text.meta.leading,
          color: tokens.textSecondary,
          fontFamily: tokens.fontFamilyMono,
          whiteSpace: 'nowrap',
          overflow: 'hidden',
          textOverflow: 'ellipsis',
        }}
        title={value}
      >
        {value}
      </span>
    </div>
  );
}

function VerdictLine({
  verdict,
  maxSizeGb,
}: {
  verdict: ReturnType<typeof judgeMachine>;
  maxSizeGb: number | undefined;
}): ReactElement {
  const tail =
    verdict.verdict === 'ok'
      ? '本地引擎均可 CPU 运行；视频导出会真试编选择硬件编码器（NVENC / AMF / QSV）'
      : verdict.reason;
  const budget =
    maxSizeGb !== undefined ? `全部本地模型最大约 ${String(maxSizeGb)}GB` : '';
  const detail = budget === '' ? tail : `${budget} · ${tail}`;
  return (
    <div
      style={{
        marginTop: tokens.spaceMd,
        paddingTop: tokens.spaceMd,
        borderTop: `1px solid ${tokens.borderSecondary}`,
        display: 'flex',
        flexDirection: 'column',
        gap: tokens.spaceXs,
        fontSize: tokens.text.meta.size,
        lineHeight: tokens.text.meta.leading,
      }}
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceSm, minWidth: 0 }}>
        <span
          style={{
            width: 7,
            height: 7,
            borderRadius: tokens.radiusThumb,
            background: FIT_VERDICT_COLOR[verdict.verdict],
            flexShrink: 0,
          }}
        />
        <span style={{ color: tokens.textSecondary, fontWeight: 500 }}>
          本机{FIT_VERDICT_LABEL[verdict.verdict]}
        </span>
      </div>
      <span style={{ color: tokens.textTertiary, paddingLeft: tokens.spaceLg }}>{detail}</span>
    </div>
  );
}

/** 设备档位行：本地视觉三档的可用情况。 */
function TierLine({ profile }: { profile: DeviceProfile }): ReactElement {
  const readyList = profile.caps
    .map((key) => CAP_LABEL[key] ?? '')
    .filter((label) => label !== '');
  return (
    <div
      style={{
        marginTop: tokens.spaceMd,
        paddingTop: tokens.spaceMd,
        borderTop: `1px solid ${tokens.borderSecondary}`,
        display: 'flex',
        flexDirection: 'column',
        gap: tokens.spaceXs,
        fontSize: tokens.text.meta.size,
        lineHeight: tokens.text.meta.leading,
      }}
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceSm, minWidth: 0 }}>
        <span
          style={{
            width: 7,
            height: 7,
            borderRadius: tokens.radiusThumb,
            background: profile.visual_ready ? tokens.colorSuccess : tokens.colorWarning,
            flexShrink: 0,
          }}
        />
        <span style={{ color: tokens.textSecondary }}>{profile.summary}</span>
      </div>
      {readyList.length > 0 && (
        <span style={{ color: tokens.textTertiary, paddingLeft: tokens.spaceLg }}>
          {`视觉可用档位：${readyList.join('、')}`}
        </span>
      )}
    </div>
  );
}

const CAP_LABEL: Record<string, string> = {
  local_visual_2b: '视觉 2B',
  local_visual_4b: '视觉 4B',
  local_visual_8b: '视觉 8B',
  local_visual_e4b: '视觉 Gemma E4B',
  local_visual_e2b: '视觉 Gemma E2B',
};

/** registry 全部本地模型中的最大体积（GB）。 */
function maxLocalModelSizeGb(models: readonly ModelInfo[]): number | undefined {
  const sizes = models.map((m) => parseSizeGb(m.size_label)).filter((s) => s !== undefined);
  return sizes.length === 0 ? undefined : Math.max(...sizes);
}