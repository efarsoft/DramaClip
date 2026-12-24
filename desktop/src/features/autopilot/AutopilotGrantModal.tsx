/** 首次开启项目级自动链的授权：说清会连续完成分析/规划/出片与停下条件。 */
import { Checkbox, InputNumber, Modal } from 'antd';
import { MAX_AUTO_BATCH_CAP } from '../narration/autoExportPrefs';
import { PlanScopeFields, type PlanModeOption } from './PlanScopeFields';

export interface AutopilotGrantModalProps {
  open: boolean;
  pendingCap: number;
  rememberGrant: boolean;
  submitting: boolean;
  modeOptions: readonly PlanModeOption[];
  pendingModes: readonly string[];
  pendingK: number;
  syncAsDefault: boolean;
  onCapChange: (cap: number) => void;
  onRememberChange: (remember: boolean) => void;
  onModesChange: (modes: string[]) => void;
  onKChange: (k: number) => void;
  onSyncAsDefaultChange: (sync: boolean) => void;
  onOk: () => void;
  onCancel: () => void;
}

export function AutopilotGrantModal({
  open,
  pendingCap,
  rememberGrant,
  submitting,
  modeOptions,
  pendingModes,
  pendingK,
  syncAsDefault,
  onCapChange,
  onRememberChange,
  onModesChange,
  onKChange,
  onSyncAsDefaultChange,
  onOk,
  onCancel,
}: AutopilotGrantModalProps): React.ReactElement {
  return (
    <Modal
      open={open}
      title="开启自动出片？"
      okText="同意并开始"
      cancelText="再想想"
      confirmLoading={submitting}
      okButtonProps={{ disabled: pendingModes.length === 0 }}
      onOk={onOk}
      onCancel={onCancel}
    >
      <PlanScopeFields
        modeOptions={modeOptions}
        modes={pendingModes}
        k={pendingK}
        onModesChange={onModesChange}
        onKChange={onKChange}
      />
      <div style={{ marginBottom: 16 }}>
        规划完成后按每批最多
        <InputNumber
          min={1}
          max={MAX_AUTO_BATCH_CAP}
          value={pendingCap}
          onChange={(value) => { onCapChange(value ?? 3); }}
          style={{ margin: '0 6px', width: 64 }}
          aria-label="每批导出上限"
        />
        条连续提交配音与渲染，产生 TTS、渲染耗时与磁盘占用，期间无需逐条确认。
      </div>
      <p>
        遇到缺少文案、时间轴为空、音色或引擎不可用、达到费用或数量上限、磁盘或鉴权错误、
        连续失败熔断时会自动停下并叫你处理；重叠偏高、开场偏短等提醒只标记，不打断流程。
      </p>
      <Checkbox
        checked={rememberGrant}
        onChange={(event) => { onRememberChange(event.target.checked); }}
      >
        本项目不再询问（规模与每批上限可随时调整）
      </Checkbox>
      <div style={{ marginTop: 8 }}>
        <Checkbox
          checked={syncAsDefault}
          onChange={(event) => { onSyncAsDefaultChange(event.target.checked); }}
        >
          同时作为以后导入新剧的默认规模（写入全局自动档，可在设置关闭）
        </Checkbox>
      </div>
    </Modal>
  );
}
