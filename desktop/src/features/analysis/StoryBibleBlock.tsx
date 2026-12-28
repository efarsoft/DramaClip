/** 剧集档案块：一行状态 + 一个「生成/重算」按钮，自己负责读、算、提示。
 *
 * 放在人物卡里而不是单开一页：档案的第一件事就是「谁是谁」，人物映射一变它就过期；
 * 两者挨着，改完名字顺手就能重算，用户不用记住另一处入口。
 */
import { App as AntdApp, Button } from 'antd';
import type { ReactElement } from 'react';
import type { StoryCharacterClue } from '@dramaclip/protocol';
import { tokens } from '../../styles/theme';
import { storyBibleNote, useStoryBible } from './storyBible';

const META = {
  fontSize: tokens.text.meta.size,
  lineHeight: tokens.text.meta.leading,
} as const;

const CHIP = {
  maxWidth: '100%',
  padding: `${tokens.spaceXs} ${tokens.spaceSm}`,
  borderRadius: tokens.radiusChip,
  border: `1px solid ${tokens.borderSecondary}`,
  color: tokens.textSecondary,
  background: tokens.bgInput,
  fontSize: tokens.text.badge.size,
  lineHeight: tokens.text.badge.leading,
  cursor: 'help',
} as const;

function clueTitle(clue: StoryCharacterClue): string {
  const evidence = clue.evidence
    .map((item) => `第${String(item.episode)}集 ${item.start.toFixed(1)}s：${item.text}`)
    .join('\n');
  const basis = clue.basis === 'subtitle_prefix' ? '字幕行首标签' : '反复出现的称谓';
  return `${basis}；仅作人物线索，不代表说话人归属。\n${evidence}`;
}

function CharacterClueTags({
  clues,
}: {
  clues: readonly StoryCharacterClue[];
}): ReactElement | null {
  if (clues.length === 0) return null;
  return (
    <div style={{ marginTop: tokens.spaceSm }}>
      <div style={{ ...META, color: tokens.textTertiary, marginBottom: tokens.spaceXs }}>
        字幕人物线索（ASR 命名前的弱证据，不会自动绑定说话人）
      </div>
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: tokens.spaceXs }}>
        {clues.slice(0, 8).map((clue) => (
          <span key={`${clue.basis}-${clue.name}`} style={CHIP} title={clueTitle(clue)}>
            {clue.name} · {clue.episodes.slice(0, 4).join('/')}
            {clue.episodes.length > 4 ? '+' : ''}集 · {clue.count}次
          </span>
        ))}
      </div>
    </div>
  );
}

export function StoryBibleBlock({ projectId }: { projectId: string }): ReactElement {
  const { message } = AntdApp.useApp();
  const bible = useStoryBible(projectId);
  const clues = bible.state?.payload?.character_clues ?? [];

  const rebuild = async (): Promise<void> => {
    try {
      await bible.rebuild();
      message.success('档案已按当前转写重算');
    } catch (error) {
      message.error(`档案没生成：${String(error)}`);
    }
  };

  return (
    <div>
      <div style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceSm }}>
        <span
          style={{
            ...META,
            color: bible.state?.stale === true ? tokens.colorWarning : tokens.textSecondary,
            flex: 1,
          }}
        >
          {storyBibleNote(bible.state)}
        </span>
        <Button
          size="small"
          loading={bible.running}
          onClick={() => {
            void rebuild();
          }}
        >
          {bible.state?.present === true ? '重算档案' : '生成档案'}
        </Button>
      </div>
      <CharacterClueTags clues={clues} />
    </div>
  );
}
