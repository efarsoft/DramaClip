/** 本机运行条件面板：GPU / 内存 / 磁盘 / 运行环境 + 整机结论——回答"本地模型我能不能跑"。 */
import { useCallback, useEffect, useState, type ReactElement } from 'react';
import { useNavigate } from 'react-router-dom';
import { Button, Popover } from 'antd';
import type { DeviceProfile, GpuVendor, HealthResult, ModelInfo } from '@dramaclip/protocol';
import { systemApi } from '../../services/client';
import { mixins } from '../../styles/mixins';
import { tokens, layout } from '../../styles/theme';
import { FIT_VERDICT_COLOR, FIT_VERDICT_LABEL, judgeMachine, parseSizeGb, specsFromHealth } from './machineFit';
import { errorText } from './errorText';
import { useCudaInstall } from './useCudaInstall';
import type { EnvStatus } from './runtimeState';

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
  const navigate = useNavigate();
  const [health, setHealth] = useState<HealthResult | null>(null);
  const [healthProblem, setHealthProblem] = useState('');
  const [cuda, setCuda] = useState<EnvStatus>('loading');
  const [localRuntime, setLocalRuntime] = useState<EnvStatus>('loading');
  const [probing, setProbing] = useState(true);
  const [refreshSeq, setRefreshSeq] = useState({ tick: 0, force: false });
  useEffect(() => {
    let stopped = false;
    setProbing(true);
    // 一次聚合同刻取三份读数（2026-12-05 A0-4）：此前 health / CUDA / 本地环境
    // 三个 RPC 并发打进两个 worker 的只读查询池，第三个必然排队到客户端预算超时。
    void systemApi
      .recheck(refreshSeq.force)
      .then((result) => {
        if (stopped) return;
        setHealth(result.health);
        setHealthProblem('');
        setCuda(result.cuda === null ? 'unknown' : result.cuda.installed === true ? 'installed' : 'missing');
        setLocalRuntime(
          result.local_runtime === null
            ? 'unknown'
            : result.local_runtime.installed === true
              ? 'installed'
              : 'missing',
        );
      })
      .catch((error: unknown) => {
        // 取数失败是终局无数，不许留成「还在测」的省略号，也不许留成上一次的数（规格 H3 §3.3）
        if (stopped) return;
        setHealth(null);
        setHealthProblem(errorText(error, '服务端未给出原因'));
        setCuda('unknown');
        setLocalRuntime('unknown');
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
  const cudaInstall = useCudaInstall(recheck);
  const gpu = health?.gpu_info;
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
          <Button
            size="small"
            onClick={retry}
          >
            重试
          </Button>
        </div>
      )}
      <EnvSection
        cuda={cuda}
        cudaInstall={cudaInstall}
        localRuntime={localRuntime}
        gpuVendor={gpu?.ready === true ? gpu.vendor : 'unknown'}
        onGoTts={() => {
          void navigate('/engines/tts');
        }}
      />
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
              maxWidth: 340,
              display: 'flex',
              flexDirection: 'column',
              gap: tokens.spaceXs,
              fontSize: tokens.text.badge.size,
              lineHeight: tokens.text.badge.leading,
              color: tokens.textSecondary,
            }}
          >
            <span>本卡回答硬件「装得下 / 跑得动」与两个运行环境在不在。</span>
            <span>修复动作各有其家：CUDA 运行库的下载就在本卡运行环境这一行，本地智能运行环境在 ASR / 配音 TTS 页。</span>
            <span>某次转写实际走了哪张卡，看语音识别域内的转写加速卡。</span>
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

const ENV_DOT: Record<EnvStatus, string> = {
  loading: tokens.textTertiary,
  installed: tokens.colorSuccess,
  missing: tokens.colorWarning,
  unknown: tokens.textTertiary,
};

/** 运行环境两行：CUDA 运行库（转写加速）+ 本地智能运行环境（本地识别/克隆/kokoro）。
 * 总览口径（规格 §2.3 改）：CUDA 的下载就在本行行内——设备钉在 CPU 时隔壁 GPU 卡不渲染
 * 下载行，原先那句「去 GPU 卡下载」指向的是不在场的按钮。本地运行环境是 2~6GB 的独立栈，
 * 进度与分组判缺在它自己的安装槽里（ASR / 配音 TTS 页），那一行仍只给落点。 */
