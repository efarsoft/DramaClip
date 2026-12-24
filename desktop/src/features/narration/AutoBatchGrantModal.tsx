/** 首次批量自动导出的一次性轻量授权：说清连续开销、停下条件与上限记忆。 */
import { Checkbox, InputNumber, Modal } from 'antd';
import { MAX_AUTO_BATCH_CAP } from './autoExportPrefs';

export function AutoBatchGrantModal({
  open,
  pendingCap,
  rememberGrant,
  submitting,
  onCapChange,
  onRememberChange,
  onOk,
  onCancel,
}: {
  open: boolean;
  pendingCap: number;
  rememberGrant: boolean;
  submitting: boolean;
  onCapChange: (cap: number) => void;
  onRememberChange: (remember: boolean) => void;
  onOk: () => void;
  onCancel: () => void;
}): React.ReactElement {
  return (
    <Modal
      open={open}
      title="开启批量自动导出？"
      okText="同意并导出"
      cancelText="再想想"
      confirmLoading={submitting}
      onOk={onOk}
      onCancel={onCancel}
    >
      <p style={{ marginTop: 0 }}>
        将连续提交最多
        <InputNumber
          min={1}
          max={MAX_AUTO_BATCH_CAP}
          value={pendingCap}
          onChange={(value) => { onCapChange(value ?? 3); }}
          style={{ margin: '0 6px', width: 64 }}
          aria-label="每批导出上限"
        />
        条方案的配音与渲染，会产生 TTS、渲染耗时与磁盘占用。
      </p>
      <p>
        缺文案、时间轴为空、音色或引擎不可用、达到上限、额度或磁盘错误会自动停下并把条目留在下方，
        不会逐条弹确认，也不会无限重试；重叠偏高、开场偏短等提醒只标记、不拦截。
      </p>
      <Checkbox
        checked={rememberGrant}
        onChange={(event) => { onRememberChange(event.target.checked); }}
      >
        本项目不再询问（上限可随时调整）
      </Checkbox>
    </Modal>
  );
}
