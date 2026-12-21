/**
 * 生效卡（Hero）：ASR / TTS / VL 共用同一块位、同一卡型。
 * 头部＝域图标 + 名称 / 「当前生效」药丸 / 状态徽章 + 一句现状副标题，
 * 右侧是引擎选择与主动作；参数网格与折叠说明在下方。
 * 卡上只出现两类事实——设置里的当前选择，和资产库对那个选择体检出的结论。
 */
import type { CSSProperties, ReactNode } from 'react';
import { tokens, layout } from '../../styles/theme';
import type { AssetState } from './assetState';
import { StateBadge, TonePill } from './AssetKit';

export interface ActiveProp {
  readonly label: string;
  readonly value: ReactNode;
}

export interface ActiveCardProps {
  domain: string;
  title: string;
  /** 无模型引擎（云端）时的说明，如「无需模型，需联网」。 */
  hint?: string;
  state: AssetState | null;
  stateNote?: string;
  progress?: number;
  /** 标题左侧的域线性图标（44 软底图标块）；不传则不占位。 */
  icon?: ReactNode;
  /** 是否在标题旁显示「当前生效」药丸；视觉轨关闭 / 尚未选引擎时传 false。默认显示。 */
  currentTag?: boolean;
  picker?: ReactNode;
  actions?: ReactNode;
  props: readonly ActiveProp[];
  /** 卡尾补语：只放该引擎的使用说明，不放结论性状态（状态归徽章）。 */
  footnote?: ReactNode;
  /** 给出标题时，长补语收进原生折叠区（默认收起）；不给则保持常显。 */
  footnoteLabel?: string;
}

export function ActiveEngineCard({
  domain,
  title,
  hint,
  state,
  stateNote,
  progress,
  icon,
  currentTag = true,
  picker,
  actions,
  props,
  footnote,
  footnoteLabel,
}: ActiveCardProps): React.ReactElement {
  // 无本地资产（云端 / 未选择）时副标题用 hint；有资产时用体检 / 下载结论。
  const subtitle = state === null ? (hint ?? '无需本地模型') : stateNote;
  return (
    <section
      aria-label={`${domain}当前引擎`}
      style={{
        background: tokens.bgContainer,
        border: `1px solid ${tokens.borderSecondary}`,
        borderRadius: tokens.radiusCard,
        boxShadow: tokens.shadowCard,
        padding: `${tokens.spaceLg} ${tokens.spaceLg} ${tokens.spaceMd}`,
      }}
    >
      <HeroTop
        title={title}
        state={state}
        progress={progress}
        icon={icon}
        currentTag={currentTag}
        subtitle={subtitle}
        picker={picker}
        actions={actions}
      />
      <PropGrid props={props} />
      {footnote !== undefined &&
        (footnoteLabel === undefined ? (
          <div style={footnoteStyle}>{footnote}</div>
        ) : (
          <details style={{ marginTop: tokens.spaceSm }}>
            <summary
              style={{
                cursor: 'pointer',
                userSelect: 'none',
                fontSize: tokens.text.badge.size,
                lineHeight: tokens.text.badge.leading,
                color: tokens.textSecondary,
              }}
            >
              {footnoteLabel}
            </summary>
            <div style={{ ...footnoteStyle, marginTop: tokens.spaceXs }}>{footnote}</div>
          </details>
        ))}
    </section>
  );
}

const footnoteStyle: CSSProperties = {
  marginTop: tokens.spaceSm,
  fontSize: tokens.text.badge.size,
  lineHeight: tokens.text.badge.leading,
  color: tokens.textTertiary,
};

function HeroTop({
  title,
  state,
  progress,
  icon,
  currentTag,
  subtitle,
  picker,
  actions,
}: {
  title: string;
  state: AssetState | null;
  progress?: number;
  icon?: ReactNode;
  currentTag: boolean;
  subtitle?: string;
  picker?: ReactNode;
  actions?: ReactNode;
}): React.ReactElement {
  return (
    <div
      style={{
        display: 'flex',
        alignItems: 'flex-start',
        gap: tokens.spaceMd,
        flexWrap: 'wrap',
      }}
    >
      {icon !== undefined && (
        <span
          aria-hidden
          style={{
            width: 44,
            height: 44,
            flex: 'none',
            display: 'grid',
            placeItems: 'center',
            borderRadius: tokens.radiusControl,
            background: tokens.accentSoft,
            border: `1px solid ${tokens.border}`,
            color: tokens.colorPrimary,
            fontSize: tokens.glyph.railIcon,
          }}
        >
          {icon}
        </span>
      )}
      <div style={{ minWidth: 0, flex: '1 1 300px' }}>
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: tokens.spaceSm,
            flexWrap: 'wrap',
          }}
        >
          <h2
            style={{
              margin: 0,
              fontSize: tokens.text.cardTitle.size,
              lineHeight: tokens.text.cardTitle.leading,
              fontWeight: 600,
              color: tokens.textPrimary,
            }}
          >
            {title}
          </h2>
          {currentTag && <TonePill tone="accent">当前生效</TonePill>}
          {state !== null && <StateBadge state={state} progress={progress} />}
        </div>
        {subtitle !== undefined && subtitle !== '' && (
          <div
            style={{
              marginTop: tokens.spaceXs,
              fontSize: tokens.text.badge.size,
              lineHeight: tokens.text.badge.leading,
              color: tokens.textTertiary,
            }}
          >
            {subtitle}
          </div>
        )}
      </div>
      {(picker !== undefined || actions !== undefined) && (
        <div
          style={{
            marginLeft: 'auto',
            display: 'flex',
            alignItems: 'center',
            gap: tokens.spaceSm,
            flexWrap: 'wrap',
            justifyContent: 'flex-end',
          }}
        >
          {picker}
          {actions}
        </div>
      )}
    </div>
  );
}

function PropGrid({ props }: { props: readonly ActiveProp[] }): React.ReactElement {
  return (
    <div
      style={{
        display: 'grid',
        gridTemplateColumns: 'repeat(auto-fit, minmax(150px, 1fr))',
        gap: tokens.spaceLg,
        marginTop: tokens.spaceLg,
        paddingTop: tokens.spaceLg,
        borderTop: `1px solid ${tokens.borderSecondary}`,
      }}
    >
      {props.map((prop) => (
        <div key={prop.label} style={{ minWidth: 0 }}>
          <span style={{ fontSize: tokens.text.badge.size, lineHeight: tokens.text.badge.leading, color: tokens.textTertiary }}>{prop.label}</span>
          <div
            style={{
              fontSize: tokens.text.meta.size,
              lineHeight: tokens.text.meta.leading,
              color: tokens.textSecondary,
              marginTop: layout.nudge.badgeTop,
              whiteSpace: 'nowrap',
              overflow: 'hidden',
              textOverflow: 'ellipsis',
            }}
          >
            {prop.value}
          </div>
        </div>
      ))}
    </div>
  );
}
