/** 首启三步（规格 §4.2 剧库空态）：装 ASR 模型 → 配文案 LLM → 新增项目。
 *
 * 每步带完成状态与直达入口——就绪判定与右栏「环境就绪度」同一数据源（models.list
 * 的 ASR 模型 + llmBaseUrl），两边不各算一份。第三步在空态里恒为当前步。
 *
 * ASR 步一键串装：audio.cpp 语音运行时 + MOSS Transcribe Diarize 模型。
 * 清单缺席时回退「去下载」跳转。
 */
import { CheckCircleFilled, DownloadOutlined } from '@ant-design/icons';
import { App as AntdApp, Button, Progress } from 'antd';
import { useEffect, useState, type ReactElement, type ReactNode } from 'react';
import { useNavigate } from 'react-router-dom';
import type { ModelInfo } from '@dramaclip/protocol';
import { layout, tokens } from '../../styles/theme';
import { useUiStore } from '../../stores/ui';
import { audiocppRuntimeApi } from '../../services/client';
import { downloadingLabel } from '../engines/downloadLabel';
import { errorText } from '../engines/errorText';
import { nextChainCandidate } from './onboardingModel';
import { useOnboardingChain, type ChainPhase } from './useOnboardingChain';

const VARIANT_LABELS: Record<string, string> = {
  cuda133: 'CUDA 13.3',
  cuda124: 'CUDA 12.4',
  cuda135: 'CUDA 13.5',
  vulkan: 'Vulkan',
};

type StepAction =
  | { readonly kind: 'navigate'; readonly label: string; readonly path: string }
  | { readonly kind: 'asr-actions' };

interface Step {
  readonly done: boolean;
  readonly label: string;
  readonly hint: ReactNode;
  readonly action: StepAction | null;
}

export function OnboardingSteps({
  models,
  llmBaseUrl,
  onModelsChanged,
}: {
  models: ModelInfo[] | null;
  llmBaseUrl: string;
  /** 一键装齐完成（或取消销账）后重拉 models.list——步骤勾选与环境就绪度同步翻转。 */
  onModelsChanged: () => void;
}): ReactElement {
  const navigate = useNavigate();
  const [upgradeVariant, setUpgradeVariant] = useState('');
  // 判据=MOSS（或任一 ASR 本地模型）已装。
  const asrInstalled = (models ?? []).some((m) => m.kind === 'asr' && m.status === 'installed');
  const llmReady = llmBaseUrl !== '';
  const chainCandidate = asrInstalled ? null : nextChainCandidate(models);
  useEffect(() => {
    let alive = true;
    // 首页引导只做非阻塞提示；完整探测与升级进度仍在引擎中心「运行环境」页。
    Promise.resolve(audiocppRuntimeApi.status())
      .then((status) => {
        if (!alive || !status?.installed || status.variant !== 'cpu') return;
        const recommended = status.recommended_variant ?? '';
        if (recommended !== '' && recommended !== 'cpu') setUpgradeVariant(recommended);
      })
      .catch(() => undefined);
    return () => {
      alive = false;
    };
  }, []);
  const asrHint =
    asrInstalled && upgradeVariant !== '' ? (
      <>
        本地识别已就绪（audio.cpp + MOSS · 内置 CPU 基础版）
        <span style={{ display: 'block', color: tokens.colorWarning }}>
          检测到显卡，可升级到 {VARIANT_LABELS[upgradeVariant] ?? upgradeVariant} 加速 ·{' '}
          <a href="#/engines/runtime">去运行环境升级</a>
        </span>
      </>
    ) : asrInstalled ? (
      '本地识别已就绪（audio.cpp + MOSS）'
    ) : (
      '本地识别统一走 audio.cpp（MOSS）：一键装齐语音运行时 + 识别模型'
    );
  const steps: readonly Step[] = [
    {
      done: asrInstalled,
      label: '装一个 ASR 模型',
      hint: asrHint,
      action: asrInstalled
        ? null
        : chainCandidate !== null
          ? { kind: 'asr-actions' }
          : { kind: 'navigate', label: '去下载', path: '/engines/asr' },
    },
    {
      done: llmReady,
      label: '配文案 LLM',
      hint: '任意 OpenAI 兼容端点；跳过也能先用纯原片剪辑',
      action: llmReady ? null : { kind: 'navigate', label: '去配置', path: '/engines/llm' },
    },
    {
      done: false,
      label: '新增项目',
      hint: '选素材所在文件夹即可，文件夹名就是剧名——下方按钮就是这一步',
      action: null,
    },
  ];
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceXs, width: '100%', maxWidth: 440 }}>
      {steps.map((step, index) => (
        <StepRow
          key={step.label}
          step={step}
          index={index + 1}
          current={index === steps.length - 1}
          onGo={(path) => void navigate(path)}
          chainCandidate={step.action?.kind === 'asr-actions' ? chainCandidate : null}
          onModelsChanged={onModelsChanged}
        />
      ))}
    </div>
  );
}

