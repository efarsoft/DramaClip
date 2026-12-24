/** 首次授权弹窗里的规划规模选择：出哪些解说模式、每模式生成几条候选。 */
import { Checkbox, InputNumber } from 'antd';
import { tokens } from '../../styles/theme';
import { MAX_PLAN_K } from './planScopePrefs';

export interface PlanModeOption {
  value: string;
  label: string;
}

export interface PlanScopeFieldsProps {
  modeOptions: readonly PlanModeOption[];
  modes: readonly string[];
  k: number;
  onModesChange: (modes: string[]) => void;
  onKChange: (k: number) => void;
}

export function PlanScopeFields({
  modeOptions,
  modes,
  k,
  onModesChange,
  onKChange,
}: PlanScopeFieldsProps): React.ReactElement {
  return (
    <div style={{ marginBottom: 16 }}>
      <div style={{ marginBottom: 8 }}>
        <strong>自动规划规模</strong>
        <span style={{ marginLeft: 8, color: tokens.textSecondary }}>
          勾选的模式越多、每模式条数越多，文案与配音开销越高。
        </span>
      </div>
      <Checkbox.Group
        value={[...modes]}
        onChange={(values) => { onModesChange([...values]); }}
        options={modeOptions.map((item) => ({ label: item.label, value: item.value }))}
        style={{ display: 'flex', flexWrap: 'wrap', gap: '4px 16px' }}
      />
      <div style={{ marginTop: 10 }}>
        每个模式先生成
        <InputNumber
          min={1}
          max={MAX_PLAN_K}
          value={k}
          onChange={(value) => { onKChange(value ?? 1); }}
          style={{ margin: '0 6px', width: 64 }}
          aria-label="每模式方案数"
        />
        条候选方案，再按每批上限自动提交配音渲染。
      </div>
      {modes.length === 0 ? (
        <div style={{ marginTop: 8, color: tokens.colorError }}>
          至少选择一个模式；若模式被全部隐藏，可先到模式管理恢复。
        </div>
      ) : null}
    </div>
  );
}
