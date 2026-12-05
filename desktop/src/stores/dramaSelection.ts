import { create } from 'zustand';

/** 单剧勾选集（壳级 store，卷二 §6.5：从分析页 useState 提出来）。
 * 提升的唯一收益 = 跨页导航（分析 ↔ 出片）与作业完成刷新后保住勾选。
 * 红线：出片取材池由服务端硬取全部已完成集，勾选集不驱动出片取材——
 * 界面文案不得假装「勾选出片」。 */
interface DramaSelectionState {
  projectId: string | null;
  episodeIds: readonly string[];
  setSelection: (projectId: string, episodeIds: readonly string[]) => void;
  toggleEpisode: (projectId: string, episodeId: string, checked: boolean) => void;
}

export const useDramaSelectionStore = create<DramaSelectionState>((set) => ({
  projectId: null,
  episodeIds: [],
  setSelection: (projectId, episodeIds) => {
    set({ projectId, episodeIds });
  },
  toggleEpisode: (projectId, episodeId, checked) => {
    set((state) => {
      // 换剧即换勾选集：旧剧的选择对新剧没有意义
      const current = state.projectId === projectId ? state.episodeIds : [];
      if (checked) {
        return {
          projectId,
          episodeIds: current.includes(episodeId) ? current : [...current, episodeId],
        };
      }
      return { projectId, episodeIds: current.filter((id) => id !== episodeId) };
    });
  },
}));

/** 重载对账：首进本剧 = 默认勾前 N 个未完成集（N 读 `analysis.full_threshold`，
 * 规格 §6.2「改读设置，不立新数字」）；同剧重载 = 保留用户意愿，只剔除已消失的集
 * （重扫描后 id 重建）。重扫新出现的集不自动勾——全选框一步到位，比悄悄替用户做决定诚实。
 *
 * 与规格字面的一处有意收敛：规格写「按当前排序取前 N 集」，这里只取**未完成**的集。
 * 已转写的集默认勾上，用户一点「分析所选集」就是整批重跑（真的花时间），而界面上
 * 没有「其中 M 集已分析，将重跑」那条批量条兜着——重跑必须由用户主动勾，不能默认送。
 */
export function syncSelectionOnEpisodes(
  projectId: string,
  episodes: readonly { id: string; status: string }[],
  limit: number,
): void {
  const state = useDramaSelectionStore.getState();
  if (state.projectId !== projectId) {
    const unfinished = episodes
      .filter((episode) => episode.status !== 'done')
      .slice(0, Math.max(0, limit));
    state.setSelection(
      projectId,
      unfinished.map((episode) => episode.id),
    );
    return;
  }
  const alive = new Set(episodes.map((episode) => episode.id));
  const kept = state.episodeIds.filter((id) => alive.has(id));
  if (kept.length !== state.episodeIds.length) state.setSelection(projectId, kept);
}
