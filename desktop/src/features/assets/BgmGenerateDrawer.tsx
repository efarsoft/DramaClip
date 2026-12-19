/**
 * BGM AI 生成抽屉：从引擎中心迁移到资源库 BGM 曲库——生成是内容生产动作，
 * 产物自动入曲库，与试听 / 导入 / 用于成片放在同一处。
 *
 * 引擎与端点配置仍在引擎中心：本抽屉只读当前生效的本地 / 云端状态并允许在
 * 云端启用时切回本地；模型下载、运行时安装、Fun-Music 端点管理不在这里复制。
 */
import { ThunderboltOutlined } from '@ant-design/icons';
import { Button, Checkbox, Drawer, Input, InputNumber, Select } from 'antd';
import { useCallback, useEffect, useState, type ReactElement } from 'react';
import type { BgmEmotion, BgmRuntimeStatus } from '@dramaclip/protocol';
import { bgmApi, modelsApi } from '../../services/client';
import { tokens } from '../../styles/theme';
import { BGM_EMOTIONS } from './bgmEmotions';
import { CloudDataNotice } from '../engines/CloudDataNotice';
import { useDomainTabState } from '../engines/CloudDomainUI';

const errText = (exc: unknown): string => (exc instanceof Error ? exc.message : String(exc));

export function BgmGenerateDrawer({
  open,
  onClose,
}: {
  open: boolean;
  onClose: () => void;
}): ReactElement {
  return (
    <Drawer
      title="AI 生成配乐"
      open={open}
      onClose={onClose}
      size={580}
      destroyOnHidden
      footer={null}
    >
      {open ? <GenerateBody /> : null}
    </Drawer>
  );
}

function GenerateBody(): ReactElement {
  const [runtime, setRuntime] = useState<BgmRuntimeStatus | null>(null);
  const [bf16Available, setBf16Available] = useState(false);
  const [notice, setNotice] = useState('');
  const [selected, setSelected] = useState<BgmEmotion[]>(['default']);
  const [perEmotion, setPerEmotion] = useState(1);
  const [duration, setDuration] = useState<120 | 180>(120);
  const [precision, setPrecision] = useState<'q8' | 'bf16'>('q8');
  const [caption, setCaption] = useState('');
  const [busy, setBusy] = useState(false);

  const refreshRuntime = useCallback(() => {
    bgmApi
      .runtimeStatus()
      .then(setRuntime)
      .catch(() => {
        setRuntime(null);
      });
  }, []);

  const { cloud, activeCloud } = useDomainTabState('music_cloud', refreshRuntime);
  const isCloud = activeCloud !== undefined;

  useEffect(() => {
    refreshRuntime();
  }, [refreshRuntime]);

  useEffect(() => {
    modelsApi
      .list()
      .then((models) => {
        setBf16Available(
          models.some(
            (model) =>
              model.model_id === 'audiocpp-ace-step-bf16' && model.status === 'installed',
          ),
        );
      })
      .catch(() => undefined);
  }, []);

  const useLocal = (): void => {
    void cloud.enableLocal().then(() => {
      refreshRuntime();
    });
  };

  const generate = async (): Promise<void> => {
    if (selected.length === 0) {
      setNotice('先勾选至少一种情绪');
      return;
    }
    setBusy(true);
    setNotice('');
    try {
      const trimmed = caption.trim();
      await bgmApi.generate({
        emotions: selected,
        per_emotion: perEmotion,
        duration_s: duration,
        caption: trimmed !== '' ? trimmed : undefined,
        ...(isCloud ? {} : { precision }),
      });
      setNotice(
        isCloud
          ? `云端生成任务已提交（${String(selected.length)} 情绪 × ${String(perEmotion)} 首）——`
            + '时长以模型返回为准，完成后自动入曲库'
          : `生成任务已提交（${String(selected.length)} 情绪 × ${String(perEmotion)} 首，`
            + `${String(duration)}s 档，${precision === 'bf16' ? 'BF16' : 'Q8'}）——`
            + '可关闭抽屉后台进行，完成后自动入曲库',
      );
    } catch (exc) {
      setNotice(`提交失败：${errText(exc)}`);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div style={{ display: 'grid', gap: tokens.spaceLg }}>
      <div style={{ display: 'grid', gap: tokens.spaceMd }}>
        <GenerateFields
          selected={selected}
          onSelected={setSelected}
          perEmotion={perEmotion}
          onPerEmotion={setPerEmotion}
          duration={duration}
          onDuration={setDuration}
          isCloud={isCloud}
          precision={precision}
          onPrecision={setPrecision}
          bf16Available={bf16Available}
          caption={caption}
          onCaption={setCaption}
        />
        <GenerateSubmitRow
          busy={busy}
          isCloud={isCloud}
          cloudName={activeCloud?.name}
          cloudModel={activeCloud?.model}
          runtime={runtime}
          notice={notice}
          onSubmit={() => {
            void generate();
          }}
          onUseLocal={useLocal}
        />
      </div>

      {isCloud && <CloudDataNotice domain="music_cloud" />}
      {!isCloud && runtime !== null && !runtime.installed && (
        <div style={{ fontSize: tokens.text.badge.size, color: tokens.textTertiary }}>
          本地运行环境未就绪，可去
          <a href="#/engines/runtime">「引擎 · 运行环境」</a>
          安装；只用云端 Fun-Music 可跳过。
        </div>
      )}
    </div>
  );
}

function GenerateFields({
  selected,
  onSelected,
  perEmotion,
  onPerEmotion,
  duration,
  onDuration,
  isCloud,
  precision,
  onPrecision,
  bf16Available,
  caption,
  onCaption,
}: {
  selected: BgmEmotion[];
  onSelected: (next: BgmEmotion[]) => void;
  perEmotion: number;
  onPerEmotion: (next: number) => void;
  duration: 120 | 180;
  onDuration: (next: 120 | 180) => void;
  isCloud: boolean;
  precision: 'q8' | 'bf16';
  onPrecision: (next: 'q8' | 'bf16') => void;
  bf16Available: boolean;
  caption: string;
  onCaption: (next: string) => void;
}): ReactElement {
  return (
    <>
      <Field label="情绪（可多选）">
        <Checkbox.Group
          options={BGM_EMOTIONS.map((emotion) => ({ label: emotion.label, value: emotion.key }))}
          value={selected}
          onChange={(values) => {
            onSelected(values);
          }}
        />
      </Field>

      <div style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceMd, flexWrap: 'wrap' }}>
        <span style={{ color: tokens.textSecondary }}>每种数量</span>
        <InputNumber
          min={1}
          max={5}
          value={perEmotion}
          onChange={(value) => {
            onPerEmotion(Number(value) || 1);
          }}
        />
        {isCloud ? (
          <span style={{ color: tokens.textTertiary }}>首 · 时长由云端模型决定</span>
        ) : (
          <>
            <span style={{ color: tokens.textSecondary }}>首 · 时长</span>
            <Select
              value={duration}
              style={{ width: 110 }}
              onChange={(value: 120 | 180) => {
                onDuration(value);
              }}
              options={[
                { value: 120, label: '120 秒' },
                { value: 180, label: '180 秒' },
              ]}
            />
          </>
        )}
      </div>

      {!isCloud && (
        <div style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceMd, flexWrap: 'wrap' }}>
          <span style={{ color: tokens.textSecondary }}>精度档</span>
          <Select
            aria-label="配乐模型精度"
            value={precision}
            style={{ width: 240 }}
            onChange={(value: 'q8' | 'bf16') => {
              onPrecision(value);
            }}
            options={[
              { value: 'q8', label: 'Q8（推荐，省显存）' },
              {
                value: 'bf16',
                label: bf16Available ? 'BF16（高精度）' : 'BF16（需先在引擎中心下载）',
                disabled: !bf16Available,
              },
            ]}
          />
        </div>
      )}

      <Input.TextArea
        rows={3}
        placeholder="补充描述（可选），例如：中式鼓点 + 低频脉冲，不要人声…"
        value={caption}
        onChange={(event) => {
          onCaption(event.target.value);
        }}
      />
    </>
  );
}

