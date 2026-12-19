/**
 * 引擎中心·总览：开工就绪度（四环节流程 + 待修清单）→ 域现状 → 模型资产 + 运行环境入口。
 * 每张卡上的「就绪 / 待处理 / 未配置」都出自 workReadiness、attentionAssets 与 assetSummary，
 * 也就是 models.list + models.verify + engines.selftest + system.health 几份真实数据；
 * 域卡只给结论与落点，修复动作在待修清单行内与域内资产库里发生。
 */
import {
  AudioOutlined,
  EditOutlined,
  EyeOutlined,
  PlayCircleOutlined,
  RightOutlined,
  SoundOutlined,
  ToolOutlined,
} from '@ant-design/icons';
import type { ReactElement, ReactNode } from 'react';
import { useNavigate } from 'react-router-dom';
import type { ModelInfo, SelftestResults } from '@dramaclip/protocol';
import { tokens } from '../../styles/theme';
import { mixins } from '../../styles/mixins';
import type { SettingsMap } from './EnginesPage';
import {
  type EngineTab,
  type Reports,
  type AttentionAsset,
  assetSummary,
  attentionAssets,
  formatBytes,
} from './assetState';
import type { ReadinessStep } from './workReadiness';
import { workReadiness } from './workReadiness';
import { SectionCard, TonePill, type PillTone } from './AssetKit';
import { ReadinessCard } from './ReadinessCard';

/** 容量分布里的域 key → 中文名（与原型「语音 / 配音 / 视觉 / 配乐」一致）。 */
const BYTE_KIND_LABEL: Readonly<Record<string, string>> = {
  asr: '语音',
  tts: '配音',
  vision: '视觉',
  music: '配乐',
  llm: '文案',
};

/** 总览 tab。 */
export function OverviewTab({
  models,
  settings,
  reports,
  selftests,
  ffmpegVersion,
  onChanged,
  onVerify,
  llmConfigActive,
}: {
  models: readonly ModelInfo[];
  settings: SettingsMap;
  reports: Reports;
  selftests?: SelftestResults;
  ffmpegVersion: string;
  onChanged: () => void;
  onVerify: (modelId: string) => void;
  llmConfigActive: boolean;
}): ReactElement {
  const navigate = useNavigate();
  const steps = workReadiness({ models, reports, selftests, settings, ffmpegVersion, llmConfigActive });
  const attention = attentionAssets(models, reports, selftests);
  const attentionCount = (tab: EngineTab): number =>
    attention.filter((item: AttentionAsset) => item.tab === tab).length;
  const go = (tab: EngineTab): void => {
    void navigate(`/engines/${tab}`);
  };
  const openPath = (path: string): void => {
    void navigate(path);
  };
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceLg }}>
      <ReadinessCard
        steps={steps}
        models={models}
        reports={reports}
        selftests={selftests}
        onGo={go}
        onChanged={onChanged}
        onVerify={onVerify}
      />
      <DomainCards steps={steps} attentionCount={attentionCount} onOpenPath={openPath} />
      <div
        style={{
          display: 'grid',
          gridTemplateColumns: 'repeat(auto-fit, minmax(340px, 1fr))',
          gap: tokens.spaceLg,
          alignItems: 'stretch',
        }}
      >
        <AssetSummaryCard models={models} reports={reports} />
        <RuntimeEntryCard onOpen={() => { openPath('/engines/runtime'); }} />
      </div>
    </div>
  );
}

interface DomainMeta {
  readonly key: string;
  readonly name: string;
  readonly icon: ReactNode;
  readonly tab?: EngineTab;
  /** 无就绪环节的可选域（VL/BGM）使用固定说明与中性徽章。 */
  readonly note?: string;
  /** 整卡落点；缺省走引擎域 tab，BGM 主动作已迁到资源库生成抽屉。 */
  readonly path?: string;
  readonly cta: { idle: string; blocked?: string };
}

const DOMAINS: readonly DomainMeta[] = [
  {
    key: 'asr',
    name: '语音识别 ASR',
    icon: <AudioOutlined />,
    tab: 'asr',
    cta: { idle: '去调整', blocked: '去处理' },
  },
  {
    key: 'llm',
    name: '文案 LLM',
    icon: <EditOutlined />,
    tab: 'llm',
    cta: { idle: '去调整', blocked: '去配置' },
  },
  {
    key: 'tts',
    name: '配音 TTS',
    icon: <SoundOutlined />,
    tab: 'tts',
    cta: { idle: '去调整', blocked: '去处理' },
  },
  {
    key: 'vision',
    name: '画面理解 VL',
    icon: <EyeOutlined />,
    tab: 'vision',
    note: '未启用本地视觉档；可接云端多模态端点或下载本地运行时',
    cta: { idle: '去看看' },
  },
  {
    key: 'music',
    name: '配乐 BGM',
    icon: <PlayCircleOutlined />,
    note: '本地 ACE-Step 或云端 Fun-Music；曲库在资源库管理',
    path: '/assets/bgm?generate=1',
    cta: { idle: '去生成' },
  },
];

