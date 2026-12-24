/** production_chain.* RPC 的薄封装：项目级导入即走自动链的建立/查询/控制。 */
import { rpc } from './client';
import type { ChainTrigger, ProductionChain } from '../features/autopilot/chainModel';

export interface ChainStartParams {
  trigger?: ChainTrigger;
  /** 本次预算/模式等设置覆盖快照；缺省由服务端与项目设置、钳制合并。 */
  settings?: Record<string, unknown>;
  /** 取材范围（集序/集 id/上限）快照。 */
  scope?: Record<string, unknown>;
}

export const productionChainApi = {
  start: (projectId: string, params: ChainStartParams = {}): Promise<ProductionChain> =>
    rpc<ProductionChain>('production_chain.start', {
      project_id: projectId,
      ...(params.trigger ? { trigger: params.trigger } : {}),
      ...(params.settings ? { settings: params.settings } : {}),
      ...(params.scope ? { scope: params.scope } : {}),
    }),

  get: (chainId: string, projectId?: string): Promise<ProductionChain> =>
    rpc<ProductionChain>('production_chain.get', {
      chain_id: chainId,
      ...(projectId ? { project_id: projectId } : {}),
    }),

  list: (projectId: string): Promise<ProductionChain[]> =>
    rpc<{ chains: ProductionChain[] }>('production_chain.list', {
      project_id: projectId,
    }).then((result) => result.chains),

  pause: (chainId: string, expectedVersion?: number): Promise<ProductionChain> =>
    rpc<ProductionChain>('production_chain.pause', {
      chain_id: chainId,
      ...(expectedVersion === undefined ? {} : { expected_version: expectedVersion }),
    }),

  resume: (chainId: string, expectedVersion?: number): Promise<ProductionChain> =>
    rpc<ProductionChain>('production_chain.resume', {
      chain_id: chainId,
      ...(expectedVersion === undefined ? {} : { expected_version: expectedVersion }),
    }),

  cancel: (chainId: string, expectedVersion?: number): Promise<ProductionChain> =>
    rpc<ProductionChain>('production_chain.cancel', {
      chain_id: chainId,
      ...(expectedVersion === undefined ? {} : { expected_version: expectedVersion }),
    }),
};
