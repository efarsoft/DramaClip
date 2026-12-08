/** Electron 主进程入口（docs/desktop/00 §2 启动时序）。 */
import { app, BrowserWindow, nativeTheme, protocol, screen, shell } from 'electron';
import { spawn } from 'node:child_process';
import { existsSync } from 'node:fs';
import path from 'node:path';
import { isAllowedExternalUrl, isAllowedNavigation } from './security';
import { registerIpc, broadcastEvent, resolveDataPaths, type IpcContext } from './ipc';
import { loadAppConfig, resolveDataDir } from './services/storage';
import { registerDataDirForUninstaller } from './uninstaller-reg';
import { createPreviewHandler, createPreviewRoots } from './services/preview-protocol';
import { ServiceManager, type ServiceManagerOptions } from './services/service-manager';
import { claimSingleInstance } from './single-instance';

const DEV_SERVER_URL = process.env.VITE_DEV_SERVER_URL;
// dist-electron/main/index.js → 上三级即仓库根
const REPO_ROOT = path.resolve(__dirname, '..', '..', '..');
const APP_INDEX = path.join(__dirname, '..', '..', 'dist', 'index.html');

let mainWindow: BrowserWindow | null = null;
let manager: ServiceManager | null = null;

// 单实例锁要尽早认领（须早于 ready）。不是首实例时这里已经请求退出，下面的启动
// 流程一步都不走——两个实例各起一个服务操作同一个数据目录会互相把对方的任务
// 判成「服务中断」。理由与开发态不加锁的取舍见 single-instance.ts。
const isPrimaryInstance = claimSingleInstance(app, () => mainWindow);

// 必须在 app.ready 前注册（stream: 支持视频流；bypassCSP: 允许 media 加载）
protocol.registerSchemesAsPrivileged([
  {
    scheme: 'dramaclip',
    privileges: {
      stream: true,
      standard: true,
      bypassCSP: true,
      supportFetchAPI: true,
      corsEnabled: true,
      secure: true,
    },
  },
]);

function createMainWindow(): void {
  // 默认 1680×1050：1920×1080 在主流 1080p 屏扣掉任务栏（可用高约 1040px）放不下，
  // 1680×1050 在 1080p 与更大屏都完整可见；更小的屏钳到工作区尺寸，不越界
  const workArea = screen.getPrimaryDisplay().workAreaSize;
  // 开发态窗口/任务栏图标；打包后 exe 已内嵌 build/icon.ico，缺文件时省略（降级不可见）
  const devIcon = path.join(REPO_ROOT, 'build', 'icon.ico');

  mainWindow = new BrowserWindow({
    icon: existsSync(devIcon) ? devIcon : undefined,
    width: Math.min(1680, workArea.width),
    height: Math.min(1050, workArea.height),
    minWidth: 1024,
    minHeight: 680,
    show: false,
    frame: false,
    autoHideMenuBar: true,
    webPreferences: {
      preload: path.join(__dirname, '..', 'preload', 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      // P5-4：preload 只用 contextBridge + ipcRenderer（sandbox 兼容），渲染层
      // 不该为了“能跑”保留 Node 主进程同权。开启后渲染进程进 Chromium 沙箱。
      sandbox: true,
    },
  });
  mainWindow.once('ready-to-show', () => mainWindow?.show());
  // 渲染层日志转发到主进程控制台（错误可追踪）
  mainWindow.webContents.on('console-message', (event) => {
    const source = `${event.sourceId}:${String(event.lineNumber)}`;
    console.log(`[renderer] ${event.level}: ${event.message} (${source})`);
  });
  // 补发当前服务状态（ready 广播可能早于渲染层订阅）
  mainWindow.webContents.on('did-finish-load', () => {
    if (manager !== null) {
      broadcastEvent(buildIpcContext(manager), {
        type: 'service-state',
        state: manager.currentState,
      });
    }
  });
  mainWindow.on('closed', () => {
    mainWindow = null;
  });
  // 应用内整页导航：只许 dev server / 自己的 index.html；越界一律拦下
  mainWindow.webContents.on('will-navigate', (event, url) => {
    if (!isAllowedNavigation(url, DEV_SERVER_URL, APP_INDEX)) {
      event.preventDefault();
      console.warn(`[security] blocked navigation: ${url}`);
    }
  });
  mainWindow.webContents.on('will-attach-webview', (event) => {
    event.preventDefault();
  });
  // 外部链接一律交给系统浏览器，但只放 http/https（见 isAllowedExternalUrl）
  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    if (isAllowedExternalUrl(url)) {
      void shell.openExternal(url);
    } else {
      console.warn(`[security] blocked external open: ${url}`);
    }
    return { action: 'deny' };
  });
  if (DEV_SERVER_URL !== undefined && DEV_SERVER_URL.length > 0) {
    void mainWindow.loadURL(DEV_SERVER_URL);
  } else {
    void mainWindow.loadFile(APP_INDEX);
  }
}