function EnvSection({
  cuda,
  cudaInstall,
  localRuntime,
  gpuVendor,
  onGoTts,
}: {
  cuda: EnvStatus;
  cudaInstall: { installing: boolean; problem: string; start: () => void };
  localRuntime: EnvStatus;
  gpuVendor: GpuVendor;
  onGoTts: () => void;
}): ReactElement {
  const installDue = cuda === 'missing' && gpuVendor === 'nvidia' && !cudaInstall.installing;
  return (
    <div
      style={{
        marginTop: tokens.spaceMd,
        paddingTop: tokens.spaceMd,
        borderTop: `1px solid ${tokens.borderSecondary}`,
        display: 'flex',
        flexDirection: 'column',
        gap: tokens.spaceXs,
      }}
    >
      <span style={{ fontSize: tokens.text.badge.size, lineHeight: tokens.text.badge.leading, color: tokens.textTertiary }}>
        运行环境
      </span>
      <EnvRow
        label="CUDA 运行库"
        status={cuda}
        text={cudaText(cuda, gpuVendor, cudaInstall.installing)}
        action={
          installDue ? (
            <Button size="small" type="link" style={{ padding: 0, height: 'auto' }} onClick={cudaInstall.start}>
              {cudaInstall.problem === '' ? '下载运行库' : '重试下载运行库'}
            </Button>
          ) : undefined
        }
      />
      {cudaInstall.problem !== '' && (
        <div style={{ fontSize: tokens.text.badge.size, lineHeight: tokens.text.badge.leading, color: tokens.errorText }}>
          {cudaInstall.problem}
        </div>
      )}
      <EnvRow
        label="本地智能运行环境"
        status={localRuntime}
        text={localRuntimeText(localRuntime)}
        action={
          localRuntime !== 'installed' && localRuntime !== 'loading' ? (
            <Button size="small" type="link" style={{ padding: 0, height: 'auto' }} onClick={onGoTts}>
              去安装
            </Button>
          ) : undefined
        }
      />
    </div>
  );
}

function cudaText(status: EnvStatus, vendor: GpuVendor, installing: boolean): string {
  if (status === 'loading') return '检测中…';
  if (status === 'unknown') return '状态未知 · 探测失败，稍后刷新页面重试';
  if (status === 'installed') {
    if (vendor === 'nvidia') return '已安装 · 转写可走 GPU 加速';
    if (vendor === 'none') return '已安装 · 未检测到独立显卡，不会启用';
    if (vendor === 'unknown') return '已安装 · 显卡状态探测中';
    return '已安装 · 本机无 NVIDIA 显卡，不会启用';
  }
  // 下载中的那句话留在本行：按钮已在场，进度也在场，不必再指路去别的卡
  if (installing) return '下载中…（约 600MB，完成后重启服务生效）';
  if (vendor === 'nvidia') return '未安装 · 转写走 CPU';
  if (vendor === 'none') return '未安装 · 未检测到独立显卡，无需安装，转写走 CPU';
  if (vendor === 'unknown') return '未安装 · 显卡状态探测中，暂按 CPU 运行';
  return '未安装 · 转写加速需要 NVIDIA CUDA，无需安装，当前走 CPU';
}

function localRuntimeText(status: EnvStatus): string {
  if (status === 'loading') return '检测中…';
  if (status === 'unknown') return '状态未知 · 探测失败，稍后刷新页面重试';
  if (status === 'installed') return '已安装 · 本地识别 / 音色克隆 / Kokoro 可用';
  return '未装齐 · 本地识别与克隆配音不可用（约 2~6GB，独立 Python + torch）';
}

function EnvRow({
  label,
  status,
  text,
  action,
}: {
  label: string;
  status: EnvStatus;
  text: string;
  action?: ReactElement;
}): ReactElement {
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceSm, minWidth: 0 }}>
      <span style={mixins.statusDot(ENV_DOT[status])} />
      <span
        style={{
          fontSize: tokens.text.meta.size,
          lineHeight: tokens.text.meta.leading,
          color: tokens.textSecondary,
          minWidth: 0,
        }}
      >
        {`${label}：${text}`}
      </span>
      {action !== undefined && <span style={{ marginLeft: 'auto', flexShrink: 0 }}>{action}</span>}
    </div>
  );
}

/** 硬件三格文案：显卡 / 内存 / 数据盘。
 * `…` 只留给还活着的探测（本页在问 / 服务端后台补测）；取数终局无数一律 `—`，
 * 原因交给卡内的故障行或格内的「服务端未给出」——占位符不许冒充进度（规格 H3 §3.3）。
 */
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
  // 结论词只留一个「本机可跑 / 本机跑不动」，模型体量搬到副行：把「最大约 9.75GB」并排
  // 在结论后面，读者会以为 GB 数就是结论本身。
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