function GenerateSubmitRow({
  busy,
  isCloud,
  cloudName,
  cloudModel,
  runtime,
  notice,
  onSubmit,
  onUseLocal,
}: {
  busy: boolean;
  isCloud: boolean;
  cloudName?: string;
  cloudModel?: string;
  runtime: BgmRuntimeStatus | null;
  notice: string;
  onSubmit: () => void;
  onUseLocal: () => void;
}): ReactElement {
  return (
    <>
      <div style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceMd, flexWrap: 'wrap' }}>
        <Button
          type="primary"
          icon={<ThunderboltOutlined />}
          loading={busy}
          onClick={onSubmit}
        >
          提交生成
        </Button>
        <GenerateStatus
          isCloud={isCloud}
          cloudName={cloudName}
          cloudModel={cloudModel}
          runtime={runtime}
          onUseLocal={onUseLocal}
        />
      </div>
      {notice !== '' && (
        <div style={{ fontSize: tokens.text.meta.size, color: tokens.textSecondary }}>{notice}</div>
      )}
    </>
  );
}

function Field({ label, children }: { label: string; children: ReactElement }): ReactElement {
  return (
    <div style={{ display: 'grid', gap: tokens.spaceSm }}>
      <span style={{ fontSize: tokens.text.meta.size, color: tokens.textSecondary }}>{label}</span>
      {children}
    </div>
  );
}

function GenerateStatus({
  isCloud,
  cloudName,
  cloudModel,
  runtime,
  onUseLocal,
}: {
  isCloud: boolean;
  cloudName?: string;
  cloudModel?: string;
  runtime: BgmRuntimeStatus | null;
  onUseLocal: () => void;
}): ReactElement {
  if (isCloud) {
    return (
      <span
        style={{
          display: 'inline-flex',
          alignItems: 'center',
          gap: tokens.spaceSm,
          flexWrap: 'wrap',
          color: tokens.colorSuccess,
        }}
      >
        云端模型：{cloudName}（{cloudModel}）
        <Button size="small" onClick={onUseLocal}>
          切回本地
        </Button>
      </span>
    );
  }
  if (runtime === null) {
    return <span style={{ color: tokens.textTertiary }}>运行环境状态未知</span>;
  }
  if (runtime.installed) {
    return <span style={{ color: tokens.colorSuccess }}>本地运行环境就绪</span>;
  }
  return (
    <span style={{ color: tokens.colorWarning }}>
      本地运行环境未安装，提交后会失败；可先去「引擎 · 运行环境」处理
    </span>
  );
}
