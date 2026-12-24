/** 成片底栏的批量自动导出入口：每批上限 + 动作按钮，准入与在途判重由服务端最终裁决。 */
import { Button, InputNumber, Tooltip } from 'antd';
import { MAX_AUTO_BATCH_CAP } from './autoExportPrefs';

export function AutoBatchActionButton({
  count,
  cap,
  submitting,
  onCapChange,
  onRequest,
}: {
  count: number;
  cap: number;
  submitting: boolean;
  onCapChange: (next: number | null) => void;
  onRequest: () => void;
}): React.ReactElement {
  return (
    <Tooltip title="按上限批量提交当前可出片方案：在途与高重叠方案自动跳过，音色、内容缺陷、额度/磁盘等问题停下并在下方分组转人工。">
      <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
        <InputNumber
          size="small"
          min={1}
          max={MAX_AUTO_BATCH_CAP}
          value={cap}
          onChange={onCapChange}
          aria-label="每批自动导出上限"
          style={{ width: 58 }}
        />
        <Button disabled={count === 0} loading={submitting} onClick={onRequest}>
          {`自动导出可出片${count > 0 ? `（${String(count)}）` : ''}`}
        </Button>
      </span>
    </Tooltip>
  );
}
