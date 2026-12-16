/**
 * 引擎中心·总览：开工就绪度（四环节流程 + 待修清单）→ 域现状 → 运行环境入口 + 模型资产。
 * 每张卡上的「就绪 / 缺模型 / 不完整」都出自 workReadiness 与 assetState，
 * 也就是 models.list + models.verify + system.health 三份真实数据；
 * 域卡只给结论与落点，修复动作在待修清单行内与域内资产库里发生。
 */
import { InfoCircleOutlined, AudioOutlined, EditOutlined, PlayCircleOutlined, RightOutlined, SoundOutlined } from '@ant-design/icons';
import { Button, Popover } from 'antd';
import type { ReactElement, ReactNode } from 'react';
import { useNavigate } from 'react-router-dom';
import type { ModelInfo, SelftestResults } from '@dramaclip/protocol';
import { tokens } from '../../styles/theme';
import { mixins } from '../../styles/mixins';
import type { SettingsMap } from './EnginesPage';
import {
  type DomainStats,
  type EngineTab,
  type Reports,
  assetSummary,
  domainStats,
  formatBytes,
} from './assetState';
import type { ReadinessStep } from './workReadiness';
import { workReadiness } from './workReadiness';
import { SectionCard } from './AssetKit';
import { ReadinessCard } from './ReadinessCard';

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
  const go = (tab: EngineTab): void => {
    void navigate(`/engines/${tab}`);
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
      <DomainCards steps={steps} models={models} reports={reports} onGo={go} />
      <RuntimeEntryCard onGo={() => { void navigate('/engines/runtime'); }} />
      <AssetSummaryCard models={models} reports={reports} />
    </div>
  );
}

/** 四域现状卡：结论来自就绪度环节 + 域内资产统计，点击落到对应 tab。 */
function DomainCards({
  steps,
  models,
  reports,
  onGo,
}: {
  steps: readonly ReadinessStep[];
  models: readonly ModelInfo[];
  reports: Reports;
  onGo: (tab: EngineTab) => void;
}): ReactElement {
  const stepOf = (key: ReadinessStep['key']): ReadinessStep | undefined =>
    steps.find((step) => step.key === key);
  const domains: readonly {
    tab: EngineTab;
    name: string;
    icon: ReactNode;
    step?: ReadinessStep;
    stats?: DomainStats;
    optionalNote?: string;
  }[] = [
    { tab: 'asr', name: '语音识别 ASR', icon: <AudioOutlined />, step: stepOf('asr'), stats: domainStats(models, reports, 'asr') },
    { tab: 'tts', name: '配音 TTS', icon: <SoundOutlined />, step: stepOf('tts'), stats: domainStats(models, reports, 'tts') },
    { tab: 'llm', name: '文案 LLM', icon: <EditOutlined />, step: stepOf('llm') },
    { tab: 'music', name: '配乐 BGM', icon: <PlayCircleOutlined />, stats: domainStats(models, reports, 'music'), optionalNote: '可选 · 本地 ACE-Step 或云端 Fun-Music' },
  ];
  return (
    <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(260px, 1fr))', gap: tokens.spaceLg }}>
      {domains.map((domain) => (
        <DomainCard
          key={domain.tab}
          name={domain.name}
          icon={domain.icon}
          step={domain.step}
          stats={domain.stats}
          optionalNote={domain.optionalNote}
          onGo={() => {
            onGo(domain.tab);
          }}
        />
      ))}
    </div>
  );
}

/** 总览只留统一入口；具体探测、安装与修复全部收在运行环境页。 */
function RuntimeEntryCard({ onGo }: { onGo: () => void }): ReactElement {
  return (
    <SectionCard onClick={onGo} label="打开运行环境">
      <div style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceMd }}>
        <div style={{ flex: 1, minWidth: 0 }}>
          <div style={{ fontSize: tokens.text.body.size, fontWeight: 600, color: tokens.textPrimary }}>运行环境</div>
          <div style={{ fontSize: tokens.text.meta.size, color: tokens.textTertiary }}>
            GPU / CUDA、本地智能运行时、视觉 llama.cpp、配乐 ACE-Step 统一检测、安装与修复。
          </div>
        </div>
        <span style={{ display: 'inline-flex', alignItems: 'center', gap: tokens.spaceXs, color: tokens.colorPrimary }}>
          打开运行环境 <RightOutlined />
        </span>
      </div>
    </SectionCard>
  );
}

