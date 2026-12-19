/**
 * 引擎中心左侧二级导航：按「总览 / 创作引擎」分组，与素材列表行同构
 * （当前查看 = 左 3px 竖条 + 主色，不铺底，DSS §3.2）。
 * 右侧状态点只做聚合提示，判据见 navStatus；可选域恒为灰点，不制造故障感。
 */
import {
  AudioOutlined,
  CustomerServiceOutlined,
  DashboardOutlined,
  EyeOutlined,
  MessageOutlined,
  PlayCircleOutlined,
  ToolOutlined,
} from '@ant-design/icons';
import type { ReactElement } from 'react';
import { mixins } from '../../styles/mixins';
import { tokens } from '../../styles/theme';
import type { EngineTabKey } from './EnginesPage';
import type { EngineNavDots, NavTone } from './navStatus';

const TAB_ICONS: Record<EngineTabKey, typeof DashboardOutlined> = {
  overview: DashboardOutlined,
  runtime: ToolOutlined,
  llm: MessageOutlined,
  asr: AudioOutlined,
  tts: CustomerServiceOutlined,
  vision: EyeOutlined,
  music: PlayCircleOutlined,
};

const TAB_LABELS: Record<EngineTabKey, string> = {
  overview: '开工总览',
  runtime: '运行环境',
  llm: '文案模型 LLM',
  asr: '语音识别 ASR',
  tts: '配音 TTS',
  vision: '画面理解 VL',
  music: '配乐 BGM',
};

const NAV_GROUPS: readonly { label: string; keys: readonly EngineTabKey[] }[] = [
  { label: '总览', keys: ['overview', 'runtime'] },
  { label: '创作引擎', keys: ['llm', 'asr', 'tts', 'vision', 'music'] },
];

const DOT_COLOR: Record<NavTone, string> = {
  ok: tokens.colorSuccess,
  warn: tokens.colorWarning,
  bad: tokens.colorError,
  idle: tokens.decorativeMuted,
};

export function EngineTabNav({
  tab,
  onPick,
  dots,
}: {
  tab: EngineTabKey;
  onPick: (key: EngineTabKey) => void;
  dots?: EngineNavDots;
}): ReactElement {
  return (
    <nav
      aria-label="引擎分区"
      style={{
        background: tokens.bgContainer,
        border: `1px solid ${tokens.borderSecondary}`,
        borderRadius: tokens.radiusCard,
        padding: tokens.spaceSm,
        position: 'sticky',
        top: 0,
      }}
    >
      {NAV_GROUPS.map((group) => (
        <div key={group.label}>
          <div
            style={{
              padding: `${tokens.spaceSm} ${tokens.spaceMd} ${tokens.spaceXs}`,
              fontSize: tokens.text.badge.size,
              lineHeight: tokens.text.badge.leading,
              letterSpacing: '0.08em',
              color: tokens.textTertiary,
            }}
          >
            {group.label}
          </div>
          {group.keys.map((key) => {
            const active = tab === key;
            const Icon = TAB_ICONS[key];
            const tone = dots?.[key];
            return (
              <button
                key={key}
                type="button"
                aria-current={active ? 'page' : undefined}
                onClick={() => {
                  onPick(key);
                }}
                style={{
                  ...mixins.listRow({ active }),
                  width: '100%',
                  border: 'none',
                  borderRadius: tokens.radiusControl,
                  color: active ? tokens.colorPrimary : tokens.textSecondary,
                  fontSize: tokens.text.control.size,
                  lineHeight: tokens.text.control.leading,
                  fontWeight: active
                    ? tokens.text.control.weightActive
                    : tokens.text.control.weight,
                  cursor: 'pointer',
                  gap: tokens.spaceSm,
                }}
              >
                <Icon style={{ fontSize: tokens.glyph.iconMd, flexShrink: 0 }} />
                <span
                  style={{
                    minWidth: 0,
                    overflow: 'hidden',
                    textOverflow: 'ellipsis',
                    whiteSpace: 'nowrap',
                  }}
                >
                  {TAB_LABELS[key]}
                </span>
                {tone !== undefined && (
                  <span
                    aria-hidden
                    style={{ ...mixins.statusDot(DOT_COLOR[tone]), marginLeft: 'auto' }}
                  />
                )}
              </button>
            );
          })}
        </div>
      ))}
      <div
        style={{
          padding: `${tokens.spaceSm} ${tokens.spaceMd} ${tokens.spaceXs}`,
          fontSize: tokens.text.badge.size,
          lineHeight: tokens.text.badge.leading,
          color: tokens.textTertiary,
        }}
      >
        云端与本地引擎随时切换，设置保存后对下一次任务生效。
      </div>
    </nav>
  );
}
