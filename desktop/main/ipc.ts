/** ipcMain 通道唯一登记处（docs/desktop/00 §3）。 */
import { BrowserWindow, app, ipcMain, shell, type IpcMainInvokeEvent } from 'electron';
import fs from 'node:fs';
import fsp from 'node:fs/promises';
import path from 'node:path';
import {
  METHOD_NAMES,
  type CopyFilesResult,
  type DataPaths,
  type MigrationResult,
  type RevealResult,
  type ServiceEvent,
  type StorageInfo,
} from '@dramaclip/protocol';
import {
  freeBytes,
  loadAppConfig,
  lowDiskHintActive,
  migrateDataDir,
  saveAppConfig,
  storageUsage,
} from './services/storage';
import { pickAudioFile, pickFolder, pickVideoFile, saveTextFile } from './services/dialog';
import { timeoutFor } from './services/rpc-timeouts';

export interface IpcContext {
  /** RPC 转发目标（ServiceManager.rpc）。 */
  rpc(method: string, params: Record<string, unknown>, timeoutMs?: number): Promise<unknown>;
  restartService(): void;
  appVersion(): string;
  /** 本地数据目录锚点（关于页「本地数据」）。 */
  dataPaths(): DataPaths;
  /** 事件广播目标窗口集合（App 启动后传入 getter，避免持有过期引用）。 */
  windows(): BrowserWindow[];
  /** 当前帧 URL 是否属于本应用（开发态同源 / 打包态 index.html）。 */
  isTrustedFrameUrl(url: string): boolean;
}

/** 数据目录 = 服务端 paths._SUBDIRS 的同名约定，锚点唯一（ADR-009）。 */
export function resolveDataPaths(dataDir: string): DataPaths {
  return {
    root: dataDir,
    outputs: path.join(dataDir, 'outputs'),
    models: path.join(dataDir, 'models'),
    logs: path.join(dataDir, 'logs'),
    trash: path.join(dataDir, '.trash'),
  };
}

/** 复制目标不覆盖同名文件：撞名加 -1、-2…后缀（回收站同款「不吞别人东西」规矩）。 */
function uniqueDest(destDir: string, fileName: string): string {
  const ext = path.extname(fileName);
  const base = path.basename(fileName, ext);
  let candidate = path.join(destDir, fileName);
  for (let index = 1; fs.existsSync(candidate); index += 1) {
    candidate = path.join(destDir, `${base}-${String(index)}${ext}`);
  }
  return candidate;
}

/** 目标是否真的落在数据目录内（先解析 symlink 再比，词法前缀挡不住目录联接）。
 * 只用于「把本机文件交出去」的读路径（reveal / copyFiles 的源）：写目标由用户在
 * 原生目录选择器里定，不受数据目录限制。 */
function isWithinDataDir(dataDir: string, target: string): boolean {
  try {
    const realRoot = fs.realpathSync(dataDir);
    const realTarget = fs.realpathSync(target);
    const rel = path.relative(realRoot, realTarget);
    return rel === '' || (!rel.startsWith('..') && !path.isAbsolute(rel));
  } catch {
    return false;
  }
}

async function copyFiles(
  files: readonly string[],
  destDir: string,
  dataDir: string,
): Promise<CopyFilesResult> {
  const copied: string[] = [];
  const failed: { path: string; reason: string }[] = [];
  if (!path.isAbsolute(destDir) || path.parse(destDir).root === destDir) {
    return { copied, failed: [{ path: destDir, reason: '目标目录不合法' }] };
  }
  await fsp.mkdir(destDir, { recursive: true });
  for (const file of files) {
    if (!isWithinDataDir(dataDir, file)) {
      failed.push({ path: file, reason: '源文件不在数据目录内' });
      continue;
    }
    try {
      const dest = uniqueDest(destDir, path.basename(file));
      await fsp.copyFile(file, dest);
      copied.push(dest);
    } catch (error: unknown) {
      failed.push({ path: file, reason: error instanceof Error ? error.message : String(error) });
    }
  }
  return { copied, failed };
}

