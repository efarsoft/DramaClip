/** 常用目录卡：成品 / 数据 / 模型 / 日志 / 回收站的本机位置与「打开」。
 *
 * 原「帮助与关于 → 本地数据」收敛到设置页（2026-12 设置 V2）：路径锚点仍由主进程
 * appPaths 单点给出；成品目录在用户配置 export.output_dir 后由设置页把生效值传入，
 * 不在这里再请求一次设置。
 */
import { App as AntdApp } from 'antd';
import type { ReactElement } from 'react';
import { useEffect, useState } from 'react';
import { PageSection } from '../../components/layout/PageKit';
import { appPaths, revealInFolder } from '../../services/client';
import type { DataPaths } from '@dramaclip/protocol';

type PathKey = 'outputs' | 'root' | 'models' | 'logs' | 'trash';

interface RowDef {
  key: PathKey;
  label: string;
  /** 没有具体路径时的说明文案（回收站设计稿用行为说明替代裸路径）。 */
  hint?: string;
}

const ROWS: readonly RowDef[] = [
  { key: 'outputs', label: '成品目录' },
  { key: 'root', label: '数据与数据库' },
  { key: 'models', label: '模型目录' },
  { key: 'logs', label: '日志（含 LLM 留痕）' },
  { key: 'trash', label: '回收站', hint: '删除的成片按日期暂存，清空才真删' },
];

export function DataPathsCard({ outputsPath }: { outputsPath?: string }): ReactElement {
  const { message } = AntdApp.useApp();
  const [paths, setPaths] = useState<DataPaths | null>(null);

  useEffect(() => {
    let stopped = false;
    void appPaths()
      .then((value) => {
        if (!stopped) setPaths(value);
      })
      .catch(() => {
        // 主进程取不到锚点：行内显示不可用，不弹错打断设置编辑。
      });
    return () => {
      stopped = true;
    };
  }, []);

  const open = (target: string | undefined): void => {
    if (!target) {
      message.info('目录路径还没取到');
      return;
    }
    void revealInFolder(target)
      .then((result) => {
        if (!result.ok) message.info(result.reason ?? '打不开该目录');
      })
      .catch(() => undefined);
  };

  const shownPath = (key: PathKey): string => {
    if (key === 'outputs' && outputsPath !== undefined && outputsPath.trim() !== '') {
      return outputsPath.trim();
    }
    return paths?.[key] ?? '';
  };

  return (
    <PageSection title="常用目录" subtitle="成品、数据库、模型、日志与回收站的本机位置，可直接在资源管理器中打开" dense>
      <div className="dc-card-pad">
        {ROWS.map((row) => {
          const path = shownPath(row.key);
          return (
            <div className="dc-path-row" key={row.key} data-search="">
              <span className="dc-path-name">{row.label}</span>
              <span className="dc-path-path" title={path}>
                {path !== '' ? path : (row.hint ?? '路径读取中…')}
              </span>
              <button
                type="button"
                className="dc-link-btn"
                onClick={() => {
                  open(path);
                }}
              >
                打开
              </button>
            </div>
          );
        })}
      </div>
    </PageSection>
  );
}
