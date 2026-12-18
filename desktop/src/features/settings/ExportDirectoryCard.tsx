/** 成片导出位置卡：自定义 export.output_dir（空＝主进程注入的默认导出目录，
 * 打包态在安装/解压目录旁的 outputs，与 data 平级；只读安装或临时运行时回退用户目录）。
 *
 * 选择目录只改设置草稿，与其他字段一起经吸底保存栏提交（不单独写库）；
 * 「打开目录」只打开已保存的生效路径，避免打开一个尚未创建的草稿目录。
 * 服务端仍按 project_id 分子目录，已生成成片的位置不随设置迁移。
 */
import { App as AntdApp, Button } from 'antd';
import type { ReactElement } from 'react';
import { useEffect, useState } from 'react';
import { PageSection } from '../../components/layout/PageKit';
import { appPaths, pickFolder, revealInFolder } from '../../services/client';

export function ExportDirectoryCard({
  value,
  savedValue,
  onChange,
}: {
  /** 草稿值（可能含未保存改动）。 */
  value: string;
  /** 已保存值；空串＝应用默认导出目录。 */
  savedValue: string;
  onChange: (next: string) => void;
}): ReactElement {
  const { message } = AntdApp.useApp();
  const [defaultOutputs, setDefaultOutputs] = useState('');

  useEffect(() => {
    let stopped = false;
    void appPaths()
      .then((paths) => {
        if (!stopped) setDefaultOutputs(paths.outputs);
      })
      .catch(() => undefined);
    return () => {
      stopped = true;
    };
  }, []);

  const custom = value.trim() !== '';
  const savedCustom = savedValue.trim() !== '';
  const openTarget = savedCustom ? savedValue.trim() : defaultOutputs;

  const choose = async (): Promise<void> => {
    const target = await pickFolder();
    if (target) onChange(target);
  };

  const open = (): void => {
    if (!openTarget) {
      message.info('目录路径还没取到');
      return;
    }
    void revealInFolder(openTarget)
      .then((result) => {
        if (!result.ok) message.info(result.reason ?? '打不开该目录');
      })
      .catch(() => undefined);
  };

  return (
    <PageSection
      title="成片导出位置"
      subtitle="新导出的成片写入所选目录下的项目子文件夹；已生成成片的位置不变"
      dense
      extra={
        <>
          <Button size="small" onClick={() => { open(); }}>
            打开目录
          </Button>
          <Button size="small" type="primary" onClick={() => void choose()}>
            选择目录…
          </Button>
        </>
      }
    >
      <div className="dc-card-pad">
        <div className="dc-path-row" data-search="">
        <span className="dc-path-name">导出根目录</span>
        <span className="dc-path-path" title={custom ? value : defaultOutputs}>
          {custom ? value : `${defaultOutputs || '应用默认导出目录'}（默认）`}
        </span>
        <span className="dc-path-actions">
          {custom && (
            <Button size="small" type="link" onClick={() => { onChange(''); }}>
              恢复默认
            </Button>
          )}
        </span>
      </div>
        {value !== savedValue && (
          <div className="dc-inline-note" data-search="">
            目录改动将在点击底部「保存修改」后生效；保存后新的导出才会写入新位置。
          </div>
        )}
      </div>
    </PageSection>
  );
}
