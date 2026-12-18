/** 无剧空态里的轻量环境提示：仅在 ASR/LLM 未就绪、且用户没有手动关闭时出现。
 *
 * 它取代旧的整屏三步引导（OnboardingSteps）：空状态的主角是「新增项目」，
 * 环境准备降级为一条可关掉的提示。有剧之后的同类事项由右栏 TodoList 承接，
 * 两处不同时出现，不重复造待办。
 *
 * 关闭是渲染层本地偏好（localStorage，口径同 lastDrama）：LLM 本就允许跳过
 * （纯原片剪辑不依赖编剧模型），用户关掉后不再在空态打扰；引擎中心、设置与
 * 有剧待办仍是入口。两项都就绪时组件自身返回 null，无需写关闭标记。
 */
import { useState, type ReactElement } from 'react';
import { CloseOutlined } from '@ant-design/icons';
import type { ModelInfo } from '@dramaclip/protocol';
import { mixins } from '../../styles/mixins';
import { tokens } from '../../styles/theme';

const DISMISS_KEY = 'dramaclip.setup-hints-dismissed-v1';

function readDismissed(): boolean {
  try {
    return window.localStorage.getItem(DISMISS_KEY) === '1';
  } catch {
    // localStorage 不可用（隐私模式/被禁用）：本次会话仍可关闭，只是不持久化。
    return false;
  }
}

function persistDismissed(): void {
  try {
    window.localStorage.setItem(DISMISS_KEY, '1');
  } catch {
    // 写不进去（配额满/被禁用）就只在本次挂载内隐藏，不打扰用户。
  }
}

export interface SetupHintsProps {
  readonly models: readonly ModelInfo[] | null;
  readonly llmBaseUrl: string;
  /** 导航由外部注入，与 TodoList 一致：组件不必依赖 Router，也便于单测。 */
  readonly onNavigate: (path: string) => void;
}

export function SetupHints({ models, llmBaseUrl, onNavigate }: SetupHintsProps): ReactElement | null {
  const [dismissed, setDismissed] = useState(readDismissed);
  if (dismissed) return null;

  // 判定口径与 todos.buildTodos 保持一致：models 还没取回来（null）时对模型项沉默，
  // 不把「加载中」误报成「未安装」。
  const missingModel = models?.some((m) => m.required && m.status !== 'installed') ?? false;
  const missingLlm = llmBaseUrl.trim() === '';

  if (!missingModel && !missingLlm) return null;

  const dismiss = (): void => {
    persistDismissed();
    setDismissed(true);
  };

  return (
    <div
      role="region"
      aria-label="环境准备提示"
      style={{
        width: '100%',
        maxWidth: 440,
        marginBottom: tokens.spaceXl,
        padding: `${tokens.spaceLg} ${tokens.spaceXl}`,
        borderRadius: tokens.radiusCard,
        background: tokens.accentSoft,
        textAlign: 'left',
      }}
    >
      <div style={{ display: 'flex', alignItems: 'flex-start', gap: tokens.spaceSm }}>
        <div style={{ flex: 1, minWidth: 0 }}>
          <div
            style={{
              fontSize: tokens.text.body.size,
              lineHeight: tokens.text.body.leading,
              fontWeight: 600,
              color: tokens.textPrimary,
            }}
          >
            开始前的环境准备
          </div>
          <div
            style={{
              marginTop: 2,
              fontSize: tokens.text.meta.size,
              lineHeight: tokens.text.meta.leading,
              color: tokens.textTertiary,
            }}
          >
            可稍后在引擎中心完成，不影响先建剧。
          </div>
        </div>
        <button
          type="button"
          aria-label="关闭环境提示"
          title="关闭后可随时在引擎中心完成"
          onClick={dismiss}
          style={{
            flexShrink: 0,
            display: 'inline-flex',
            alignItems: 'center',
            justifyContent: 'center',
            width: 24,
            height: 24,
            border: 'none',
            borderRadius: tokens.radiusControl,
            background: 'transparent',
            color: tokens.textTertiary,
            cursor: 'pointer',
          }}
        >
          <CloseOutlined />
        </button>
      </div>

      <div style={{ display: 'flex', flexDirection: 'column', marginTop: tokens.spaceSm }}>
        {missingModel && (
          <HintRow
            color={tokens.colorWarning}
            text="识别模型未安装"
            actionLabel="去下载"
            onClick={() => {
              onNavigate('/engines/asr');
            }}
          />
        )}
        {missingLlm && (
          <HintRow
            color={tokens.colorError}
            text="文案引擎未配置，纯原片剪辑可跳过"
            actionLabel="去配置"
            onClick={() => {
              onNavigate('/engines/llm');
            }}
          />
        )}
      </div>
    </div>
  );
}

function HintRow({
  color,
  text,
  actionLabel,
  onClick,
}: {
  readonly color: string;
  readonly text: string;
  readonly actionLabel: string;
  readonly onClick: () => void;
}): ReactElement {
  return (
    <div
      style={{
        display: 'flex',
        alignItems: 'center',
        gap: tokens.spaceSm,
        padding: `${tokens.spaceSm} 0`,
      }}
    >
      <span aria-hidden style={mixins.statusDot(color)} />
      <span
        style={{
          flex: 1,
          minWidth: 0,
          fontSize: tokens.text.meta.size,
          lineHeight: tokens.text.meta.leading,
          color: tokens.textSecondary,
        }}
      >
        {text}
      </span>
      <button
        type="button"
        onClick={onClick}
        style={{
          flexShrink: 0,
          background: 'none',
          border: 'none',
          padding: 0,
          color: tokens.colorPrimary,
          fontSize: tokens.text.meta.size,
          lineHeight: tokens.text.meta.leading,
          cursor: 'pointer',
        }}
      >
        {actionLabel}
      </button>
    </div>
  );
}
