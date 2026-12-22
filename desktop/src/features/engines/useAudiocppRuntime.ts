/** audio.cpp 运行时状态：查询安装状态、启动安装作业并轮询进度。 */
import { audiocppRuntimeApi, type AudiocppVariant } from '../../services/client';
import { useRuntimeInstall, type RuntimeInstallState } from './useRuntimeInstall';

export type AudiocppInstallVariant = AudiocppVariant;
export type AudiocppRuntimeState = RuntimeInstallState<AudiocppInstallVariant>;

export function useAudiocppRuntime(): AudiocppRuntimeState {
  return useRuntimeInstall<AudiocppInstallVariant>(audiocppRuntimeApi, '语音运行时');
}
