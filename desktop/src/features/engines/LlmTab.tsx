/** LLM 引擎：OpenAI 兼容端点多实例（云端服务或本地 Ollama/LM Studio 同协议），单启用。 */
import { WarningOutlined } from '@ant-design/icons';
import type { ReactElement } from 'react';
import { PageSection } from '../../components/layout/PageKit';
import { tokens, layout } from '../../styles/theme';
import { CloudConfigsPane } from './CloudDomainUI';
import { useEngineConfigs } from './useEngineConfigs';

const ENDPOINT_NOTE =
  'OpenAI 兼容协议，可添加多个端点、同一时刻只启用一条：云端填服务商兼容地址，'
  + '本地 Ollama（http://127.0.0.1:11434/v1）或 LM Studio（http://127.0.0.1:1234/v1）填本机服务地址。'
  + '启用并保存后，对下一次文案任务生效。';

export function LlmTab({ onChanged }: { onChanged: () => void }): ReactElement {
  const actions = useEngineConfigs('llm', onChanged);
  // 仅在确实没有启用端点时提示；多端点列表加载中不闪“未配置”，避免与“使用中”矛盾。
  const hasEnabled = actions.configs.some((item) => item.enabled === 1);
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceMd }}>
      {actions.loaded && !hasEnabled ? <UnconfiguredNotice /> : null}
      <PageSection
        title="云端 / 本地端点"
        subtitle="OpenAI 兼容协议 · 多端点可存，同一时刻启用一条"
      >
        <CloudConfigsPane
          domain="llm"
          actions={actions}
          onChanged={onChanged}
          note={ENDPOINT_NOTE}
        />
      </PageSection>
      <PageSection title="本地大模型">
        <div
          style={{
            fontSize: tokens.text.meta.size,
            lineHeight: tokens.text.meta.leading,
            color: tokens.textTertiary,
          }}
        >
          不内置本地推理权重。要跑本地模型，请经 Ollama（http://127.0.0.1:11434/v1）或
          LM Studio（http://127.0.0.1:1234/v1）启动 OpenAI 兼容服务，再在上方添加一条端点即可。
        </div>
      </PageSection>
    </div>
  );
}

/** 未配置的真实后果：两层分开说——分析层关键词打分是允许级降级（必须可见），
 *  解说文案无兜底是禁止级（未配置即抛错）。颜色用 status/warning（DSS §3.2）。 */
function UnconfiguredNotice(): ReactElement {
  return (
    <div
      style={{
        display: 'flex',
        gap: tokens.spaceSm,
        fontSize: tokens.text.meta.size,
        lineHeight: tokens.text.meta.leading,
        color: tokens.colorWarning,
        border: `1px solid ${tokens.border}`,
        background: tokens.warningSoft,
        borderRadius: tokens.radiusControl,
        padding: `${tokens.spaceMd} ${tokens.spaceLg}`,
        maxWidth: 860,
      }}
    >
      <WarningOutlined style={{ fontSize: tokens.text.body.size, lineHeight: tokens.text.body.leading, marginTop: layout.nudge.iconTop }} />
      <span>
        未配置编剧模型时：分析（转写、冲突打分）降级为关键词打分，仍可跑完；但解说文案没有兜底——
        八个要文案的模式，每条方案都会失败并说明原因。仅「纯原片剪辑」不依赖编剧模型。
      </span>
    </div>
  );
}
