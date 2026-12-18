/** preload：contextBridge 暴露 window.dramaclip（渲染层唯一入口，docs/desktop/00 §3）。 */
import { contextBridge, ipcRenderer, type IpcRendererEvent } from 'electron';
import type { CopyFilesResult, DataPaths, DramaClipBridge, MigrationResult, RevealResult, ServiceEvent, StorageInfo } from '@dramaclip/protocol';

const api = {
  rpc: (method: string, params: Record<string, unknown> = {}): Promise<unknown> =>
    ipcRenderer.invoke('rpc', method, params),
  appVersion: (): Promise<string> => ipcRenderer.invoke('app:version') as Promise<string>,
  appPaths: (): Promise<DataPaths> => ipcRenderer.invoke('app:paths') as Promise<DataPaths>,
  storageInfo: (): Promise<StorageInfo> =>
    ipcRenderer.invoke('storage:info') as Promise<StorageInfo>,
  migrateDataDir: (target: string): Promise<MigrationResult> =>
    ipcRenderer.invoke('storage:migrate', target) as Promise<MigrationResult>,
  dismissStorageHint: (): Promise<void> =>
    ipcRenderer.invoke('storage:dismissHint') as Promise<void>,
  relaunchApp: (): Promise<void> => ipcRenderer.invoke('app:relaunch') as Promise<void>,
  restartService: (): Promise<void> => ipcRenderer.invoke('service:restart') as Promise<void>,
  pickFolder: (): Promise<string | null> =>
    ipcRenderer.invoke('dialog:pickFolder') as Promise<string | null>,
  pickVideoFile: (): Promise<string | null> =>
    ipcRenderer.invoke('dialog:pickVideoFile') as Promise<string | null>,
  pickAudioFile: (): Promise<string | null> =>
    ipcRenderer.invoke('dialog:pickAudioFile') as Promise<string | null>,
  pickAudioFiles: (): Promise<string[]> =>
    ipcRenderer.invoke('dialog:pickAudioFiles') as Promise<string[]>,
  saveTextFile: (defaultName: string, content: string): Promise<string | null> =>
    ipcRenderer.invoke('dialog:saveTextFile', defaultName, content) as Promise<string | null>,
  saveJsonFile: (defaultName: string, content: string): Promise<string | null> =>
    ipcRenderer.invoke('dialog:saveJson', defaultName, content) as Promise<string | null>,
  pickJsonFile: (): Promise<{ path: string; content: string } | null> =>
    ipcRenderer.invoke('dialog:pickJson') as Promise<{ path: string; content: string } | null>,
  revealInFolder: (path: string): Promise<RevealResult> =>
    ipcRenderer.invoke('shell:reveal', path) as Promise<RevealResult>,
  copyFiles: (files: readonly string[], destDir: string): Promise<CopyFilesResult> =>
    ipcRenderer.invoke('shell:copyFiles', [...files], destDir) as Promise<CopyFilesResult>,
  windowControl: (action: 'minimize' | 'maximize-toggle' | 'close'): Promise<void> =>
    ipcRenderer.invoke('window:control', action) as Promise<void>,
  onServiceEvent: (callback: (event: ServiceEvent) => void): (() => void) => {
    const listener = (_event: IpcRendererEvent, payload: ServiceEvent): void => {
      callback(payload);
    };
    ipcRenderer.on('service:event', listener);
    return () => ipcRenderer.removeListener('service:event', listener);
  },
} as const satisfies DramaClipBridge;

contextBridge.exposeInMainWorld('dramaclip', api);
