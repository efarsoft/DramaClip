/** 「试跑一条」弹窗：低频免文案全链入口，需要自选一部剧；编排与进度仍在 TrialRunCard。 */
import { Empty, Modal, Select, Spin } from 'antd';
import type { ReactElement } from 'react';
import { useEffect, useState } from 'react';
import { listWorks, projectApi } from '../../services/client';
import { tokens } from '../../styles/theme';
import { TrialRunCard } from './TrialRunCard';

interface DramaOption {
  readonly id: string;
  readonly name: string;
}

function TrialRunPicker(): ReactElement {
  const [options, setOptions] = useState<DramaOption[] | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [error, setError] = useState('');

  useEffect(() => {
    let stopped = false;
    void Promise.all([projectApi.list(), listWorks()])
      .then(([projects, works]) => {
        if (stopped) return;
        const withWork = new Set(works.map((work) => work.project_id));
        const preferred = projects.find((project) => !withWork.has(project.id)) ?? projects[0] ?? null;
        setOptions(projects.map((project) => ({ id: project.id, name: project.name })));
        setSelected(preferred === null ? null : preferred.id);
      })
      .catch((reason: unknown) => {
        if (!stopped) setError(reason instanceof Error ? reason.message : String(reason));
      });
    return () => {
      stopped = true;
    };
  }, []);

  if (error !== '') {
    return <div style={{ color: tokens.errorText, fontSize: tokens.text.meta.size }}>{`剧列表取不到：${error}`}</div>;
  }
  if (options === null) {
    return (
      <div style={{ paddingBlock: tokens.spaceLg }}>
        <Spin size="small" />
      </div>
    );
  }
  if (options.length === 0) {
    return (
      <div style={{ fontSize: tokens.text.meta.size, color: tokens.textTertiary }}>
        还没有导入剧——先到剧库导入新剧，再回来试跑第一条成片。
      </div>
    );
  }

  const chosen = options.find((option) => option.id === selected) ?? options[0];
  if (chosen === undefined) return <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} />;

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceMd }}>
      <Select
        style={{ width: '100%' }}
        value={chosen.id}
        options={options.map((option) => ({ value: option.id, label: option.name }))}
        onChange={(value: string) => { setSelected(value); }}
      />
      <TrialRunCard projectId={chosen.id} projectName={chosen.name} />
    </div>
  );
}

export function TrialRunModal({ open, onClose }: { readonly open: boolean; readonly onClose: () => void }): ReactElement {
  return (
    <Modal title="试跑一条成片（免文案模式）" open={open} onCancel={onClose} footer={null} width={580} destroyOnHidden>
      {open ? <TrialRunPicker /> : null}
    </Modal>
  );
}
