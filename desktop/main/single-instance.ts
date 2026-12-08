/** 单实例（只在打包态）。
 *
 * 全新机器上第一次冷启动要过杀软扫描，十几秒没反应时用户很容易再双击一次。
 * 两个实例各起一个服务进程操作同一个数据目录——后启动的那个一上来做「服务中断
 * 清扫」，把前一个正在跑的任务全判成中断。拿不到锁的实例立刻退出，已开的那个把
 * 窗口提到前台。
 *
 * 开发态不加锁：它与安装版共用同一个用户数据目录（锁按这个目录算），加锁会互相
 * 顶掉。数据目录迁移用的 app.relaunch() 不受影响——重启后的新实例拿得到锁
 * （Electron 44 实测）。
 */
export interface SingleInstanceHost {
  readonly isPackaged: boolean;
  requestSingleInstanceLock(): boolean;
  on(event: 'second-instance', listener: () => void): unknown;
  quit(): void;
}

export interface FocusableWindow {
  isMinimized(): boolean;
  restore(): void;
  show(): void;
  focus(): void;
}

/** 认领单实例。返回 false 表示本实例不是首实例、已请求退出，启动流程到此为止。 */
export function claimSingleInstance(
  host: SingleInstanceHost,
  window: () => FocusableWindow | null,
): boolean {
  const isPrimary = !host.isPackaged || host.requestSingleInstanceLock();
  if (!isPrimary) {
    host.quit();
    return false;
  }
  if (host.isPackaged) {
    host.on('second-instance', () => {
      const target = window();
      if (target === null) return;
      if (target.isMinimized()) target.restore();
      else target.show();
      target.focus();
    });
  }
  return true;
}