/** 开发态数据目录：默认仓库 data/；DRAMACLIP_DATA_DIR 可重定向——
 * scripts/seed_scale_data.py 印的实跑步骤靠它成立（规模实测不碰真实数据）。
 * 打包态不认环境变量：产品数据永远落 userData/data。 */
function devDataDir(): string {
  const override = (process.env.DRAMACLIP_DATA_DIR ?? '').trim();
  return override === '' ? path.join(REPO_ROOT, 'data') : override;
}

/** 生效数据目录唯一求值点：打包态读 app-config.json 重定向（存储迁移），dev 态不变。
 * 迁移成功后整应用 relaunch——dataDir 锚点分散在 preview 协议/服务 spawn/IPC 三处，
 * 只重启 Python 服务会让 Electron 侧锚点滞留旧目录。 */
function effectiveDataDir(): string {
  if (!app.isPackaged) return devDataDir();
  const userData = app.getPath('userData');
  const defaultDir = path.join(userData, 'data');
  return resolveDataDir(userData, defaultDir, loadAppConfig(userData)).dataDir;
}

function buildIpcContext(managerInstance: ServiceManager): IpcContext {
  const dataDir = effectiveDataDir();
  return {
    rpc: (method, params) => managerInstance.rpc(method, params),
    restartService: () => { managerInstance.restart(); },
    appVersion: () => app.getVersion(),
    dataPaths: () => resolveDataPaths(dataDir),
    windows: () => (mainWindow === null ? [] : [mainWindow]),
    isTrustedFrameUrl: (url) => isAllowedNavigation(url, DEV_SERVER_URL, APP_INDEX),
  };
}

async function bootstrap(): Promise<void> {
  nativeTheme.themeSource = 'dark';
  registerDataDirForUninstaller(effectiveDataDir(), app.isPackaged, process.platform, spawn);
  // 打包模式：extraResources 落在 process.resourcesPath/app-resources；
  // 开发模式：仓库根 resources/
  const resourcesDir = app.isPackaged
    ? path.join(process.resourcesPath, 'app-resources')
    : path.join(REPO_ROOT, 'resources');
  const options: ServiceManagerOptions = {
    repoRoot: REPO_ROOT,
    resourcesDir,
    cwd: app.isPackaged ? process.resourcesPath : REPO_ROOT,
    dataDir: effectiveDataDir(),
    appVersion: app.getVersion(),
    isPackaged: app.isPackaged,
    onStateChange: (state) => { console.log(`[ServiceManager] state=${state}`); },
    onEvent: (event) => {
      const context = manager === null ? null : buildIpcContext(manager);
      if (context !== null) broadcastEvent(context, event);
    },
  };
  manager = new ServiceManager(options);
  registerIpc(buildIpcContext(manager));
  createMainWindow();
  await manager.start();
}

void app.whenReady().then(() => {
  if (!isPrimaryInstance) return;
  // 本地媒体预览协议：dramaclip://local/<encodeURIComponent(绝对路径)>
  // video 元素要求 Range/206 分段响应；路径/类型/内存三重围栏见 preview-protocol.ts
  const previewDataRoot = effectiveDataDir();
  const getPreviewRoots = createPreviewRoots(async () => {
    if (manager === null) return [];
    const projects = (await manager.rpc('project.list', {})) as readonly {
      source_path?: unknown;
    }[]; // 受信 sidecar 边界：形状由 protocol 契约钳制
    return projects
      .map((project) => project.source_path)
      .filter((value): value is string => typeof value === 'string' && value !== '');
  }, previewDataRoot);
  protocol.handle('dramaclip', createPreviewHandler(getPreviewRoots));
  void bootstrap();
  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0) createMainWindow();
  });
});

app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') app.quit();
});

app.on('before-quit', (event) => {
  if (manager === null) return;
  event.preventDefault();
  const instance = manager;
  manager = null;
  void instance.stop().finally(() => { app.quit(); });
});
