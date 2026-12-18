/** 列表质检汇总胶囊：正常片收敛成一枚状态，异常才占视觉；点击打开自检详情抽屉。
 *  四项度量原文不铺在行内，统一进抽屉（与改版原型一致）。 */
import { CheckOutlined, CloseOutlined, MinusOutlined } from '@ant-design/icons';
import type { WorkItem } from '@dramaclip/protocol';
import { tokens } from '../../styles/theme';
import { qcSummary, type QcTone } from './worksView';

const PALETTE: Record<QcTone, { bg: string; fg: string; border: string }> = {
  ok: { bg: tokens.successSoft, fg: tokens.colorSuccess, border: 'transparent' },
  fail: { bg: tokens.errorSoft, fg: tokens.colorError, border: 'transparent' },
  warn: { bg: tokens.warningSoft, fg: tokens.colorWarning, border: 'transparent' },
  none: { bg: 'transparent', fg: tokens.textTertiary, border: tokens.borderSecondary },
};

const ICONS: Record<QcTone, React.ReactNode> = {
  ok: <CheckOutlined style={{ fontSize: tokens.glyph.icon }} />,
  fail: <CloseOutlined style={{ fontSize: tokens.glyph.icon }} />,
  warn: <MinusOutlined style={{ fontSize: tokens.glyph.icon }} />,
  none: <MinusOutlined style={{ fontSize: tokens.glyph.icon }} />,
};

export function WorkQcPill({ work, onOpen }: { work: WorkItem; onOpen: () => void }): React.ReactElement {
  const summary = qcSummary(work);
  const palette = PALETTE[summary.tone];
  return (
    <button
      type="button"
      data-testid="work-qc-pill"
      onClick={(event) => {
        event.stopPropagation();
        onOpen();
      }}
      title="查看自检度量原文"
      style={{
        justifySelf: 'start',
        display: 'inline-flex',
        alignItems: 'center',
        gap: 6,
        padding: '4px 10px',
        borderRadius: tokens.radiusChip,
        border: `1px solid ${palette.border}`,
        background: palette.bg,
        color: palette.fg,
        fontSize: tokens.text.control.size,
        lineHeight: tokens.text.control.leading,
        fontWeight: tokens.text.body.weightActive,
        cursor: 'pointer',
        whiteSpace: 'nowrap',
        maxWidth: '100%',
      }}
    >
      {ICONS[summary.tone]}
      <span style={{ overflow: 'hidden', textOverflow: 'ellipsis' }}>{summary.label}</span>
    </button>
  );
}
