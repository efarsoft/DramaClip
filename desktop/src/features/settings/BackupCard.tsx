/** 配置备份卡：导出全部设置为 JSON、从备份 JSON 批量恢复。
 *
 * 密钥在 settings.get 出参层已是掩码：导出文件不含明文密钥，导入时掩码被服务端
 * 当作「保持原值」跳过；换机需在引擎页重填。导入走一次 settings.update，未知键/
 * 引擎托管键由服务端整单拒绝（先校验后写库），错误原话上屏。
 */
import { App as AntdApp, Button, Modal } from 'antd';
import type { ReactElement } from 'react';
import { useState } from 'react';
import { PageSection } from '../../components/layout/PageKit';
import { pickJsonFile, rpc, saveJsonFile } from '../../services/client';
import { errorText } from '../engines/errorText';
import { backupFileName, buildBackupJson, parseBackupJson } from './backup';
import type { SettingsMap } from './sections';

export function BackupCard({ onImported }: { onImported: () => Promise<void> | void }): ReactElement {
  const { message } = AntdApp.useApp();
  const [exporting, setExporting] = useState(false);
  const [importing, setImporting] = useState(false);

  const doExport = async (): Promise<void> => {
    setExporting(true);
    try {
      const values = await rpc<SettingsMap>('settings.get');
      const path = await saveJsonFile(backupFileName(), buildBackupJson(values));
      if (path) message.success(`备份已保存：${path}`);
    } catch (error) {
      message.error(errorText(error, '导出备份失败'));
    } finally {
      setExporting(false);
    }
  };

  const doImport = async (): Promise<void> => {
    let picked: { path: string; content: string } | null;
    try {
      picked = await pickJsonFile();
    } catch (error) {
      message.error(errorText(error, '读取备份文件失败'));
      return;
    }
    if (!picked) return;

    let values: SettingsMap;
    try {
      values = parseBackupJson(picked.content);
    } catch (error) {
      message.error(error instanceof Error ? error.message : '备份文件无法解析');
      return;
    }

    Modal.confirm({
      title: '导入设置备份',
      content:
        `将用备份中的 ${String(Object.keys(values).length)} 项设置覆盖当前偏好并立即保存。` +
        '密钥字段为掩码时保持本机现有值不变；引擎中心托管的云端密钥不会被覆盖。确定继续？',
      okText: '导入并保存',
      cancelText: '取消',
      onOk: async () => {
        setImporting(true);
        try {
          await rpc('settings.update', { values });
          message.success('设置已导入');
          await onImported();
        } catch (error) {
          message.error(errorText(error, '导入失败，设置未改动'));
        } finally {
          setImporting(false);
        }
      },
    });
  };

  return (
    <PageSection
      title="配置备份与迁移"
      subtitle="导出全部偏好到 JSON，换机或重装后可导入恢复；备份不含密钥明文"
      dense
    >
      <div className="dc-card-pad">
        <div className="dc-backup-row" data-search="">
        <div className="dc-backup-text">
          <div className="dc-backup-title">导出 / 导入设置</div>
          <div className="dc-backup-help">
            备份包含出片、文案、分析、字幕、网关、下载与硬件等偏好；API Key 与 Token
            以掩码导出，同机导入保持原值，换机后需在「引擎」页重新填写。
          </div>
        </div>
        <div className="dc-backup-actions">
          <Button loading={exporting} onClick={() => void doExport()}>
            导出备份…
          </Button>
          <Button type="primary" loading={importing} onClick={() => void doImport()}>
            导入备份…
          </Button>
        </div>
        </div>
      </div>
    </PageSection>
  );
}
