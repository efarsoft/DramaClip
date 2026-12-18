/** 剧级默认话术（变现模式）：本剧未逐条选过话术的方案，发布包按这里的话术。
 *
 *  CTA 是「这部剧走 IAA 免费还是充值解锁」的业务属性，属剧不属创作配方——所以放在
 *  项目级（`projects.settings.publish.cta_id`），一次设定全剧生效；单条方案仍可在
 *  发布包里逐条覆盖（`set_cta`）。服务端解析见 api/narration.py 的 `_project_cta_default`。
 *  选项镜像 `publish_pack.CTA_VARIANTS`（iaa_free / paid_suspense）。 */
import { App as AntdApp, Select } from 'antd';
import { useEffect, useState, type ReactElement } from 'react';
import { projectApi } from '../../services/client';
import { errorText } from '../engines/errorText';
import { tokens } from '../../styles/theme';

const CTA_KEY = 'publish.cta_id';
// 与服务端 publish_pack.CTA_VARIANTS 同步的两档变现话术（新增变体要两头一起加）。
const CTA_OPTIONS: readonly { value: string; label: string }[] = [
  { value: 'iaa_free', label: '免费看全集（红果/免费剧）' },
  { value: 'paid_suspense', label: '充值解锁悬念' },
];

export function ProjectCtaField({ projectId }: { projectId: string }): ReactElement {
  const { message } = AntdApp.useApp();
  const [value, setValue] = useState('');
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (projectId === '') return;
    let active = true;
    projectApi
      .get(projectId)
      .then((detail) => {
        if (!active) return;
        const stored = detail.project.settings?.[CTA_KEY];
        setValue(typeof stored === 'string' ? stored : '');
      })
      .catch(() => undefined);
    return () => {
      active = false;
    };
  }, [projectId]);

  const change = (next: string): void => {
    setSaving(true);
    // 空值＝清除剧默认（用 null，让方案回落到「无话术」而非脏字符串）
    projectApi
      .updateSettings(projectId, { [CTA_KEY]: next === '' ? null : next })
      .then(() => {
        setValue(next);
        message.success(next === '' ? '已清除剧级默认话术' : '已设为本剧默认话术');
      })
      .catch((error: unknown) => {
        message.error(errorText(error, '保存失败'));
      })
      .finally(() => {
        setSaving(false);
      });
  };

  return (
    <span style={{ display: 'inline-flex', alignItems: 'center', gap: tokens.spaceXs }}>
      <span style={{ fontSize: tokens.text.meta.size, color: tokens.textTertiary }}>本剧默认话术</span>
      <Select
        size="small"
        style={{ width: 200 }}
        loading={saving}
        aria-label="本剧默认话术"
        value={value}
        placeholder="未设（各方案单独选）"
        options={[{ value: '', label: '未设（各方案单独选）' }, ...CTA_OPTIONS]}
        onChange={(next: string) => {
          change(next);
        }}
      />
    </span>
  );
}