/** 五域现状卡：徽章给结论、灰字给现状、CTA 给落点；点击落到对应页面。 */
function DomainCards({
  steps,
  attentionCount,
  onOpenPath,
}: {
  steps: readonly ReadinessStep[];
  attentionCount: (tab: EngineTab) => number;
  onOpenPath: (path: string) => void;
}): ReactElement {
  const stepOf = (key: string): ReadinessStep | undefined =>
    steps.find((step) => step.key === key);
  return (
    <div
      style={{
        display: 'grid',
        gridTemplateColumns: 'repeat(auto-fit, minmax(176px, 1fr))',
        gap: tokens.spaceMd,
      }}
    >
      {DOMAINS.map((domain) => {
        const step = domain.tab === undefined ? undefined : stepOf(domain.tab);
        const blocked = step !== undefined && !step.ok;
        const badge = domainBadge(domain, step, attentionCount);
        const detail = step?.detail ?? domain.note ?? '—';
        const cta = blocked && domain.cta.blocked !== undefined ? domain.cta.blocked : domain.cta.idle;
        const path = domain.path ?? `/engines/${domain.tab ?? ''}`;
        return (
          <DomainCard
            key={domain.key}
            name={domain.name}
            icon={domain.icon}
            badge={badge}
            detail={detail}
            cta={cta}
            onOpen={() => {
              onOpenPath(path);
            }}
          />
        );
      })}
    </div>
  );
}

function domainBadge(
  domain: DomainMeta,
  step: ReadinessStep | undefined,
  attentionCount: (tab: EngineTab) => number,
): { text: string; tone: PillTone; dot: boolean } {
  if (domain.tab === undefined || step === undefined) {
    return { text: '可选', tone: 'neutral', dot: false };
  }
  if (step.ok) return { text: '就绪', tone: 'ok', dot: true };
  if (domain.tab === 'llm') return { text: '未配置', tone: 'bad', dot: true };
  const count = attentionCount(domain.tab);
  return {
    text: count > 0 ? `${String(count)} 项待修` : '待处理',
    tone: 'warn',
    dot: true,
  };
}

function DomainCard({
  name,
  icon,
  badge,
  detail,
  cta,
  onOpen,
}: {
  name: string;
  icon: ReactNode;
  badge: { text: string; tone: PillTone; dot: boolean };
  detail: string;
  cta: string;
  onOpen: () => void;
}): ReactElement {
  return (
    <SectionCard onClick={onOpen} label={`打开${name}`}>
      <div
        style={{
          display: 'flex',
          flexDirection: 'column',
          gap: tokens.spaceSm,
          height: '100%',
          minWidth: 0,
        }}
      >
        <DomainIcon>{icon}</DomainIcon>
        <div style={{ flex: 1, minWidth: 0, width: '100%', display: 'flex', flexDirection: 'column' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceSm, flexWrap: 'wrap' }}>
            <span
              title={name}
              style={{
                fontSize: tokens.text.control.size,
                lineHeight: tokens.text.control.leading,
                fontWeight: 600,
                color: tokens.textPrimary,
                whiteSpace: 'nowrap',
                overflow: 'hidden',
                textOverflow: 'ellipsis',
              }}
            >
              {name}
            </span>
            <TonePill tone={badge.tone} dot={badge.dot}>
              {badge.text}
            </TonePill>
          </div>
          <div
            title={detail}
            style={{
              marginTop: tokens.spaceXs,
              fontSize: tokens.text.badge.size,
              lineHeight: tokens.text.badge.leading,
              color: tokens.textTertiary,
              display: '-webkit-box',
              WebkitLineClamp: 2,
              WebkitBoxOrient: 'vertical',
              overflow: 'hidden',
            }}
          >
            {detail}
          </div>
          <div
            style={{
              marginTop: 'auto',
              paddingTop: tokens.spaceSm,
              display: 'flex',
              alignItems: 'center',
              gap: tokens.spaceXs,
              fontSize: tokens.text.badge.size,
              lineHeight: tokens.text.badge.leading,
              color: tokens.colorPrimary,
            }}
          >
            {cta}
            <RightOutlined style={{ fontSize: tokens.glyph.icon }} />
          </div>
        </div>
      </div>
    </SectionCard>
  );
}

/** 原型域卡图标为裸线性图标，不铺底色块，避免与标题徽章抢色。 */
function DomainIcon({ children }: { children: ReactNode }): ReactElement {
  return (
    <span
      style={{
        color: tokens.textSecondary,
        fontSize: tokens.glyph.railIcon,
        lineHeight: 1,
        display: 'inline-flex',
        flexShrink: 0,
      }}
    >
      {children}
    </span>
  );
}

