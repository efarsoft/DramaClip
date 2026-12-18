/** 侧栏徽标装配：服务就绪后取数灌 store，jobs.changed 时跟进刷新。
 *
 * 剧库/成片库目前没有各自的 changed 通知（只有 jobs.* 五种事件），所以刷新
 * 时机是「启动/重连就绪」+「任何 jobs.changed」——渲染出片必然伴随 jobs 事件，
 * 剧数增删在创建/删除后通常也伴随任务活动；不实时到秒的计数是提示，不是账本。
 * 精确数字在页面内（剧库/成片库列表自己取数）。
 */
import { useEffect } from 'react';
import type { ModelInfo } from '@dramaclip/protocol';
import { listWorks, onServiceEvent, projectApi, rpc } from '../../services/client';
import { useUiStore } from '../../stores/ui';
import { useNavBadges } from '../../stores/navBadges';

export function useNavBadgesFeed(): void {
  const serviceState = useUiStore((state) => state.serviceState);

  useEffect(() => {
    if (serviceState !== 'ready') return;
    let stopped = false;

    const refresh = (): void => {
      void Promise.allSettled([
        projectApi.list(),
        listWorks(),
        rpc<ModelInfo[]>('models.list'),
        rpc<Record<string, string>>('settings.get'),
      ]).then(([projects, works, models, settings]) => {
        if (stopped) return;
        useNavBadges.getState().setBadges({
          dramas: projects.status === 'fulfilled' ? projects.value.length : null,
          works: works.status === 'fulfilled' ? works.value.length : null,
          engineAttention: models.status === 'fulfilled' && settings.status === 'fulfilled'
            ? models.value.filter((m) => m.required && m.status !== 'installed').length
              + (settings.value['llm.base_url'] === '' ? 1 : 0)
            : null,
        });
      });
    };

    refresh();
    const unsubscribe = onServiceEvent((event) => {
      if (event.type === 'notification' && event.method === 'jobs.changed') refresh();
    });
    return () => {
      stopped = true;
      unsubscribe();
    };
  }, [serviceState]);
}
