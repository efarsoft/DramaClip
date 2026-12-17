/** 引擎中心·运行环境：所有运行时安装/探测/修复的唯一治理页。 */
import type { ReactElement } from 'react';
import type { ModelInfo } from '@dramaclip/protocol';
import { useUiStore } from '../../stores/ui';
import { tokens } from '../../styles/theme';
import type { SettingsMap } from './EnginesPage';
import { GpuCard } from './GpuCard';
import { AudiocppRuntimeSlot } from './AudiocppRuntimeSlot';
import { LlamaRuntimeSlot } from './LlamaRuntimeSlot';
import { LocalRuntimeSlot } from './LocalRuntimeSlot';
import { MachinePanel } from './MachinePanel';
import { MusicRuntimeSlot } from './MusicRuntimeSlot';
import { SectionCard } from './AssetKit';
import { useGpuInfo } from './useGpuInfo';

export function RuntimeTab({
  models,
  settings,
  ffmpegVersion,
}: {
  models: readonly ModelInfo[];
  settings: SettingsMap;
  ffmpegVersion: string;
}): ReactElement {
  const { info, refresh } = useGpuInfo();
  const serviceState = useUiStore((state) => state.serviceState);
  return (
    <div style={{ display: 'grid', gap: tokens.spaceLg }}>
      <SectionCard>
        <div style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceLg, flexWrap: 'wrap' }}>
          <span style={{ fontSize: tokens.text.body.size, fontWeight: 600, color: tokens.textPrimary }}>基础运行环境</span>
          <span style={{ fontSize: tokens.text.meta.size, color: tokens.textSecondary }}>
            Python 服务：{serviceState === 'ready' ? '运行中' : serviceState === 'starting' ? '启动中' : '不可用'}
          </span>
          <span style={{ fontSize: tokens.text.meta.size, color: tokens.textSecondary }}>
            FFmpeg：{ffmpegVersion === '' ? '状态未知' : ffmpegVersion}
          </span>
        </div>
      </SectionCard>
      <div style={{ display: 'grid', gridTemplateColumns: 'minmax(0,1fr) minmax(0,1.2fr)', gap: tokens.spaceLg, alignItems: 'start' }}>
        <GpuCard info={info} device={settings['asr.device'] ?? 'auto'} onRefresh={refresh} />
        <MachinePanel models={models} />
      </div>
      <SectionCard>
        <div style={{ display: 'grid', gap: tokens.spaceMd }}>
          <strong style={{ color: tokens.textPrimary }}>语音合成运行时</strong>
          <span style={{ fontSize: tokens.text.meta.size, color: tokens.textTertiary }}>
            audio.cpp：本地配音、ASR、人声分离与配乐统一依赖；N 卡 CUDA 档，AMD / Intel（含 Arc）/ 其他显卡 Vulkan 档，无独显 CPU 档，按显卡自动选择。
          </span>
          <AudiocppRuntimeSlot showInstalled />
        </div>
      </SectionCard>
      <SectionCard>
        <div style={{ display: 'grid', gap: tokens.spaceMd }}>
          <strong style={{ color: tokens.textPrimary }}>本地智能运行环境</strong>
          <span style={{ fontSize: tokens.text.meta.size, color: tokens.textTertiary }}>
            本地 ASR、IndexTTS / CosyVoice、Kokoro 与人声分离共用；按依赖组判缺，装好后的修复也在这里。
          </span>
          <LocalRuntimeSlot scope="all" />
        </div>
      </SectionCard>
      <SectionCard>
        <div style={{ display: 'grid', gap: tokens.spaceMd }}>
          <strong style={{ color: tokens.textPrimary }}>视觉推理运行时</strong>
          <span style={{ fontSize: tokens.text.meta.size, color: tokens.textTertiary }}>
            llama.cpp：本地画面理解档位依赖；CUDA / Vulkan / CPU 变体按显卡自动选择。
          </span>
          <LlamaRuntimeSlot showInstalled />
        </div>
      </SectionCard>
      <SectionCard>
        <div style={{ display: 'grid', gap: tokens.spaceMd }}>
          <strong style={{ color: tokens.textPrimary }}>配乐运行环境</strong>
          <span style={{ fontSize: tokens.text.meta.size, color: tokens.textTertiary }}>
            ACE-Step：本地 BGM 生成依赖；云端 Fun-Music 不需要安装。
          </span>
          <MusicRuntimeSlot />
        </div>
      </SectionCard>
    </div>
  );
}
