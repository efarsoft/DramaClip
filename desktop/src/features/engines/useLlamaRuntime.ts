/** llama.cpp 运行时状态：查询安装状态、启动安装作业并轮询进度。 */
import { llamaRuntimeApi, type LlamaVariant } from '../../services/client';
import { useRuntimeInstall, type RuntimeInstallState } from './useRuntimeInstall';

export type LlamaInstallVariant = LlamaVariant;
export type LlamaRuntimeState = RuntimeInstallState<LlamaInstallVariant>;

export function useLlamaRuntime(): LlamaRuntimeState {
  return useRuntimeInstall<LlamaInstallVariant>(llamaRuntimeApi, '视觉运行时');
}
