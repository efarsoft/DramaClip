/** 提示词 tab：左列表 + 右详情 + 行级 diff（0.2.8 C 线，0.3.0 紧凑主从改版）。
 *
 * 不新路由、不新导航项：仍在文案中心的一个 tab 里左右分栏。列表负责「找哪条」，
 * 详情负责「读正文 / 看差异 / 编辑 / 重置」；保存与重置动作都在 usePrompts。
 */
import type { ReactElement } from 'react';
import { useMemo, useState } from 'react';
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

  // 搜索与「只看已改」分两层：分段计数只受搜索影响，不受当前分段自身过滤。
  const searched = useMemo(
    () => filterPrompts(prompts ?? [], query, false),
    [prompts, query],
  );
  const visible = useMemo(
    () => (onlyChanged ? searched.filter((info) => info.overridden) : searched),
    [searched, onlyChanged],
  );
  const changedCount = useMemo(
    () => searched.filter((info) => info.overridden).length,
    [searched],
  );

  // 选中项从「当前可见列表」派生：过滤把选中项滤掉时右栏跟着换，不会留上一条的内容
  const active = visible.find((info) => info.key === activeKey) ?? visible[0] ?? null;
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceLg }}>
      {prompts === null ? (
        <PageSection>加载中…</PageSection>
      ) : (
        <div style={{ display: 'flex', alignItems: 'flex-start', gap: tokens.spaceLg }}>
          <PromptList
            prompts={visible}
            activeKey={active === null ? null : active.key}
            query={query}
            onlyChanged={onlyChanged}
            totalCount={searched.length}
            changedCount={changedCount}
            onQuery={setQuery}
            onOnlyChanged={setOnlyChanged}
            onPick={setActiveKey}
          />
          <PageSection style={{ flex: 1, minWidth: 0 }}>
            {active === null ? (
              <NoMatch />
            ) : (
              // key 随条目变化：详情内的「当前/差异」分段与展开状态按条目重置。
              <PromptDetail
                key={active.key}
                info={active}
                onEdit={openEdit}
                onReset={reset}
              />
            )}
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
        清空搜索框，或切回「全部」分段。
      </span>
    </div>
  );
}
