/** 分析页的两个数据形状必须分开（P1-1c）。
 *
 * `analysis.results` 的服务端返回**不含** characters：人物表是随 `episode_detail`
 * 按集补拉的。两者混用同一个类型时，`characters` 会被当成「results 真会返回的字段」，
 * 而服务端从不返回它——这正是 2026-12-09 审查点名的漂移形态。
 *
 * 这条用类型断言钉住，不依赖运行时数据：谁把 characters 塞回 `AnalysisResults`，
 * 或把它从 `AnalysisPageState` 删掉，`tsc` 当场红。
 */
import { expectTypeOf, it } from 'vitest';
import type { AnalysisPageState, AnalysisResults, EpisodeCastMember } from '@dramaclip/protocol';

it('AnalysisResults 是线上返回，不含 characters', () => {
  expectTypeOf<AnalysisResults>().not.toHaveProperty('characters');
});

it('AnalysisPageState 才有按集补拉回来的 characters', () => {
  expectTypeOf<AnalysisPageState>().toHaveProperty('characters');
  expectTypeOf<AnalysisPageState['characters']>().toEqualTypeOf<
    Readonly<Record<string, EpisodeCastMember[]>> | undefined
  >();
  // 页面状态是线上返回的父集：把 wire 结果直接放进页面状态必须仍然合法
  expectTypeOf<AnalysisResults>().toExtend<AnalysisPageState>();
});