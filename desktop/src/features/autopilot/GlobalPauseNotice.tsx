/** 全局暂停闸在剧内的可见提示：只说明调度被门控，不替代单链待处理事项。 */
import { Alert, Button } from 'antd';
import type { ReactElement } from 'react';

export interface GlobalPauseNoticeProps {
  onOpenSettings: () => void;
}

export function GlobalPauseNotice({
  onOpenSettings,
}: GlobalPauseNoticeProps): ReactElement {
  return (
    <Alert
      data-testid="global-pause-notice"
      type="warning"
      showIcon
      title="已开启全局暂停，自动推进停在当前阶段"
      description="不会发起新的分析续段、规划、配音导出或渲染推进；已经在执行的作业会跑完，关闭暂停后从断点继续。待处理事项仍需手动处理，恢复全局不会跳过它们。"
      action={
        <Button type="link" size="small" onClick={onOpenSettings}>
          去设置恢复
        </Button>
      }
    />
  );
}
