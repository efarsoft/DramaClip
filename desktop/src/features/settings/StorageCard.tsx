/** 存储卡片：数据目录画像 + 迁移（客户端层能力，不进 settings.get 服务端体系）。
 *
 * 迁移编排全在主进程（复制→校验→写配置→旧目录改名留痕），这里只做：
 * 展示（目录/占用/剩余）、确认对话、结果反馈；成功后整应用重启归零
 * （dataDir 锚点分散在 Electron 三处闭包，只重启服务不够）。
 */
import { App as AntdApp, Button, Modal, Tag, Tooltip } from 'antd';
import type { ReactElement } from 'react';
import { useCallback, useEffect, useState } from 'react';
import { PageSection } from '../../components/layout/PageKit';
import {
  migrateDataDir,
  pickFolder,
  relaunchApp,
  revealInFolder,
  storageInfo,
  toolsApi,
} from '../../services/client';
import type { StorageInfo, ToolsUsageResult } from '@dramaclip/protocol';
import { mixins } from '../../styles/mixins';
import { tokens } from '../../styles/theme';

function formatBytes(bytes: number): string {
  if (bytes <= 0) return '0 GB';
  const gb = bytes / 1024 ** 3;
  if (gb >= 1) return `${gb.toFixed(1)} GB`;
  return `${(bytes / 1024 ** 2).toFixed(0)} MB`;
}

interface StorageDetailsProps {
  readonly info: StorageInfo;
  readonly toolUsage: ToolsUsageResult | null;
  readonly cleaningTools: boolean;
  readonly onCleanTools: () => void;
}

function StorageDetails({
  info,
  toolUsage,
  cleaningTools,
  onCleanTools,
}: StorageDetailsProps): ReactElement {
  return (
    <>
      <div style={{ ...mixins.listRow(), padding: `${tokens.spaceSm} ${tokens.spaceLg}` }}>
        <span style={{ ...tokens.text.body, color: tokens.textSecondary, display: 'flex', gap: tokens.spaceSm, alignItems: 'center' }}>
          数据目录
          {info.customized && <Tag color="blue">自定义</Tag>}
        </span>
        <span style={{ ...tokens.text.body, marginLeft: 'auto', wordBreak: 'break-all', maxWidth: 360 }}>
          {info.dataDir}
        </span>
      </div>
      <div style={{ ...mixins.listRow(), padding: `${tokens.spaceSm} ${tokens.spaceLg}` }}>
        <span style={{ ...tokens.text.body, color: tokens.textSecondary }}>所在盘剩余</span>
        <span style={{ ...tokens.text.body, marginLeft: 'auto' }}>
          {formatBytes(info.freeBytes)}
          {info.lowDiskHint && (
            <Tag color="red" style={{ marginLeft: tokens.spaceSm }}>空间紧张</Tag>
          )}
        </span>
      </div>
      {info.usage.map((entry) => (
        <div
          key={entry.name}
          style={{ ...mixins.listRow(), padding: `${tokens.spaceSm} ${tokens.spaceLg}` }}
        >
          <span style={{ ...tokens.text.body, color: tokens.textSecondary }}>{entry.name}</span>
          <span style={{ ...tokens.text.body, marginLeft: 'auto', display: 'flex', gap: tokens.spaceSm, alignItems: 'center' }}>
            {entry.name === 'tools' && toolUsage !== null && (
              <Tag color={toolUsage.over_capacity ? 'red' : 'blue'}>
                {toolUsage.over_capacity ? '工具产物超限' : `工具产物 ${formatBytes(toolUsage.bytes)}`}
              </Tag>
            )}
            {formatBytes(entry.bytes)}
            {entry.name === 'tools' && toolUsage !== null && toolUsage.bytes > 0 && (
              <Button size="small" loading={cleaningTools} onClick={onCleanTools}>
                清理工具产物…
              </Button>
            )}
          </span>
        </div>
      ))}
      {!info.migrationAvailable && (
        <div
          style={{
            ...mixins.listRow(),
            padding: `${tokens.spaceSm} ${tokens.spaceLg}`,
            color: tokens.textSecondary,
            fontSize: tokens.text.meta.size,
          }}
        >
          {info.unavailableReason ??
            '当前运行环境不支持在界面迁移数据目录（例如目录由环境变量或只读安装位置锚定）。'}
        </div>
      )}
    </>
  );
}

/** 数据目录迁移编排：选目录 → 确认 → 主进程复制校验；打包版成功后自动重启，
 * 开发态只写配置并提示手动重启（app.relaunch 在 npm/IDE 父进程下不一定拉起）。 */
