/** llama.cpp 运行时安装槽：展示安装状态并支持下载。 */
import type { ReactElement } from 'react';
import { RuntimeSlotView, type RuntimeSlotCopy } from './RuntimeSlotView';
import { useLlamaRuntime } from './useLlamaRuntime';

const COPY: RuntimeSlotCopy = {
  displayName: '视觉推理运行时',
  componentDir: 'llama.cpp',
  missingDetail:
    '画面理解本地档依赖；安装包已内置 CPU 基础版，如被移除可重新下载：有显卡时下载 CUDA / Vulkan 加速档',
  cpuSlowHint: '画面理解速度较慢但兼容性最好',
  variantLabels: {
    cuda135: 'CUDA 13.5',
    cuda124: 'CUDA 12.4',
    vulkan: 'Vulkan',
    cpu: 'CPU',
  },
};

export function LlamaRuntimeSlot({ showInstalled = false }: { showInstalled?: boolean }): ReactElement | null {
  const state = useLlamaRuntime();
  return (
    <RuntimeSlotView
      state={state}
      copy={COPY}
      cpuVariant="cpu"
      showInstalled={showInstalled}
    />
  );
}
