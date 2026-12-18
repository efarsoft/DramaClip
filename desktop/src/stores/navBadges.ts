/** 侧栏导航徽标计数：剧库/成片库/引擎中心的轻量提示（2026-12 设计稿）。
 *
 * 数据由 components/layout 的装配钩子在服务就绪后灌入；这里只存数与清零，
 * 不发 RPC——Rail 是纯导航件，取数职责集中在唯一装配点。
 *
 * null = 还没取到（或取失败）：徽标整体缺席，而不是显示假 0。
 */
import { create } from 'zustand';

export interface NavBadges {
  readonly dramas: number | null;
  readonly works: number | null;
  /** 引擎中心待处理数：必装模型缺几个 + LLM 未配置算 1。0 = 一切就绪不亮徽标。 */
  readonly engineAttention: number | null;
}

interface NavBadgesState extends NavBadges {
  readonly setBadges: (badges: NavBadges) => void;
}

export const useNavBadges = create<NavBadgesState>((set) => ({
  dramas: null,
  works: null,
  engineAttention: null,
  setBadges: (badges) => {
    set(badges);
  },
}));
