/** 概览五块的行件：每块一个组件，容器只管取数与动作（分件是为了每块都能单独读）。
 *
 * 口径都在 `overviewView`：这里只负责把它们摆出来，句子不在这里长。
 */
import { ArrowRightOutlined } from '@ant-design/icons';
import { Button } from 'antd';
import type { ReactElement, ReactNode } from 'react';
import type {
  NarrationPlan,
  OverviewStorylines,
  ProjectOverview,
  StoryCharacter,
} from '@dramaclip/protocol';
import { SkeletonLines } from '../../components/SkeletonLines';
import { StatusChip } from '../../components/StatusChip';
import { tokens } from '../../styles/theme';
import { castMeta, gapItems, genreView, narrativeView, progressLine, storylineItems } from './overviewView';

const LABEL = {
  fontSize: tokens.text.meta.size,
  lineHeight: tokens.text.meta.leading,
  color: tokens.textTertiary,
} as const;

const META = {
  fontSize: tokens.text.badge.size,
  lineHeight: tokens.text.badge.leading,
  color: tokens.textTertiary,
} as const;

const BODY = {
  fontSize: tokens.text.body.size,
  lineHeight: tokens.text.body.leading,
} as const;

/** 一行一块：左标签 72px，右内容自适应（窄窗口也不挤，标签不许换行）。 */
export function Row({ label, children }: { label: string; children: ReactNode }): ReactElement {
  return (
    <div
      style={{ display: 'grid', gridTemplateColumns: '72px minmax(0, 1fr)', gap: tokens.spaceMd }}
    >
      <span style={{ ...LABEL, whiteSpace: 'nowrap' }}>{label}</span>
      <div style={{ minWidth: 0 }}>{children}</div>
    </div>
  );
}

export function LoglineRow({
  data,
  generating,
  onGenerate,
  hero = false,
}: {
  data: ProjectOverview;
  generating: boolean;
  onGenerate: () => void;
  /** true=放在 Hero 里当主视觉（无 72px 标签列、字号更大）；false=旧的故事档案行形态。 */
  hero?: boolean;
}): ReactElement {
  const view = narrativeView(data.narrative);
  const empty = view.text === '';
  const body = (
    <div style={{ display: 'flex', alignItems: 'flex-start', gap: tokens.spaceSm }}>
      <div
        style={{
          flex: 1,
          minWidth: 0,
          fontSize: hero ? 16 : tokens.text.cardTitle.size,
          lineHeight: hero ? 1.6 : tokens.text.cardTitle.leading,
          fontWeight: generating ? tokens.text.body.weight : tokens.text.cardTitle.weight,
          color: empty ? tokens.textTertiary : tokens.textPrimary,
          display: '-webkit-box',
          WebkitLineClamp: hero ? 2 : 3,
          WebkitBoxOrient: 'vertical',
          overflow: 'hidden',
        }}
      >
        {generating ? '正在写…' : empty ? '还没有梗概' : view.text}
      </div>
      {view.actionLabel !== null && !generating && (
        <Button size="small" onClick={onGenerate}>
          {view.actionLabel}
        </Button>
      )}
    </div>
  );
  const basisBlock =
    view.basis !== '' ? (
      <div style={{ ...META, marginTop: tokens.spaceXs }}>{view.basis}</div>
    ) : null;
  if (hero) {
    return (
      <div className="dc-hero-logline">
        {body}
        {basisBlock}
      </div>
    );
  }
  return (
    <Row label="一句话">
      {body}
      {basisBlock}
    </Row>
  );
}

export function CastRow({ cast }: { cast: readonly StoryCharacter[] }): ReactElement {
  return (
    <Row label="关键人物">
      {cast.length === 0 ? (
        <div style={META}>还没有人物：先分析几集，人物表随分析长出来</div>
      ) : (
        <div
          style={{
            display: 'grid',
            gridTemplateColumns: 'repeat(3, minmax(0, 1fr))',
            gap: tokens.spaceMd,
          }}
        >
          {cast.map((character) => (
            <CastCell key={character.canonical} character={character} />
          ))}
        </div>
      )}
    </Row>
  );
}

/** 人物格：32 圆头像位（首字）+ 名字 + 集数角标；代称走次要色、不加粗——别让人以为已经认全。
 *
 *  代称的「未命名」是状态而不是说明文字（G2 五处之一）：换成 warning 芯片，同一套状态语法，
 *  扫一眼就能看出这条还没认人名；集数仍是普通副位文字。 */
