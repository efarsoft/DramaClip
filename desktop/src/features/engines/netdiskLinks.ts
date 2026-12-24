/** 运行时离线包与客户端网盘下载入口（夸克 / 百度）。 */
export interface NetdiskLink {
  readonly label: string;
  readonly url: string;
  readonly code?: string;
}

export const NETDISK_LINKS: readonly NetdiskLink[] = [
  { label: '夸克网盘', url: 'https://pan.quark.cn/s/394acc57fdfa', code: 'KJXN' },
  {
    label: '百度网盘',
    url: 'https://pan.baidu.com/s/1ZgZv9nahcA4UQQrSLGy1zg?pwd=pvsf',
    code: 'pvsf',
  },
];