function StepRow({
  step,
  index,
  current,
  onGo,
  chainCandidate,
  onModelsChanged,
}: {
  step: Step;
  index: number;
  current: boolean;
  onGo: (path: string) => void;
  chainCandidate: ModelInfo | null;
  onModelsChanged: () => void;
}): ReactElement {
  // 跳转按钮先算好再进 JSX：闭包里窄化会丢，解构出 path 后回调直接用它
  const action = step.action;
  const navigateButton =
    action?.kind === 'navigate' ? (
      <Button
        size="small"
        style={{ flexShrink: 0, marginTop: layout.iconNudge }}
        onClick={() => {
          const { path } = action;
          onGo(path);
        }}
      >
        {action.label}
      </Button>
    ) : null;
  return (
    <div
      style={{
        display: 'flex',
        alignItems: 'flex-start',
        gap: tokens.spaceSm,
        padding: `${tokens.spaceXs} ${tokens.spaceSm}`,
        borderRadius: tokens.radiusControl,
        background: current && !step.done ? tokens.accentSoft : undefined,
      }}
    >
      {step.done ? (
        <CheckCircleFilled style={{ color: tokens.colorSuccess, fontSize: tokens.glyph.icon, marginTop: layout.iconNudge }} />
      ) : (
        <StepDot index={index} current={current} />
      )}
      <div style={{ flex: 1, minWidth: 0 }}>
        <div
          style={{
            fontSize: tokens.text.body.size,
            lineHeight: tokens.text.body.leading,
            fontWeight: 600,
            color: step.done ? tokens.textTertiary : tokens.textPrimary,
            textDecoration: step.done ? 'line-through' : undefined,
          }}
        >
          {step.label}
        </div>
        <div style={{ fontSize: tokens.text.meta.size, lineHeight: tokens.text.meta.leading, color: tokens.textTertiary }}>
          {step.hint}
        </div>
        {action?.kind === 'asr-actions' && (
          <AsrStepActions chainCandidate={chainCandidate} onChanged={onModelsChanged} />
        )}
      </div>
      {navigateButton}
    </div>
  );
}

/** ASR 步一键入口：audio.cpp 运行时 + MOSS 模型串装。 */
function AsrStepActions({
  chainCandidate,
  onChanged,
}: {
  chainCandidate: ModelInfo | null;
  onChanged: () => void;
}): ReactElement | null {
  const { message } = AntdApp.useApp();
  const { phase, startRecommended, cancel } = useOnboardingChain(onChanged);
  const running = phase.kind === 'runtime' || phase.kind === 'download';

  const launch = (run: () => void): void => {
    try {
      run();
    } catch (error: unknown) {
      // 串行闸等拒绝原话上屏（服务端_job 层还有终态账，这里只是发起面）
      message.error(errorText(error, '一键装齐发起失败'));
    }
  };

  if (phase.kind === 'runtime') {
    return (
      <ActionBox>
        <span style={{ color: tokens.textSecondary }}>
          {phase.stage !== '' ? phase.stage : '安装 audio.cpp 语音运行时'} · {String(Math.round(phase.progress))}%
        </span>
        <Progress percent={Math.round(phase.progress)} size="small" showInfo={false} />
        <Button size="small" onClick={cancel}>
          取 消
        </Button>
      </ActionBox>
    );
  }
  if (phase.kind === 'download') {
    return <DownloadPhase phase={phase} onCancel={cancel} />;
  }
  if (phase.kind === 'error') {
    return (
      <ActionBox>
        <span style={{ fontSize: tokens.text.meta.size, lineHeight: tokens.text.meta.leading, color: tokens.errorText }}>
          {phase.problem}
        </span>
        <span>
          <Button
            size="small"
            danger
            icon={<DownloadOutlined />}
            onClick={() => {
              launch(startRecommended);
            }}
          >
            重试
          </Button>
        </span>
      </ActionBox>
    );
  }
  if (phase.kind === 'done') {
    // 重拉落地前的短暂窗口：动作区让空，步骤打勾由 models.list 翻转后接管
    return null;
  }
  return (
    <ActionBox>
      {chainCandidate !== null && (
        <Button
          size="small"
          type="primary"
          disabled={running}
          icon={<DownloadOutlined />}
          onClick={() => {
            launch(startRecommended);
          }}
        >
          一键装齐（audio.cpp + MOSS 识别模型）
        </Button>
      )}
    </ActionBox>
  );
}

/** 包下载阶段的行内渲染：进度读全局订阅（models.download_progress），取消走链级。 */
function DownloadPhase({
  phase,
  onCancel,
}: {
  phase: ChainPhase & { kind: 'download' };
  onCancel: () => void;
}): ReactElement {
  const download = useUiStore((state) => state.modelDownloads[phase.modelId]);
  const progressText =
    download === undefined
      ? '准备下载…'
      : download.status === 'done'
        ? '下载完成，核验中…'
        : downloadingLabel(download);
  return (
    <ActionBox>
      <span style={{ color: tokens.textSecondary }}>
        {`（${String(phase.index)}/${String(phase.total)}）${phase.modelName} · ${progressText}`}
      </span>
      <Button size="small" onClick={onCancel}>
        取 消
      </Button>
    </ActionBox>
  );
}

function ActionBox({ children }: { children: React.ReactNode }): ReactElement {
  return (
    <div
      style={{
        display: 'flex',
        flexDirection: 'column',
        alignItems: 'flex-start',
        gap: tokens.spaceXs,
        marginTop: layout.stack.tight,
      }}
    >
      {children}
    </div>
  );
}

/** 未完成步的序号圆点（当前步高亮主色）。 */
function StepDot({ index, current }: { index: number; current: boolean }): ReactElement {
  return (
    <span
      style={{
        width: 18,
        height: 18,
        borderRadius: tokens.radiusDot,
        border: `1px solid ${current ? tokens.colorPrimary : tokens.border}`,
        color: current ? tokens.colorPrimary : tokens.textTertiary,
        fontSize: tokens.text.badge.size,
        display: 'inline-flex',
        alignItems: 'center',
        justifyContent: 'center',
        flexShrink: 0,
        marginTop: layout.iconNudge,
      }}
    >
      {String(index)}
    </span>
  );
}