/** rpc 通道：白名单 → 按方法取预算 → 转发 → 失败留痕。
 *
 * 抽成模块级函数只为压 registerIpc 的体量（max-lines-per-function 120）；
 * 行为与内联时一字不差。 */
function forwardRpc(context: IpcContext, method: unknown, params: unknown): Promise<unknown> {
  if (typeof method !== 'string' || !(METHOD_NAMES as readonly string[]).includes(method)) {
    return Promise.reject(new Error(`未知 RPC 方法: ${String(method)}`));
  }
  const safeParams: Record<string, unknown> =
    typeof params === 'object' && params !== null ? (params as Record<string, unknown>) : {};
  // 预算按方法给（rpc-timeouts.ts）：渲染层不该被迫记住哪个调用慢，此前一律
  // 30s，扫几十集的项目、规划、自检在满负载下必然假超时。
  const budget = timeoutFor(method);
  const started = Date.now();
  return context.rpc(method, safeParams, budget).catch((error: unknown) => {
    // 失败留痕：主进程控制台此前不记 RPC 失败，用户报「RPC 远程错误」时无从对账
    // （是超时、是断开、还是服务端业务错误）。方法 + 耗时 + 预算一行说完。
    const reason = error instanceof Error ? error.message : String(error);
    console.error(
      `[rpc] ${method} 失败（${String(Date.now() - started)}ms / 预算 ${String(budget)}ms）: ${reason}`,
    );
    throw error;
  });
}

function isTrustedIpcEvent(event: IpcMainInvokeEvent, context: IpcContext): boolean {
  const frame = event.senderFrame;
  if (frame === null || frame.isDestroyed() || event.sender.isDestroyed()) return false;
  const win = BrowserWindow.fromWebContents(event.sender);
  if (win === null || win.isDestroyed() || !context.windows().includes(win)) return false;
  if (frame !== win.webContents.mainFrame) return false;
  return context.isTrustedFrameUrl(frame.url);
}

function trusted<TArgs extends unknown[]>(
  context: IpcContext,
  handler: (event: IpcMainInvokeEvent, ...args: TArgs) => unknown,
): (event: IpcMainInvokeEvent, ...args: TArgs) => unknown {
  return (event, ...args) => {
    if (!isTrustedIpcEvent(event, context)) {
      return Promise.reject(new Error('不受信任的 IPC 来源'));
    }
    return handler(event, ...args);
  };
}

function registerTrustedHandler<TArgs extends unknown[]>(
  context: IpcContext,
  channel: string,
  handler: (event: IpcMainInvokeEvent, ...args: TArgs) => unknown,
): (event: IpcMainInvokeEvent, ...args: TArgs) => unknown {
  const guarded = trusted(context, handler);
  ipcMain.handle(channel, guarded);
  return guarded;
}

