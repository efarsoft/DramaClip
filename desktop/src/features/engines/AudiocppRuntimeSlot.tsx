/** audio.cpp 运行时安装槽：展示安装状态并支持下载。 */
import type { ReactElement } from 'react';
import { RuntimeSlotView, type RuntimeSlotCopy } from './RuntimeSlotView';
import { useAudiocppRuntime } from './useAudiocppRuntime';

const COPY: RuntimeSlotCopy = {
  displayName: '语音运行时',
  componentDir: 'audio.cpp',
  missingDetail:
    '安装包已内置 CPU 基础版，如被移除可重新下载：有显卡时下载 CUDA / Vulkan 加速档',
  cpuSlowHint: '转写与合成速度较慢但兼容性最好',
  variantLabels: {
    cuda133: 'CUDA 13.3',
    cuda124: 'CUDA 12.4',
    vulkan: 'Vulkan',
    cpu: 'CPU',
  },
};

export function AudiocppRuntimeSlot({ showInstalled = false }: { showInstalled?: boolean }): ReactElement | null {
  const state = useAudiocppRuntime();
  return (
    <RuntimeSlotView
      state={state}
      copy={COPY}
      cpuVariant="cpu"
      showInstalled={showInstalled}
    />
  );
}