function DomainCard({
  name,
  icon,
  step,
  stats,
  optionalNote,
  onGo,
}: {
  name: string;
  icon: ReactNode;
  step: ReadinessStep | undefined;
  stats: DomainStats | undefined;
  optionalNote?: string;
  onGo: () => void;
}): ReactElement {
  const ok = step?.ok ?? false;
  const optional = optionalNote !== undefined && step === undefined;
  const tint = optional ? tokens.colorPrimary : ok ? tokens.colorSuccess : tokens.colorWarning;
  const detail = step?.detail ?? optionalNote ?? '—';
  return (
    <SectionCard onClick={onGo} label={`打开${name}资产库`}>
      <div style={{ display: 'flex', gap: tokens.spaceMd, height: '100%' }}>
        <DomainIcon>{icon}</DomainIcon>
        <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceXs, minWidth: 0, flex: 1 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceSm, minWidth: 0 }}>
            <span
              style={{
                fontSize: tokens.text.body.size,
                lineHeight: tokens.text.body.leading,
                fontWeight: 600,
                color: tokens.textPrimary,
                flex: '1 1 auto',
                minWidth: 0,
                whiteSpace: 'nowrap',
                overflow: 'hidden',
                textOverflow: 'ellipsis',
              }}
            >
              {name}
            </span>
            {stats !== undefined && (
              <span
                style={{
                  fontSize: tokens.text.badge.size,
                  lineHeight: tokens.text.badge.leading,
                  color: tokens.textTertiary,
                  whiteSpace: 'nowrap',
                  flexShrink: 0,
                }}
              >
                {`${String(stats.wired)} 可用`}
                {stats.incomplete > 0 ? ` · ${String(stats.incomplete)} 待修` : ''}
              </span>
            )}
            <span style={{ ...mixins.statusDot(tint), flexShrink: 0 }} />
          </div>
          <div
            style={{
              fontSize: tokens.text.meta.size,
              lineHeight: tokens.text.meta.leading,
              color: tint,
              minWidth: 0,
              whiteSpace: 'nowrap',
              overflow: 'hidden',
              textOverflow: 'ellipsis',
            }}
            title={detail}
          >
            {detail}
          </div>
          <div
            style={{
              marginTop: 'auto',
              display: 'flex',
              alignItems: 'center',
              gap: tokens.spaceXs,
              fontSize: tokens.text.meta.size,
              lineHeight: tokens.text.meta.leading,
              color: tokens.colorPrimary,
            }}
          >
            {optional || ok ? '去调整' : step?.key === 'llm' ? '去配置' : '去处理'}
            <RightOutlined style={{ fontSize: tokens.glyph.icon }} />
          </div>
        </div>
      </div>
    </SectionCard>
  );
}

function DomainIcon({ children }: { children: ReactNode }): ReactElement {
  return (
    <span
      style={{
        width: 38,
        height: 38,
        borderRadius: tokens.radiusControl,
        background: tokens.accentSoft,
        color: tokens.colorPrimary,
        fontSize: tokens.glyph.chipIcon,
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        flexShrink: 0,
      }}
    >
      {children}
    </span>
  );
}

/** 模型资产：装了几件、占多少盘、几件待修、几件还是储备。 */
function AssetSummaryCard({
  models,
  reports,
}: {
  models: readonly ModelInfo[];
  reports: Reports;
}): ReactElement {
  const summary = assetSummary(models, reports);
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
      label: '引擎未接入',
      value: String(summary.reserve),
      color: summary.reserve > 0 ? tokens.colorWarning : tokens.textPrimary,
    },
  ];
  return (
    <SectionCard>
      <div style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceXs }}>
        <span style={{ fontSize: tokens.text.body.size, lineHeight: tokens.text.body.leading, fontWeight: 600, color: tokens.textPrimary }}>模型资产</span>
        <Popover
          title="统计口径"
          content={
            <div style={{ maxWidth: 300, fontSize: tokens.text.badge.size, lineHeight: tokens.text.badge.leading, color: tokens.textSecondary }}>
              磁盘实占按落盘文件的真实字节统计，与清单标称体积不是一回事；逐件判据在域内资产库的「体检」里。
            </div>
          }
        >
          <Button
            type="text"
            size="small"
            aria-label="模型资产统计口径"
            icon={<InfoCircleOutlined />}
            style={{ color: tokens.textTertiary }}
          />
        </Popover>
      </div>
      <div style={{ display: 'flex', gap: tokens.space2xl, marginTop: tokens.spaceMd, flexWrap: 'wrap' }}>
        {cells.map((cell) => (
          <div key={cell.label} style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceXs }}>
            <span style={{ fontSize: tokens.text.body.size, lineHeight: tokens.text.body.leading, fontWeight: 600, color: cell.color }}>{cell.value}</span>
            <span style={{ fontSize: tokens.text.badge.size, lineHeight: tokens.text.badge.leading, color: tokens.textTertiary }}>{cell.label}</span>
          </div>
        ))}
      </div>
    </SectionCard>
  );
}
