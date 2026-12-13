/** 提示词 tab：左列表 + 右详情 + 行级 diff（0.2.8 C 线）。
 *
 * 0.2.7 把卡面从 prompt 原文换成人话摘要，解决「看到什么」；这一刀解决「找得到 + 看得出改了什么」：
 * 十张卡竖排没有过滤，改过的散在中间；想知道改成什么只能打开编辑框用默认值肉眼比。
 * 不新路由、不新导航项：仍在引擎中心同一个 tab 里左右分栏。
 */
import type { ReactElement } from 'react';
import { useMemo, useState } from 'react';
import type { PromptInfo } from '@dramaclip/protocol';
import { PageSection } from '../../components/layout/PageKit';
import { tokens } from '../../styles/theme';
import { filterPrompts } from './promptCatalog';
import { PromptDetail } from './PromptDetail';
import { PromptEditor } from './PromptEditor';
import { PromptList } from './PromptList';
import { usePrompts } from './usePrompts';

export function PromptsTab(): ReactElement {
  const { prompts, editing, openEdit, closeEdit, draft, setDraft, saving, saveError, save, reset } = usePrompts();
  const [query, setQuery] = useState('');
  const [onlyChanged, setOnlyChanged] = useState(false);
  const [activeKey, setActiveKey] = useState<string | null>(null);
  const visible = useMemo(
    () => filterPrompts(prompts ?? [], query, onlyChanged),
    [prompts, query, onlyChanged],
  );
  // 选中项从「当前可见列表」派生：过滤把选中项滤掉时右栏跟着换，不会留上一条的内容
  const active = visible.find((info) => info.key === activeKey) ?? visible[0] ?? null;
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceLg }}>
      <Hint />
      {prompts === null ? (
        <PageSection>加载中…</PageSection>
      ) : (
        <div style={{ display: 'flex', alignItems: 'flex-start', gap: tokens.spaceLg }}>
          <PromptList
            prompts={visible}
            activeKey={active === null ? null : active.key}
            query={query}
            onlyChanged={onlyChanged}
            onQuery={setQuery}
            onOnlyChanged={setOnlyChanged}
            onPick={setActiveKey}
          />
          <PageSection style={{ flex: 1, minWidth: 0 }}>
            {active === null ? <NoMatch /> : <Detail info={active} onEdit={openEdit} onReset={reset} />}
          </PageSection>
        </div>
      )}
      <PromptEditor
        editing={editing}
        draft={draft}
        saving={saving}
        saveError={saveError}
        onDraft={setDraft}
        onSave={() => {
          void save();
        }}
        onClose={closeEdit}
      />
    </div>
  );
}

/** 右栏只做一次转发：拆出来是为了让容器函数留在 120 行帽内。 */
function Detail({
  info,
  onEdit,
  onReset,
}: {
  info: PromptInfo;
  onEdit: (info: PromptInfo) => void;
  onReset: (info: PromptInfo) => void;
}): ReactElement {
  return <PromptDetail info={info} onEdit={onEdit} onReset={onReset} />;
}

/** 搜不到时的右栏：明写怎么退出这个空态，而不是留一片空白让用户以为加载失败了。 */
function NoMatch(): ReactElement {
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceSm }}>
      <span
        style={{
          fontSize: tokens.text.body.size,
          lineHeight: tokens.text.body.leading,
          color: tokens.textSecondary,
        }}
      >
        没有匹配的提示词
      </span>
      <span
        style={{
          fontSize: tokens.text.meta.size,
          lineHeight: tokens.text.meta.leading,
          color: tokens.textTertiary,
        }}
      >
        清空搜索框，或关掉左边「只看已修改」。
      </span>
    </div>
  );
}

/** tab 顶部使用说明。 */
function Hint(): ReactElement {
  return (
    <div style={{ fontSize: tokens.text.meta.size, lineHeight: tokens.text.meta.leading, color: tokens.textTertiary }}>
      这些指令喂给出片链路里的每一次 LLM 调用。改坏了一条，点「重置」立即回代码默认；
      保存后下一次出片生效，不影响已生成的成片。
    </div>
  );
}
