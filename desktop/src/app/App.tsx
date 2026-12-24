import { useEffect } from 'react';
import { useNavigate } from 'react-router-dom';
import { AppLayout } from '../components/layout/AppLayout';
import { useModeMetaStore } from '../components/modeMeta';
import { CreateDramaButton } from '../features/home/CreateDramaButton';
import { StorageHintGate } from './StorageHintGate';
import { JobsFeed } from '../features/jobs/JobsFeed';
import { startExportNotifications } from '../features/settings/exportNotifications';
import { startChainNotifications } from '../features/autopilot/chainNotifications';
import { onServiceEvent, systemApi } from '../services/client';
import { subscribeAnalysisProgress, subscribeModelDownloadProgress, useUiStore } from '../stores/ui';
import { subscribeNotifyLog, subscribeLiveJobs } from '../stores/jobs';

/** 应用壳：装配全局事件订阅 + 布局 + 任务喂数（docs/desktop/01 §1）。 */
export function App() {
  const setServiceState = useUiStore((state) => state.setServiceState);
  const navigate = useNavigate();

  useEffect(
    () =>
      onServiceEvent((event) => {
        if (event.type === 'service-state') setServiceState(event.state);
      }),
    [setServiceState],
  );
  useEffect(() => subscribeAnalysisProgress(), []);
  useEffect(() => subscribeNotifyLog(), []);
  useEffect(() => subscribeLiveJobs(), []);
  useEffect(() => subscribeModelDownloadProgress(), []);
  // 导出完成/失败系统通知（仅窗口后台、开关开启时）；订阅内部对桥未就绪兜底。
  useEffect(() => startExportNotifications(), []);
  // 自动链待处理/致命/完成召回：点击通知深链回该剧，同样仅后台且开关开启时弹。
  useEffect(
    () =>
      startChainNotifications({
        onOpen: (path) => {
          void navigate(path);
        },
      }),
    [navigate],
  );
  // 模式卡合并视图（0.2.9 A 批）：启动拉一次；改名/显隐在管理弹窗保存后局部刷新。
  // 拉取失败静默守静态默认表（modeMeta.refresh 内已兜底），九张卡不因一次 RPC 失败消失。
  useEffect(() => {
    void useModeMetaStore.getState().refresh();
  }, []);

  // 刷新后补发事件可能早于订阅，主动校准一次服务状态
  useEffect(() => {
    void systemApi.health()
      .then(() => {
        setServiceState('ready');
      })
      .catch(() => {
        setServiceState('unavailable');
      });
  }, [setServiceState]);

  return (
    <>
      <AppLayout sidebarCreate={<CreateDramaButton variant="sidebar" label="新建剧" />} />
      <JobsFeed />
      <StorageHintGate />
    </>
  );
}
