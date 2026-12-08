/** 剧集档案块：一行状态 + 一个「生成/重算」按钮，自己负责读、算、提示。
 *
 * 放在人物卡里而不是单开一页：档案的第一件事就是「谁是谁」，人物映射一变它就过期；
 * 两者挨着，改完名字顺手就能重算，用户不用记住另一处入口。
 */
import { App as AntdApp, Button } from 'antd';
import type { ReactElement } from 'react';
import { tokens } from '../../styles/theme';
import { storyBibleNote, useStoryBible } from './storyBible';

const META = {
  fontSize: tokens.text.meta.size,
  lineHeight: tokens.text.meta.leading,
} as const;

export function StoryBibleBlock({ projectId }: { projectId: string }): ReactElement {
  const { message } = AntdApp.useApp();
  const bible = useStoryBible(projectId);

  const rebuild = async (): Promise<void> => {
    try {
      await bible.rebuild();
      message.success('档案已按当前转写重算');
    } catch (error) {
      message.error(`档案没生成：${String(error)}`);
    }
  };

  return (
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
  );
}
