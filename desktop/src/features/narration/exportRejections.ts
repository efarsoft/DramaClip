/**
 * 提交被拒原因的前端分流。
 *
 * 只有「方案内容本身可在审查页改」的拒绝才给「查看方案」定位动作：
 * 状态未就绪、时间轴空、缺文案、体检缺陷。音色/运行环境类（voice_unavailable）
 * 要去引擎或配音设置修，方案已删除（plan_not_found）也无卡可定位——
 * 这两类不假装给一个回审查入口，只把后端原因原文说清楚。
 */
export const REVIEWABLE_REASON_CODES = new Set<string>([
  'plan_not_ready',
  'empty_timeline',
  'missing_copy',
  'plan_defect',
  'quality_hold',
]);

export function rejectionCanLocate(reasonCode: string | null | undefined): boolean {
  return typeof reasonCode === 'string' && REVIEWABLE_REASON_CODES.has(reasonCode);
}