/** 设备档位行：显存分档 + GPU 引擎能力结论 + 驱动引导（needed 才给下载入口）。 */
function TierLine({ profile }: { profile: DeviceProfile }): ReactElement {
  const vram =
    profile.memory_total_mb > 0 ? `${String(Math.round(profile.memory_total_mb / 1024))}GB 显存` : '';
  const caps = profile.caps;
  // ready 只读后端：它已经查过 torch 变体与 session 实况，前端再拼一次「运行环境装没装」
  // 只会造第二真相源——装上了不等于在 GPU 上算
  const readyOf = (key: string): boolean => caps[key]?.ready === true;
  const readyList = Object.entries(caps)
    .filter(([key]) => readyOf(key))
    .map(([key]) => CAP_LABEL[key]);
  const okList = Object.entries(caps)
    .filter(([key, cap]) => cap.ok && !readyOf(key))
    .map(([key]) => CAP_LABEL[key]);
  // 硬件/算力层面就不支持的项（hint 带原因）：不渲染就是灰灯误导——
  // 真机 2026-10-20：M4000 的「转写加速」灰灯让人以为 GPU 整体不可用，
  // 实际 funasr 正跑在 GPU 上、只有 whisper 加速永久不支持
  const blocked = Object.entries(caps).filter(([key, cap]) => {
    if (cap.ok || cap.hint === '') return false;
    return key !== 'indextts2_gpu' && key !== 'funasr_gpu';
  });
  const blockedList = blocked.map(([key]) => CAP_LABEL[key] ?? key);
  const blockedHint = blocked
    .map(([key, cap]) => `${CAP_LABEL[key] ?? key}：${cap.hint}`)
    .join('\n');
  const tail =
    readyList.length > 0
      ? `GPU 加速已生效：${readyList.join('、')}`
      : okList.length > 0
        ? `硬件满足但待运行时：${okList.join('、')}`
        : '';
  const dot = readyList.length > 0 ? tokens.colorSuccess : okList.length > 0 ? tokens.colorWarning : tokens.textTertiary;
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
        <span style={{ width: 7, height: 7, borderRadius: tokens.radiusThumb, background: dot, flexShrink: 0 }} />
        <span style={{ color: tokens.textSecondary }}>
          {`${profile.tier_label}${vram !== '' ? ` · ${vram}` : ''} · ${profile.recommendation}`}
        </span>
      </div>
      {(tail !== '' || blocked.length > 0) && (
        <div
          style={{
            display: 'flex',
            flexWrap: 'wrap',
            alignItems: 'center',
            gap: tokens.spaceXs,
            paddingLeft: tokens.spaceLg,
            fontSize: tokens.text.badge.size,
            lineHeight: tokens.text.badge.leading,
            color: tokens.textTertiary,
          }}
        >
          {tail !== '' && <span>{tail}</span>}
          {blocked.length > 0 && (
            <span
              title={blockedHint}
              style={{ textDecoration: 'underline dotted', textUnderlineOffset: 3 }}
            >
              {`此卡不支持：${blockedList.join('、')}`}
            </span>
          )}
        </div>
      )}
      {profile.driver_guidance.needed && (
        <div style={{ paddingLeft: tokens.spaceLg }}>
          <Button
            size="small"
            type="link"
            style={{ padding: 0, height: 'auto' }}
            onClick={() => {
              void window.open(profile.driver_guidance.url, '_blank');
            }}
          >
            更新驱动（需 {profile.driver_guidance.min_driver}+）
          </Button>
        </div>
      )}
    </div>
  );
}

const CAP_LABEL: Record<string, string> = {
  faster_whisper_gpu: '转写加速',
  indextts2_gpu: '音色克隆',
  funasr_gpu: '本地 ASR',
  vocal_separation_gpu: '人声分离',
  local_visual_2b: '视觉 2B',
  local_visual_4b: '视觉 4B',
  local_visual_8b: '视觉 8B',
};

/** registry 全部本地模型中的最大体积（GB）。 */
function maxLocalModelSizeGb(models: readonly ModelInfo[]): number | undefined {
  const sizes = models.map((m) => parseSizeGb(m.size_label)).filter((s) => s !== undefined);
  return sizes.length === 0 ? undefined : Math.max(...sizes);
}
