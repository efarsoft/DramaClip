/** 勾选/推荐/聚焦/分组折叠状态与批量动作；批次变化时勾选重置为默认推荐。 */
import { useEffect, useRef, useState } from 'react';
import type { NarrationPlan } from '@dramaclip/protocol';
import { MODE_INFO } from '../../components/modeMeta';
import {
  copyVerdict,
  groupPlansByMode,
  recommendedIds,
  selectionStateOf,
  type PlanModeGroup,
  type SelectionState,
} from './planCards';

/** 分组排序沿用模式设置里的静态顺序；未知模式垫后（见 groupPlansByMode）。 */
const MODE_ORDER = MODE_INFO.map((item) => item.mode);

/** 勾选集合的纯翻转（选中→剔除，未选→追加）。 */
export const toggleId = (ids: string[], id: string): string[] =>
  ids.includes(id) ? ids.filter((x) => x !== id) : [...ids, id];

export function usePlanPicking(plans: NarrationPlan[], focusPlanId?: string | null) {
  const [picked, setPicked] = useState<string[]>([]);
  const [recommended, setRecommended] = useState<string[]>([]);
  const [activeId, setActiveId] = useState<string | null>(null);
  /** 折叠的模式分组；缺省全部展开（key=mode）。 */
  const [collapsed, setCollapsed] = useState<Record<string, boolean>>({});
  /** 深链定位只执行一次：轮询会反复刷新 plans 引用，不能因此抢用户当前焦点。 */
  const locatedRef = useRef<string | null>(null);

  useEffect(() => {
    if (!focusPlanId || locatedRef.current === focusPlanId) return;
    const target = plans.find((plan) => plan.id === focusPlanId);
    // 方案可能还在按批次加载，找不到时不标记，等下一次 plans 到达再定位。
    if (target === undefined) return;
    locatedRef.current = focusPlanId;
    setActiveId(focusPlanId);
    setCollapsed((prev) => (prev[target.narration_mode] === true
      ? { ...prev, [target.narration_mode]: false }
      : prev));
  }, [focusPlanId, plans]);

  // 默认推荐：每模式勾 2 条（有评分取前两名，无分取批次前两个可出片）——不用盲选
  useEffect(() => {
    const ids = recommendedIds(plans);
    setRecommended(ids);
    setPicked(ids);
  }, [plans]);

  // 按解说模式分组 + 三态批量选择；不可出片的方案不进全选/组选候选。
  const groups: PlanModeGroup[] = groupPlansByMode(plans, MODE_ORDER);
  const selectableIds = groups.flatMap((group) => group.selectableIds);
  const selectableSet = new Set(selectableIds);
  const allState: SelectionState = selectionStateOf(picked, selectableIds);

  const toggleAll = (): void => {
    setPicked((prev) => (allState === 'all'
      ? prev.filter((id) => !selectableSet.has(id))
      : Array.from(new Set([...prev, ...selectableIds]))));
  };

  const toggleGroup = (mode: string): void => {
    const group = groups.find((item) => item.mode === mode);
    if (group === undefined) return;
    const state = selectionStateOf(picked, group.selectableIds);
    const groupIds = new Set(group.selectableIds);
    setPicked((prev) => (state === 'all'
      ? prev.filter((id) => !groupIds.has(id))
      : Array.from(new Set([...prev, ...group.selectableIds]))));
  };

  /** 只保留「可出片且文案体检无结论项」的方案；体检有提示的不替用户勾选。 */
  const pickClean = (): void => {
    setPicked(
      plans
        .filter((plan) => selectableSet.has(plan.id) && copyVerdict(plan) === 'clean')
        .map((plan) => plan.id),
    );
  };

  const toggleCollapsed = (mode: string): void => {
    setCollapsed((prev) => ({ ...prev, [mode]: !prev[mode] }));
  };

  /** 左栏点卡片：同步聚焦中栏并翻转勾选。 */
  const toggleCard = (id: string): void => {
    setActiveId(id);
    setPicked((prev) => toggleId(prev, id));
  };

  /** 不可勾选但可强制导出的卡：只聚焦中栏，不改勾选。 */
  const focusCard = (id: string): void => {
    setActiveId(id);
  };

  return {
    picked, setPicked, recommended, activeId, collapsed, groups, selectableIds, allState,
    toggleAll, toggleGroup, pickClean, toggleCollapsed, toggleCard, focusCard,
  };
}
