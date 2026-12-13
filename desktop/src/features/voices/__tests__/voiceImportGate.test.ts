// @vitest-environment node
/** A-M3 门禁：导入必须走 `voice.import`，不许绕回 `voice.create`。
 *
 * 两条 RPC 的差别全在服务端（内容摘要查重、同名加后缀、8MB 硬限），`create` 一条
 * 都没有。界面上的「导入参考音」按钮曾经直接调 create，于是同一段录音导两次会在
 * 库里长出两张卡、各自被不同项目引用——之后再也没法说清哪张才是「那个声音」。
 * 这类退化在界面上看不出来（两张卡都长得对），只能拿源码钉住。
 */
import { readFileSync } from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';
import { SRC_DIR } from '../../../__tests__/scanSurface';

const HOOK = path.join(SRC_DIR, 'features', 'voices', 'useVoiceLibrary.ts');

function hookSource(): string {
  return readFileSync(HOOK, 'utf8');
}

describe('导入参考音走 voice.import', () => {
  it('钩子里调用的是 importReference', () => {
    expect(hookSource()).toContain('voiceApi.importReference(');
  });

  it('导入路径里不再出现 voiceApi.create', () => {
    expect(hookSource()).not.toContain('voiceApi.create(');
  });

  it('回执用服务端原话（复用与质检结论都在 message 里）', () => {
    const source = hookSource();
    expect(source).toContain('result.message');
  });
});