/** 模型资产：装了几件、占多少盘、几件待修、几件储备，外加容量条与分域字节。 */
function AssetSummaryCard({
  models,
  reports,
}: {
  models: readonly ModelInfo[];
  reports: Reports;
}): ReactElement {
  const summary = assetSummary(models, reports);
  const ratio = summary.total > 0 ? Math.round((summary.installed / summary.total) * 100) : 0;
  const distribution = summary.bytesByKind
    .map((item) => `${BYTE_KIND_LABEL[item.kind] ?? item.kind} ${formatBytes(item.bytes)}`)
    .join(' · ');
  const cells: readonly { label: string; value: string; color: string }[] = [
    {
      label: '已装 / 清单',
      value: `${String(summary.installed)} / ${String(summary.total)}`,
      color: tokens.textPrimary,
    },
    { label: '磁盘实占', value: formatBytes(summary.bytes), color: tokens.textPrimary },
    {
      label: '不完整',
      value: String(summary.incomplete),
      color: summary.incomplete > 0 ? tokens.colorError : tokens.textPrimary,
    },
    {
      label: '引擎未接入（储备）',
      value: String(summary.reserve),
      color: summary.reserve > 0 ? tokens.colorWarning : tokens.textPrimary,
    },
  ];
  return (
    <SectionCard>
      <div style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceSm }}>
        <span style={mixins.sectionBar()} />
        <span
          style={{
            fontSize: tokens.text.body.size,
            lineHeight: tokens.text.body.leading,
            fontWeight: 600,
            color: tokens.textPrimary,
          }}
        >
          模型资产
        </span>
        <span style={{ fontSize: tokens.text.badge.size, lineHeight: tokens.text.badge.leading, color: tokens.textTertiary }}>
          按落盘真实字节统计
        </span>
      </div>
      <div
        style={{
          display: 'flex',
          gap: tokens.space3xl,
          marginTop: tokens.spaceLg,
          flexWrap: 'wrap',
        }}
      >
        {cells.map((cell) => (
          <div key={cell.label} style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceXs, minWidth: 72 }}>
            <span
              style={{
                fontSize: tokens.text.metric.size,
                lineHeight: tokens.text.metric.leading,
                fontWeight: tokens.text.metric.weight,
                color: cell.color,
              }}
            >
              {cell.value}
            </span>
            <span style={{ fontSize: tokens.text.badge.size, lineHeight: tokens.text.badge.leading, color: tokens.textTertiary }}>
              {cell.label}
            </span>
          </div>
        ))}
      </div>
      <div
        aria-hidden
        style={{
          marginTop: tokens.spaceLg,
          height: tokens.spaceXs,
          borderRadius: tokens.radiusChip,
          background: tokens.bgInput,
          overflow: 'hidden',
        }}
      >
        <div
          style={{
            width: `${String(ratio)}%`,
            height: '100%',
            background: tokens.gradientAccent,
          }}
        />
      </div>
      {distribution !== '' && (
        <div
          style={{
            marginTop: tokens.spaceSm,
            fontSize: tokens.text.badge.size,
            lineHeight: tokens.text.badge.leading,
            color: tokens.textTertiary,
          }}
        >
          {distribution}
        </div>
      )}
    </SectionCard>
  );
}

/** 总览只留统一入口；具体探测、安装与修复全部收在运行环境页。 */
function RuntimeEntryCard({ onOpen }: { onOpen: () => void }): ReactElement {
  return (
    <SectionCard onClick={onOpen} label="打开运行环境">
      <div style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceMd, height: '100%' }}>
        <DomainIcon>
          <ToolOutlined />
        </DomainIcon>
        <div style={{ flex: 1, minWidth: 0 }}>
          <div
            style={{
              fontSize: tokens.text.body.size,
              lineHeight: tokens.text.body.leading,
              fontWeight: 600,
              color: tokens.textPrimary,
            }}
          >
            运行环境
          </div>
          <div
            style={{
              fontSize: tokens.text.badge.size,
              lineHeight: tokens.text.badge.leading,
              color: tokens.textTertiary,
              marginTop: tokens.spaceXs,
            }}
          >
            GPU / CUDA、语音、视觉与配乐运行时统一检测、安装与修复。
          </div>
        </div>
        <span
          style={{
            display: 'inline-flex',
            alignItems: 'center',
            gap: tokens.spaceXs,
            color: tokens.colorPrimary,
            fontSize: tokens.text.badge.size,
            flexShrink: 0,
          }}
        >
          打开 <RightOutlined style={{ fontSize: tokens.glyph.icon }} />
        </span>
      </div>
    </SectionCard>
  );
}
