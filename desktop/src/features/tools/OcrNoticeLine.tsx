/** 视频提取结果区的 OCR 状态行：说明这份文案有没有用到硬字幕通道、为何回落。
 *  错误档用语义红，其余为弱化说明；不使用 Alert 重底色，避免每次成功提取都抢主视觉。 */
import { InfoCircleFilled, WarningFilled } from '@ant-design/icons';
import type { ReactElement } from 'react';
import { tokens } from '../../styles/theme';
import type { OcrNotice } from './ocrReport';

export function OcrNoticeLine({ notice }: { readonly notice: OcrNotice }): ReactElement {
  const isError = notice.tone === 'error';
  return (
    <div
      role="status"
      style={{
        display: 'flex',
        alignItems: 'center',
        gap: tokens.spaceXs,
        marginBottom: tokens.spaceSm,
        color: isError ? tokens.errorText : tokens.textTertiary,
        fontSize: tokens.text.meta.size,
        lineHeight: tokens.text.meta.leading,
      }}
    >
      {isError ? <WarningFilled /> : <InfoCircleFilled />}
      <span>{notice.text}</span>
    </div>
  );
}
