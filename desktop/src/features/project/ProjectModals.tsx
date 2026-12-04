import { App as AntdApp, Button, Input, Modal } from 'antd';
import { useState } from 'react';
import type { Project } from '@dramaclip/protocol';
import { pickFolder } from '../../services/client';
import { tokens , layout } from '../../styles/theme';

/** 建剧与重命名弹窗：从 ProjectsPage 拆出，页面文件只留编排（§8 max-lines）。
 * 统一 Overlay 规格（卷二 #11/#12）：宽 720 与引擎域弹窗同宽、标题/footer 走 antd 默认
 * （16/24 · 右对齐）——同族小表单禁第三种写法。批量新增（batch_create）落地前保持
 * 单目录，不摆假控件。 */
export function RenameModal({
  target,
  onClose,
  onRename,
}: {
  target: Project | null;
  onClose: () => void;
  onRename: (name: string) => void;
}) {
  const [name, setName] = useState('');
  const initial = target?.name ?? '';
  return (
    <Modal
      title="重命名项目"
      open={target !== null}
      width={layout.overlay.width}
      okButtonProps={{ disabled: name.trim() === '' }}
      onOk={() => { onRename(name.trim()); }}
      onCancel={onClose}
      afterOpenChange={(opened) => {
        if (opened) setName(initial);
      }}
    >
      <Input
        value={name}
        onChange={(event) => {
          setName(event.target.value);
        }}
      />
    </Modal>
  );
}

function CreateProjectForm({
  name,
  folder,
  onName,
  onPick,
}: {
  name: string;
  folder: string;
  onName: (value: string) => void;
  onPick: () => void;
}) {
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceLg }}>
      <label style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceSm }}>
        <span style={{ fontSize: tokens.text.body.size, lineHeight: tokens.text.body.leading, color: tokens.textSecondary }}>项目名称</span>
        <Input
          value={name}
          onChange={(event) => {
            onName(event.target.value);
          }}
          placeholder="如：复仇千金"
        />
      </label>
      <label style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceSm }}>
        <span style={{ fontSize: tokens.text.body.size, lineHeight: tokens.text.body.leading, color: tokens.textSecondary }}>剧集文件夹</span>
        <div style={{ display: 'flex', gap: tokens.spaceSm }}>
          <Input value={folder} readOnly placeholder="选择包含视频文件的文件夹" />
          <Button onClick={onPick}>选择文件夹</Button>
        </div>
      </label>
    </div>
  );
}

export function CreateProjectModal({
  open,
  onClose,
  onCreate,
}: {
  open: boolean;
  onClose: () => void;
  onCreate: (name: string, folder: string) => Promise<void>;
}) {
  const [name, setName] = useState('');
  const [folder, setFolder] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const { message } = AntdApp.useApp();

  const onPick = async () => {
    const picked = await pickFolder();
    if (picked !== null) {
      setFolder(picked);
      if (name.trim() === '') {
        setName(picked.replaceAll('\\', '/').split('/').pop() ?? '');
      }
    }
  };

  const onSubmit = async () => {
    setSubmitting(true);
    try {
      await onCreate(name.trim(), folder);
      setName('');
      setFolder('');
      onClose();
    } catch (error: unknown) {
      // 失败必须说话：此前只有 try/finally，创建/扫集失败时弹窗停在原地、按钮转完
      // 就复位，用户看到的是「点了新建项目没反应」（含 RPC 超时/目录里没视频）。
      // 弹窗不关，用户改完目录可以直接重试。
      const reason = error instanceof Error && error.message !== '' ? error.message : String(error);
      const timedOut = reason.includes('RPC 超时');
      message.error(
        timedOut
          ? `建项目/扫集超时：服务可能正忙着出片。项目若已建好，可在详情页重新扫描；失败原因：${reason}`
          : `建项目失败：${reason}`,
      );
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Modal
      title="新建项目"
      open={open}
      width={layout.overlay.width}
      onOk={() => void onSubmit()}
      okText="创建并扫描"
      okButtonProps={{ disabled: name.trim() === '' || folder === '', loading: submitting }}
      onCancel={onClose}
    >
      <CreateProjectForm
        name={name}
        folder={folder}
        onName={setName}
        onPick={() => void onPick()}
      />
    </Modal>
  );
}