function CastCell({ character }: { character: StoryCharacter }): ReactElement {
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceSm, minWidth: 0 }}>
      <span
        aria-hidden
        style={{
          width: 32,
          height: 32,
          flexShrink: 0,
          borderRadius: tokens.radiusChip,
          background: tokens.accentSoft,
          color: tokens.colorPrimary,
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
          fontSize: tokens.text.meta.size,
        }}
      >
        {character.canonical.slice(0, 1)}
      </span>
      <div style={{ display: 'flex', flexDirection: 'column', minWidth: 0 }}>
        <span
          data-testid="overview-cast-name"
          data-named={character.named ? 'true' : 'false'}
          style={{
            ...BODY,
            fontWeight: character.named ? tokens.text.body.weightActive : tokens.text.body.weight,
            color: character.named ? tokens.textPrimary : tokens.textSecondary,
            overflow: 'hidden',
            textOverflow: 'ellipsis',
            whiteSpace: 'nowrap',
          }}
        >
          {character.canonical}
        </span>
        {character.named ? (
          <span style={META}>{castMeta(character)}</span>
        ) : (
          <span style={{ ...META, display: 'inline-flex', alignItems: 'center', gap: tokens.spaceXs }}>
            <StatusChip tone="warning">未命名</StatusChip>
            {`${String(character.episodes.length)} 集`}
          </span>
        )}
      </div>
    </div>
  );
}

export function GenreRow({ data }: { data: ProjectOverview }): ReactElement {
  const genre = genreView(data);
  return (
    <Row label="题材">
      <div
        style={{ display: 'flex', alignItems: 'baseline', gap: tokens.spaceSm, flexWrap: 'wrap' }}
      >
        <span
          style={{ ...BODY, color: data.genre === null ? tokens.textTertiary : tokens.textPrimary }}
        >
          {genre.text}
        </span>
        <span style={META}>{genre.hint}</span>
      </div>
    </Row>
  );
}

export function ProgressRow({ data }: { data: ProjectOverview }): ReactElement {
  const gaps = gapItems(data);
  const total = data.project.episode_count;
  const done = data.project.analyzed_count ?? data.analyzed_numbers.length;
  const pct = total <= 0 ? 0 : Math.min(100, Math.round((done / total) * 100));
  return (
    <Row label="进度与缺口">
      <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceXs }}>
        <span style={{ ...BODY, color: tokens.textPrimary }}>{progressLine(data)}</span>
        {/* 进度条是「一眼看到还差多少」，不承载精确数字——数字在上面那行。 */}
        <div
          aria-hidden
          style={{
            height: 6,
            borderRadius: tokens.radiusChip,
            background: tokens.accentSoft,
            overflow: 'hidden',
          }}
        >
          <div
            style={{ width: `${String(pct)}%`, height: '100%', background: tokens.colorPrimary }}
          />
        </div>
        {gaps.length === 0 ? (
          <span style={META}>没有欠账：集数齐、档案新</span>
        ) : (
          gaps.map((gap) => (
            <span
              key={gap.text}
              style={{ display: 'flex', alignItems: 'flex-start', gap: tokens.spaceXs }}
            >
              <StatusChip tone={gap.tone}>{gap.tone === 'error' ? '坏了' : '欠账'}</StatusChip>
              <span style={{ ...META, color: tokens.textSecondary }}>{gap.text}</span>
            </span>
          ))
        )}
      </div>
    </Row>
  );
}

function StoryBasisHint({ archive }: { archive: OverviewStorylines | undefined }): ReactElement | null {
  if (archive?.state !== 'ready' || archive.items.length === 0) return null;
  const hint =
    archive.dialogue_basis === 'ocr_draft'
      ? 'OCR 字幕草稿：尚未完成声纹转写与角色归属，ASR 和命名完成后会自动升级。'
      : archive.dialogue_basis === 'mixed'
        ? '部分剧集仍只有 OCR 字幕草稿，完整转写完成后会自动刷新。'
        : null;
  if (hint === null) return null;
  return (
    <span style={{ ...META, color: tokens.colorWarning }}>{hint}</span>
  );
}

