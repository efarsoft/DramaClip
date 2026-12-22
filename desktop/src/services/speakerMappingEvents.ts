/** 说话人映射变更的跨面板信号。
 *
 * DramaShell 用 hidden 保活概览/分析/制作面板，命名在分析页落库后，概览不会重新挂载，
 * 也就不会重新请求 project.overview。任何写入 speaker.mapping 的入口（逐集手改、
 * 批量改名、命名建议采纳）成功后发这个事件，概览等保活视图据此重载。
 *
 * 只做 UI 失效通知，不携带映射本身；接收方自行重新拉取，避免多份状态不一致。
 */
export const SPEAKER_MAPPING_CHANGED_EVENT = 'dramaclip:speaker-mapping-changed';

export interface SpeakerMappingChangedDetail {
  projectId: string;
}

export function emitSpeakerMappingChanged(projectId: string): void {
  if (typeof window === 'undefined') return;
  window.dispatchEvent(
    new CustomEvent<SpeakerMappingChangedDetail>(SPEAKER_MAPPING_CHANGED_EVENT, {
      detail: { projectId },
    }),
  );
}
