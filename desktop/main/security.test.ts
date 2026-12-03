// @vitest-environment node
/** 主进程导航/外链白名单：纯函数，不拉起 Electron。 */
import path from 'node:path';
import { pathToFileURL } from 'node:url';
import { describe, expect, it } from 'vitest';

import { isAllowedExternalUrl, isAllowedNavigation } from './security';

const appIndex = path.join('C:', 'app', 'dist', 'index.html');

describe('isAllowedNavigation', () => {
  it('打包态只允许自己的 index.html', () => {
    expect(isAllowedNavigation(pathToFileURL(appIndex).href, undefined, appIndex)).toBe(true);
    expect(
      isAllowedNavigation(
        pathToFileURL(path.join('C:', 'app', 'evil.html')).href,
        undefined,
        appIndex,
      ),
    ).toBe(false);
  });

  it('开发态只允许 dev server 同源', () => {
    expect(
      isAllowedNavigation('http://localhost:5173/#/works', 'http://localhost:5173', appIndex),
    ).toBe(true);
    expect(
      isAllowedNavigation('http://evil.example/#/works', 'http://localhost:5173', appIndex),
    ).toBe(false);
  });

  it('非 http/file 与非法 URL 一律拒绝', () => {
    expect(isAllowedNavigation('javascript:alert(1)', undefined, appIndex)).toBe(false);
    expect(isAllowedNavigation('not a url', undefined, appIndex)).toBe(false);
  });
});

describe('isAllowedExternalUrl', () => {
  it('只放行 http/https', () => {
    expect(isAllowedExternalUrl('https://example.com')).toBe(true);
    expect(isAllowedExternalUrl('http://example.com/a')).toBe(true);
    expect(isAllowedExternalUrl('file:///C:/Windows/System32/calc.exe')).toBe(false);
    expect(isAllowedExternalUrl('ms-settings:')).toBe(false);
    expect(isAllowedExternalUrl('javascript:alert(1)')).toBe(false);
  });
});
