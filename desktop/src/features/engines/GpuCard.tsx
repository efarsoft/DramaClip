/** GPU 加速状态卡：显卡 / 驱动 / 可用后端说明（audio.cpp 与 llama.cpp 按显卡自动选）。 */
import type { ReactElement } from 'react';
import { Button, Tooltip } from 'antd';
import { ReloadOutlined } from '@ant-design/icons';
import type { GpuInfo } from '@dramaclip/protocol';
import { mixins } from '../../styles/mixins';
import { tokens } from '../../styles/theme';

function statusOf(info: GpuInfo | null, device: string): { text: string; color: string } {
  if (!info?.ready) {
    return { text: '检测中…', color: tokens.textTertiary };
  }
  if (info.vendor === 'none') {
    return { text: '未检测到独立显卡 · 本地语音与视觉走 CPU 档', color: tokens.textSecondary };
  }
  if (device === 'cpu') {
    return {
      text: '显卡在位 · 当前设置强制 CPU；如需 GPU 加速，切回「自动」并在下方升级运行时',
      color: tokens.colorWarning,
    };
  }
  if (info.vendor === 'nvidia') {
    return { text: '显卡在位 · 可在下方升级 audio.cpp / llama.cpp 到 CUDA 加速档', color: tokens.colorSuccess };
  }
  return { text: '显卡在位 · 可在下方升级 audio.cpp / llama.cpp 到 Vulkan 加速档', color: tokens.colorSuccess };
}

/** 硬编口径按厂商点名：视频导出由导出时真试编决定。 */
function encodeNote(vendor: GpuInfo['vendor']): string {
  if (vendor === 'amd') return '视频导出可用 AMD 硬件编码（AMF，导出时真试编）';
  if (vendor === 'intel') return '视频导出可用 Intel 硬件编码（QSV，导出时真试编）';
  if (vendor === 'none') return '视频导出将真试编，全不可用回退 libx264';
  return '视频导出将真试编可用的硬件编码器';
}

function metaOf(info: GpuInfo | null): string {
  if (!info?.ready) return '';
  if (info.vendor !== 'nvidia') {
    if (info.vendor === 'none') return encodeNote('none');
    const parts = [
      info.name,
      info.driver_version !== '' ? `驱动 ${info.driver_version}` : '',
      encodeNote(info.vendor),
    ].filter((part) => part !== '');
    return parts.join(' · ');
  }
  const parts: string[] = [];
  if (info.name !== '') parts.push(info.name);
  if (info.driver_version !== '') parts.push(`驱动版本 ${info.driver_version}`);
  if (info.max_cuda_version !== '') parts.push(`CUDA 上限 ${info.max_cuda_version}`);
  return parts.join(' · ');
}

export function GpuCard({
  info,
  device,
  onRefresh,
}: {
  info: GpuInfo | null;
  device: string;
  onRefresh: () => void;
}): ReactElement {
  const status = statusOf(info, device);
  const meta = metaOf(info);
  return (
    <div
      style={{
        padding: `${tokens.spaceMd} ${tokens.spaceLg}`,
        borderRadius: tokens.radiusCard,
        border: `1px solid ${tokens.borderSecondary}`,
        background: tokens.bgContainer,
      }}
    >
      <div style={{ ...mixins.sectionTitleRow(), marginBottom: tokens.spaceSm }}>
        <span style={{ ...mixins.sectionBar(), marginRight: tokens.spaceSm }} />
        <span style={{ fontSize: tokens.text.body.size, lineHeight: tokens.text.body.leading, fontWeight: 600, color: tokens.textPrimary }}>
          本地加速（GPU）
        </span>
        <Tooltip title="重新检测显卡与驱动" placement="top">
          <Button
            size="small"
            type="text"
            icon={<ReloadOutlined />}
            style={{ marginLeft: 'auto', color: tokens.textTertiary }}
            onClick={onRefresh}
          />
        </Tooltip>
      </div>
      <div style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceSm }}>
        <span style={mixins.statusDot(status.color)} />
        <span style={{ fontSize: tokens.text.meta.size, lineHeight: tokens.text.meta.leading, fontWeight: 600, color: status.color }}>
          {status.text}
        </span>
      </div>
      {meta !== '' && <MetaLine text={meta} />}
    </div>
  );
}

/** 显卡型号 / 显存一行：徽标字阶的纯元信息。 */
function MetaLine({ text }: { text: string }): ReactElement {
  return (
    <div
      style={{
        marginTop: tokens.spaceXs,
        marginLeft: tokens.spaceLg,
        fontSize: tokens.text.badge.size,
        lineHeight: tokens.text.badge.leading,
        color: tokens.textTertiary,
      }}
    >
      {text}
    </div>
  );
}