function useDataDirMigration(
  info: StorageInfo | null,
  reload: () => Promise<void>,
): { migrating: boolean; startMigrate: () => Promise<void> } {
  const { message } = AntdApp.useApp();
  const [migrating, setMigrating] = useState(false);

  const startMigrate = useCallback(async () => {
    if (info === null) return;
    const target = await pickFolder();
    if (target === null || target.length === 0) return;
    const totalBytes = info.usage.reduce((sum, entry) => sum + entry.bytes, 0);
    const restartNote = info.packaged
      ? '完成后应用自动重启。'
      : '当前为开发模式，完成后需手动重启开发服务（应用不会自动拉起）。';
    Modal.confirm({
      title: '迁移数据目录',
      width: 520,
      content: (
        <div style={{ whiteSpace: 'pre-line', lineHeight: 1.7 }}>
          {`将把 ${formatBytes(totalBytes)} 数据从\n${info.dataDir}\n复制到\n${target}\n\n` +
            `迁移期间请不要操作应用（有任务在跑会被拒绝）；${restartNote}` +
            '旧目录会改名为 .bak-日期 保留，确认无误后可手动删除。'}
        </div>
      ),
      okText: '开始迁移',
      cancelText: '取消',
      onOk: async () => {
        setMigrating(true);
        try {
          const result = await migrateDataDir(target);
          if (!result.ok) {
            message.error(result.reason ?? '迁移失败');
            return;
          }
          if (info.packaged) {
            message.success(`迁移完成，应用即将重启（旧目录：${result.backupDir ?? ''}）`);
            await relaunchApp();
            return;
          }
          Modal.success({
            title: '数据目录已迁移',
            width: 520,
            content: (
              <div style={{ whiteSpace: 'pre-line', lineHeight: 1.7 }}>
                {`数据已复制并切换到：\n${target}\n旧目录保留为：${result.backupDir ?? '原目录'}。\n\n` +
                  '请手动停止并重新运行开发服务后新目录才会生效；重启前请不要再发起新任务。'}
              </div>
            ),
            okText: '我知道了',
          });
          await reload();
        } catch (error) {
          message.error(error instanceof Error ? error.message : String(error));
        } finally {
          setMigrating(false);
        }
      },
    });
  }, [info, message, reload]);

  return { migrating, startMigrate };
}

/** 工具产物（文案提取/转写/TTS 缓存）清理确认与执行。 */
function useToolsCleanup(reload: () => Promise<void>): {
  cleaningTools: boolean;
  cleanTools: () => void;
} {
  const { message } = AntdApp.useApp();
  const [cleaningTools, setCleaningTools] = useState(false);

  const cleanTools = useCallback(() => {
    Modal.confirm({
      title: '清理工具产物',
      content:
        '将删除超过保留期、数量或容量上限的文案提取/语音转文字/TTS 缓存产物；' +
        '在跑作业与视觉运行时不会删除。',
      okText: '开始清理',
      cancelText: '取消',
      onOk: async () => {
        setCleaningTools(true);
        try {
          const result = await toolsApi.cleanup();
          message.success(
            `已清理 ${String(result.removed)} 项，释放 ${formatBytes(result.freed_bytes)}`,
          );
          await reload();
        } catch (error) {
          message.error(error instanceof Error ? error.message : String(error));
        } finally {
          setCleaningTools(false);
        }
      },
    });
  }, [reload, message]);

  return { cleaningTools, cleanTools };
}

export function StorageCard(): ReactElement {
  const { message } = AntdApp.useApp();
  const [info, setInfo] = useState<StorageInfo | null>(null);
  const [toolUsage, setToolUsage] = useState<ToolsUsageResult | null>(null);

  const load = useCallback(async () => {
    try {
      setInfo(await storageInfo());
    } catch {
      setInfo(null); // 画像取不到：卡片显示不可用，不装死
    }
    try {
      setToolUsage(await toolsApi.usage());
    } catch {
      setToolUsage(null); // 老服务无此 RPC：不阻塞存储画像
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const { migrating, startMigrate } = useDataDirMigration(info, load);
  const { cleaningTools, cleanTools } = useToolsCleanup(load);

  const openDataDir = useCallback(() => {
    if (info === null) return;
    void revealInFolder(info.dataDir)
      .then((result) => {
        if (!result.ok) message.info(result.reason ?? '打不开该目录');
      })
      .catch(() => undefined);
  }, [info, message]);

  return (
    <PageSection
      title="存储与数据目录"
      subtitle="模型、数据库与缓存占用；可整体迁移到其他磁盘，迁移期间请勿运行任务"
      dense
      extra={
        <div style={{ display: 'flex', gap: tokens.spaceSm, alignItems: 'center' }}>
          {info !== null && (
            <Button size="small" onClick={openDataDir}>
              打开目录
            </Button>
          )}
          {info?.migrationAvailable && (
            <Tooltip title="选择一个空目录（如其他磁盘），复制校验后切换，旧目录保留备份">
              <Button
                size="small"
                type="primary"
                loading={migrating}
                onClick={() => { void startMigrate(); }}
              >
                更改数据目录…
              </Button>
            </Tooltip>
          )}
        </div>
      }
    >
      {info === null ? (
        <div style={{ ...mixins.listRow(), padding: `${tokens.spaceSm} ${tokens.spaceLg}` }}>
          存储信息不可用
        </div>
      ) : (
        <StorageDetails
          info={info}
          toolUsage={toolUsage}
          cleaningTools={cleaningTools}
          onCleanTools={cleanTools}
        />
      )}
    </PageSection>
  );
}