export function registerIpc(context: IpcContext): void {
  registerTrustedHandler(context, 'rpc', (_event, method: unknown, params: unknown) =>
    forwardRpc(context, method, params),
  );
  registerTrustedHandler(context, 'app:version', () => context.appVersion());
  registerTrustedHandler(context, 'app:paths', () => context.dataPaths());
  registerTrustedHandler(context, 'dialog:pickFolder', (event) => pickFolder(BrowserWindow.fromWebContents(event.sender)));
  registerTrustedHandler(context, 'dialog:pickVideoFile', (event) =>
    pickVideoFile(BrowserWindow.fromWebContents(event.sender)),
  );
  registerTrustedHandler(context, 'dialog:pickAudioFile', (event) =>
    pickAudioFile(BrowserWindow.fromWebContents(event.sender)),
  );
  registerTrustedHandler(context, 'dialog:saveTextFile', (_event, defaultName: unknown, content: unknown) => {
    if (typeof defaultName !== 'string' || defaultName.length === 0 || typeof content !== 'string') {
      return Promise.reject(new Error('saveTextFile 参数不合法'));
    }
    return saveTextFile(BrowserWindow.fromWebContents(_event.sender), defaultName, content);
  });
  registerTrustedHandler(context, 'shell:reveal', (_event, targetPath: unknown): RevealResult => {
    if (typeof targetPath !== 'string' || targetPath.length === 0) {
      return { ok: false, reason: '路径为空' };
    }
    if (!fs.existsSync(targetPath)) {
      return { ok: false, reason: '路径不存在（可能已被移动或删除）' };
    }
    if (!isWithinDataDir(context.dataPaths().root, targetPath)) {
      return { ok: false, reason: '路径不在数据目录内' };
    }
    shell.showItemInFolder(targetPath);
    return { ok: true };
  });
  registerTrustedHandler(context, 'shell:copyFiles', async (_event, files: unknown, destDir: unknown) => {
    if (
      !Array.isArray(files) ||
      files.some((item) => typeof item !== 'string' || item.length === 0) ||
      typeof destDir !== 'string' ||
      destDir.length === 0
    ) {
      return Promise.reject(new Error('copyFiles 参数不合法'));
    }
    return copyFiles(files as string[], destDir, context.dataPaths().root);
  });
  registerTrustedHandler(context, 'service:restart', () => {
    context.restartService();
    return { ok: true };
  });
  registerTrustedHandler(context, 'storage:info', async (): Promise<StorageInfo> => {
    const dataDir = context.dataPaths().root;
    const config = loadAppConfig(app.getPath('userData'));
    const defaultDataDir = path.join(app.getPath('userData'), 'data');
    const customized = config.dataDir !== undefined && config.dataDir === dataDir;
    const free = await freeBytes(dataDir);
    return {
      dataDir,
      defaultDataDir,
      customized,
      // 开发态数据目录由 DRAMACLIP_DATA_DIR 决定，配置重定向不参与：迁移不可用
      migrationAvailable: app.isPackaged,
      usage: await storageUsage(dataDir),
      freeBytes: free ?? 0,
      lowDiskHint: lowDiskHintActive(
        dataDir,
        customized,
        config.storageHintDismissed === true,
        free,
      ),
    };
  });
  registerTrustedHandler(context, 'storage:migrate', async (_event, target: unknown): Promise<MigrationResult> => {
    if (typeof target !== 'string' || target.length === 0) {
      return { ok: false, reason: '目标目录参数不合法' };
    }
    const ensureIdle = async (): Promise<boolean> => {
      try {
        const result = (await context.rpc('jobs.list', {}, 10_000)) as {
          jobs?: { status?: string }[];
        };
        const active = (result.jobs ?? []).filter(
          (job) => job.status === 'pending' || job.status === 'running',
        );
        return active.length === 0;
      } catch {
        return false; // 服务无响应时不迁移（宁可拒绝不可带任务搬家）
      }
    };
    const migrated = await migrateDataDir(
      app.getPath('userData'),
      context.dataPaths().root,
      target,
      { ensureIdle },
    );
    return migrated.ok
      ? { ok: true, backupDir: migrated.backupDir }
      : { ok: false, reason: migrated.reason };
  });
  registerTrustedHandler(context, 'storage:dismissHint', async () => {
    const config = loadAppConfig(app.getPath('userData'));
    await saveAppConfig(app.getPath('userData'), { ...config, storageHintDismissed: true });
  });
  registerTrustedHandler(context, 'app:relaunch', () => {
    // 迁移成功后的归零动作：dataDir 锚点分散在 Electron 三处闭包，
    // 只重启 Python 服务不够——整应用重启让所有消费点重读 app-config。
    app.relaunch();
    app.exit(0);
    return { ok: true };
  });
  registerTrustedHandler(context, 'window:control', (event, action: unknown) => {
    const win = BrowserWindow.fromWebContents(event.sender);
    if (win === null || typeof action !== 'string') return { ok: false };
    if (action === 'minimize') win.minimize();
    else if (action === 'maximize-toggle') {
      if (win.isMaximized()) win.unmaximize();
      else win.maximize();
    } else if (action === 'close') win.close();
    return { ok: true };
  });
}

/** 主进程 → 渲染层事件下发（service:event）。 */
export function broadcastEvent(context: IpcContext, event: ServiceEvent): void {
  for (const win of context.windows()) {
    if (!win.isDestroyed()) win.webContents.send('service:event', event);
  }
}
