/** 主进程导航/外链白名单的纯判定（P5-4）：不碰 Electron 对象，单测直接打。
 *
 * 只回答「这个 URL 能不能整页导航 / 能不能交给系统浏览器」，不负责执行打开动作。
 * 之所以抽出来：`index.ts` 一 import 就会拉起 Electron，白名单规则本身没法在
 * vitest 里验证；安全问题不能只靠“看起来对”。 */
import path from 'node:path';
import { fileURLToPath } from 'node:url';

export function isAllowedNavigation(
  rawUrl: string,
  devServerUrl: string | undefined,
  appIndex: string,
): boolean {
  try {
    const url = new URL(rawUrl);
    if (devServerUrl !== undefined && devServerUrl.length > 0) {
      return url.origin === new URL(devServerUrl).origin;
    }
    if (url.protocol !== 'file:') return false;
    return path.resolve(fileURLToPath(url)) === path.resolve(appIndex);
  } catch {
    return false;
  }
}

/** 外部链接只放行 http/https：`file:`/`ms-*:`/自定义协议交给系统等于把本机
 * 任意文件或已注册的第三方处理器暴露给渲染层。 */
export function isAllowedExternalUrl(rawUrl: string): boolean {
  try {
    const url = new URL(rawUrl);
    return url.protocol === 'http:' || url.protocol === 'https:';
  } catch {
    return false;
  }
}