/** 故事线：优先展示项目级候选档案（分析批次收尾自动沉淀），旧后端/空档回落方案只读聚合。 */
export function StorylineRow({
  data,
  plans,
  generating = false,
  onGenerate,
}: {
  data: ProjectOverview;
  plans: readonly NarrationPlan[] | null;
  generating?: boolean;
  onGenerate?: (force: boolean) => void;
}): ReactElement {
  const archive = data.storylines;
  const candidates = archive?.state === 'ready' ? archive.items : [];
  const items = storylineItems(plans);
  const hasAny = candidates.length > 0 || items.length > 0;
  const renderAction = (): ReactElement | null => {
    if (onGenerate === undefined || archive?.state === 'unavailable') return null;
    return (
      <Button
        size="small"
        type="link"
        loading={generating}
        onClick={() => { onGenerate(hasAny || archive?.state === 'failed'); }}
      >
        {hasAny || archive?.state === 'failed' ? '重新生成' : '生成故事线'}
      </Button>
    );
  };
  return (
    <Row label="故事线">
      <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceXs }}>
        {archive?.state === 'failed' && candidates.length === 0 ? (
          <span style={{ ...META, color: tokens.errorText }}>
            {`故事线候选没生成成功：${archive.failure ?? '未给出原因'}`}
          </span>
        ) : null}
        {archive?.state === 'unavailable' ? (
          <span style={META}>还没配置模型，无法沉淀故事线候选；配置后可到规划生成现选线</span>
        ) : null}
        {archive?.state === 'empty' && items.length === 0 ? (
          <span style={META}>
            {data.analyzed_numbers.length === 0
              ? '还没有已分析的剧集：分析完这一批后会生成故事线候选'
              : '故事线候选还没生成：分析批次跑完会自动沉淀，也可点右侧「生成故事线」'}
          </span>
        ) : null}
        {archive?.stale === true && candidates.length > 0 ? (
          <span style={{ ...META, color: tokens.colorWarning }}>
            分析批次有更新，候选可能对不上新集——可点「重新生成」追平
          </span>
        ) : null}
        <StoryBasisHint archive={archive} />
        {candidates.length > 0 ? (
          candidates.map((item) => {
            const climax = item.climax?.quote ?? '';
            const ending = item.ending?.quote ?? '';
            const parts = [
              item.episodes.length > 0 ? `第${item.episodes.join('/')}集` : '',
              climax !== '' ? `爆点「${climax.length > 18 ? `${climax.slice(0, 18)}…` : climax}」` : '',
              ending !== '' ? `停在「${ending.length > 18 ? `${ending.slice(0, 18)}…` : ending}」` : '',
            ].filter((part) => part !== '');
            return (
              <div key={`${item.name}|${ending}`} style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
                <div style={{ display: 'flex', alignItems: 'baseline', gap: tokens.spaceSm, flexWrap: 'wrap' }}>
                  <span
                    style={{
                      ...BODY,
                      fontWeight: tokens.text.body.weightActive,
                      color: tokens.textPrimary,
                    }}
                  >
                    {item.name}
                  </span>
                  <span style={META}>{parts.join(' · ')}</span>
                </div>
                {item.reason !== '' ? <span style={META}>{item.reason}</span> : null}
              </div>
            );
          })
        ) : archive === undefined && plans === null ? (
          <span style={META}>方案账暂时取不到；可到规划生成页查看已有故事线</span>
        ) : archive === undefined && items.length === 0 ? (
          <span style={META}>还没有故事线：到规划生成选「纯原片剪辑」，选题会按故事线出片（不同角度不同线）</span>
        ) : null}
        {candidates.length === 0 && items.length > 0 ? (
          <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceXs }}>
            {items.map((item) => {
              const parts = [
                item.episodes.length > 0 ? `第${item.episodes.join('/')}集` : '',
                item.climax !== '' ? `爆点「${item.climax}」` : '',
                item.ending !== '' ? `停在「${item.ending}」` : '',
              ].filter((part) => part !== '');
              return (
                <div
                  key={item.key}
                  style={{ display: 'flex', alignItems: 'baseline', gap: tokens.spaceSm, flexWrap: 'wrap' }}
                >
                  <span
                    style={{
                      ...BODY,
                      fontWeight: tokens.text.body.weightActive,
                      color: tokens.textPrimary,
                    }}
                  >
                    {item.name}
                  </span>
                  <span style={META}>{parts.join(' · ')}</span>
                </div>
              );
            })}
          </div>
        ) : null}
        <div style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceSm }}>
          {renderAction()}
        </div>
      </div>
    </Row>
  );
}

export function NextStepRow({
  data,
  onNext,
}: {
  data: ProjectOverview;
  onNext: () => void;
}): ReactElement {
  return (
    <Row label="下一步">
      <div style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceMd }}>
        <Button type="primary" onClick={onNext}>
          {data.next_step.label}
          <ArrowRightOutlined style={{ fontSize: tokens.glyph.icon }} />
        </Button>
        <span style={META}>{data.next_step.reason}</span>
      </div>
    </Row>
  );
}

/** 读取中 / 读失败：说得清是哪一步坏了，并给一个重试（不弹窗）。
 *  读取中走骨架（三行灰块 + 一句说明），失败才出红字与重试——别让「还没读到」看起来像坏。 */
export function OverviewPlaceholder({
  error,
  onRetry,
}: {
  error: string | null;
  onRetry: () => void;
}): ReactElement {
  if (error === null) {
    return (
      <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceSm }}>
        <SkeletonLines rows={3} />
        <div style={LABEL}>读取中…</div>
      </div>
    );
  }
  return (
    <div>
      <div style={{ ...LABEL, color: tokens.colorError }}>{`概览没读出来：${error}`}</div>
      <Button size="small" style={{ marginTop: tokens.spaceSm }} onClick={onRetry}>
        重试
      </Button>
    </div>
  );
}
