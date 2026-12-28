/** 剧级背景资料包：有效增量自检与写稿唯一允许引用的外部事实源。
 *
 *  数据存 `projects.settings.background_pack`（{"items": [...]}）；条目字段：
 *  id / type / title / content / source / rights。用 JSON 文本编辑，保存前校验形状，
 *  服务端再按 background_pack.validate_pack 严格校验。 */
import { App as AntdApp, Button, Input, Modal } from 'antd';
import { useEffect, useState, type ReactElement } from 'react';
import { projectApi } from '../../services/client';
import { errorText } from '../engines/errorText';
import { tokens } from '../../styles/theme';

const PACK_KEY = 'background_pack';

function itemsOf(raw: unknown): unknown[] {
  if (Array.isArray(raw)) return raw;
  if (raw !== null && typeof raw === 'object') {
    const record = raw as Record<string, unknown>;
    return Array.isArray(record.items) ? record.items : [];
  }
  return [];
}

function initialRaw(raw: unknown): unknown {
  if (typeof raw === 'string') {
    try {
      return JSON.parse(raw) as unknown;
    } catch {
      return [];
    }
  }
  return raw;
}

export function ProjectBackgroundPackField({ projectId }: { projectId: string }): ReactElement {
  const { message } = AntdApp.useApp();
  const [count, setCount] = useState(0);
  const [open, setOpen] = useState(false);
  const [text, setText] = useState('[]');
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (projectId === '') return;
    let active = true;
    projectApi
      .get(projectId)
      .then((detail) => {
        if (!active) return;
        const raw = initialRaw(detail.project.settings?.[PACK_KEY]);
        const items = itemsOf(raw);
        setCount(items.length);
        setText(JSON.stringify(items, null, 2));
      })
      .catch(() => undefined);
    return () => {
      active = false;
    };
  }, [projectId]);

  const save = async (): Promise<void> => {
    let parsed: unknown;
    try {
      parsed = JSON.parse(text) as unknown;
    } catch {
      message.error('背景资料必须是合法 JSON（数组或 {"items": [...]}）');
      return;
    }
    const items = itemsOf(parsed);
    if (!Array.isArray(parsed) && items.length === 0 && parsed !== null && typeof parsed === 'object') {
      const record = parsed as Record<string, unknown>;
      if (!Array.isArray(record.items)) {
        message.error('背景资料格式应为条目数组或 {"items": [...]}');
        return;
      }
    }
    setSaving(true);
    try {
      await projectApi.updateSettings(projectId, { [PACK_KEY]: { items } });
      setCount(items.length);
      setOpen(false);
      message.success(items.length === 0 ? '已清空背景资料' : `已保存背景资料 ${String(items.length)} 条`);
    } catch (error: unknown) {
      message.error(errorText(error, '保存失败'));
    } finally {
      setSaving(false);
    }
  };

  const clear = async (): Promise<void> => {
    setSaving(true);
    try {
      await projectApi.updateSettings(projectId, { [PACK_KEY]: null });
      setCount(0);
      setText('[]');
      setOpen(false);
      message.success('已清空背景资料');
    } catch (error: unknown) {
      message.error(errorText(error, '清空失败'));
    } finally {
      setSaving(false);
    }
  };

  return (
    <span style={{ display: 'inline-flex', alignItems: 'center', gap: tokens.spaceXs }}>
      <span style={{ fontSize: tokens.text.meta.size, color: tokens.textTertiary }}>
        背景资料包
      </span>
      <span style={{ fontSize: tokens.text.meta.size, color: tokens.textSecondary }}>
        {count > 0 ? `${String(count)} 条` : '未设置'}
      </span>
      <Button size="small" onClick={() => { setOpen(true); }}>
        编辑
      </Button>
      <Modal
        open={open}
        title="本剧背景资料包"
        okText="保存"
        cancelText="取消"
        confirmLoading={saving}
        width={720}
        onOk={() => { void save(); }}
        onCancel={() => { setOpen(false); }}
        footer={(_, { OkBtn, CancelBtn }) => (
          <>
            <Button danger loading={saving} onClick={() => { void clear(); }}>
              清空
            </Button>
            <CancelBtn />
            <OkBtn />
          </>
        )}
      >
        <p style={{ fontSize: tokens.text.meta.size, color: tokens.textTertiary, marginBottom: tokens.spaceSm }}>
          只允许引用这里提供的资料。每条字段：id、type（industry/genre/real_world/other）、
          title、content、source、rights（user_supplied/licensed/study_reference）。
          没有资料时模型只写基于剧情的分析或观点，不编外部事实。
        </p>
        <Input.TextArea
          value={text}
          rows={14}
          disabled={saving}
          onChange={(event) => { setText(event.target.value); }}
          aria-label="背景资料 JSON"
        />
      </Modal>
    </span>
  );
}
