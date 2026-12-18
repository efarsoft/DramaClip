/** 剧库专用的单行步骤轨：把四枚带底的阶段 chip 压成「点 + 短词 + 连线」。
 *
 * 词汇/颜色/顺序仍与工作台矩阵、StageMicro 同源（STAGE_ORDER / STATE_COLOR /
 * TONE_META），只是剧库海报卡与列表行用更省高度的排版；阶段全称与状态走
 * title，悬停可读，也不丢「未知=缺账」这一档语义。
 */
import { Fragment, type ReactElement } from 'react';
import { tokens } from '../../styles/theme';
import { STATE_COLOR, TONE_META } from '../stages/stageColors';
import {
  STAGE_ORDER,
  STAGE_WORDS,
  type BlockNote,
  type StageKey,
  type StageMap,
  type StageState,
} from '../stages/stageState';

/** 卡宽有限，剧库轨用两字短词；全称仍保留在 title 与共享词表里。 */
const SHORT_WORDS: Readonly<Record<StageKey, string>> = {
  intake: '素材',
  analysis: '分析',
  planning: '规划',
  export: '出片',
};

const STATE_WORDS: Readonly<Record<StageState, string>> = {
  idle: '未开始',
  active: '进行中',
  done: '已完成',
  stale: '已过期',
  unknown: '状态未知',
};

export function DramaStepRail({
  stages,
  note,
}: {
  readonly stages: StageMap;
  /** 当前卡点：命中阶段改用 note 的 tone 色，其余灯照常。 */
  readonly note?: BlockNote | null;
}): ReactElement {
  return (
    <div
      role="group"
      aria-label="制作阶段"
      style={{
        display: 'flex',
        alignItems: 'center',
        height: 18,
        flexWrap: 'nowrap',
        overflow: 'hidden',
      }}
    >
      {STAGE_ORDER.map((key, index) => {
        const state = stages[key];
        const blockedTone = note?.stage === key ? note.tone : null;
        const color = blockedTone !== null ? TONE_META[blockedTone].color : STATE_COLOR[state];
        // idle = 空心点；unknown = 灰实心点：灰要看得见是「不知道」，不是「还没开始」。
        const hollow = state === 'idle' && blockedTone === null;
        const emphasized = blockedTone !== null || state === 'active';
        return (
          <Fragment key={key}>
            <span
              title={`${STAGE_WORDS[key]}：${STATE_WORDS[state]}`}
              style={{
                display: 'inline-flex',
                alignItems: 'center',
                gap: 4,
                color,
                fontSize: tokens.text.badge.size,
                lineHeight: tokens.text.badge.leading,
                fontWeight: emphasized ? 600 : 400,
                whiteSpace: 'nowrap',
              }}
            >
              <span
                style={{
                  width: 7,
                  height: 7,
                  borderRadius: tokens.radiusChip,
                  flex: 'none',
                  background: hollow ? 'transparent' : color,
                  border: `1.5px solid ${color}`,
                }}
              />
              {SHORT_WORDS[key]}
            </span>
            {index < STAGE_ORDER.length - 1 && (
              <span
                style={{
                  width: 8,
                  height: 1.5,
                  margin: '0 4px',
                  flex: 'none',
                  borderRadius: tokens.radiusDot,
                  background: stages[key] === 'done' ? tokens.colorSuccess : tokens.borderSecondary,
                }}
              />
            )}
          </Fragment>
        );
      })}
    </div>
  );
}
