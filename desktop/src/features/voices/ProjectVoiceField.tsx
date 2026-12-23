/** 项目旁白选择（规格 05 §2）：一行说清「现在是谁在念」+ 换人 + 解绑。
 *
 *  没绑卡时括号里必须是**实际生效**的声音（服务端解析链算出来），不是空白：
 *  留空会逼用户先出片才知道自己听的是谁。
 */
import { SoundOutlined } from '@ant-design/icons';
import { Button, Popconfirm, Select } from 'antd';
import { useCallback, useEffect, useState, type ReactElement } from 'react';
import { useParams } from 'react-router-dom';
import type { ProjectVoiceState, VoiceProfileView } from '@dramaclip/protocol';
import { PageSection } from '../../components/layout/PageKit';
import { voiceApi } from '../../services/client';
import { tokens } from '../../styles/theme';
import { capabilityLabel, engineLabel } from './voiceLibrary';
import { useVoiceLibrary } from './useVoiceLibrary';

const LABEL_WIDTH = 250;
const CONTROL_WIDTH = 320;

/** 路由嵌入的懒加载块（router.tsx 不传 props）：projectId 缺省时自取路由参数，
 *  与 OverviewBlock 同一模式；直挂时也可显式传。 */
export function ProjectVoiceSection({ projectId }: { projectId?: string }): ReactElement {
  const params = useParams();
  const id = projectId ?? params.projectId ?? '';
  const library = useVoiceLibrary();
  const [state, setState] = useState<ProjectVoiceState | null>(null);
  const [error, setError] = useState('');

  const load = useCallback(async (): Promise<void> => {
    try {
      setState(await voiceApi.projectState(id));
      setError('');
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }, [id]);

  useEffect(() => {
    void load();
  }, [load]);

  const options = (library.items ?? [])
    .filter((item: VoiceProfileView) => item.archived_at === null)
    .map((item) => ({
      value: item.id,
      label: item.usable
        ? `${item.name} · ${capabilityLabel(item)}`
        : `${item.name}（质检没过）`,
      disabled: !item.usable,
    }));

  const choose = (profileId: string | null): void => {
    void library.bind(id, profileId).then(load);
  };

  const bound =
    state === null ? undefined : (library.items ?? []).find((item) => item.id === state.voice_profile_id);

  return (
    <PageSection title="旁白音色">
      <div style={{ display: 'flex', alignItems: 'flex-start', gap: tokens.spaceMd, flexWrap: 'wrap' }}>
        <div style={{ width: LABEL_WIDTH, fontSize: tokens.text.body.size, color: tokens.textSecondary }}>
          旁白
        </div>
        <div style={{ width: CONTROL_WIDTH, display: 'flex', flexDirection: 'column', gap: tokens.spaceSm }}>
          <Body
            state={state}
            error={error}
            boundName={bound?.name ?? ''}
            boundCapability={bound === undefined ? '' : capabilityLabel(bound)}
            options={options}
            busy={library.busy !== ''}
            onChoose={choose}
            onPreview={() => {
              if (bound !== undefined) void library.preview(bound);
            }}
          />
          {library.failed !== '' && (
            <span style={{ fontSize: tokens.text.badge.size, color: tokens.colorError }}>{library.failed}</span>
          )}
        </div>
      </div>
    </PageSection>
  );
}

function Body({
  state,
  error,
  boundName,
  boundCapability,
  options,
  busy,
  onChoose,
  onPreview,
}: {
  state: ProjectVoiceState | null;
  error: string;
  boundName: string;
  boundCapability: string;
  options: { value: string; label: string; disabled: boolean }[];
  busy: boolean;
  onChoose: (profileId: string | null) => void;
  onPreview: () => void;
}): ReactElement {
  const note = { fontSize: tokens.text.badge.size, color: tokens.textTertiary };
  if (error !== '') return <span style={{ ...note, color: tokens.colorWarning }}>读不出当前旁白：{error}</span>;
  if (state === null) return <span style={note}>读取中…</span>;
  const fallback = state.effective_voice === '' ? '未设置（出片时会提示）' : state.effective_voice;
  return (
    <>
      <span data-testid="project-voice-current" style={{ fontSize: tokens.text.body.size, color: tokens.textPrimary }}>
        {state.inherited
          ? `跟随全局（当前：${fallback}）`
          : `${boundName === '' ? state.name : boundName}${boundCapability === '' ? '' : ` · ${boundCapability}`} · ${engineLabel(state.engine)}`}
      </span>
      {state.problem !== '' && (
        <span style={{ ...note, color: tokens.colorWarning }}>现在出片会失败：{state.problem}</span>
      )}
      <span style={{ display: 'inline-flex', gap: tokens.spaceSm, alignItems: 'center' }}>
        <Select
          size="small"
          style={{ minWidth: 200 }}
          placeholder="换成音色库里的一个"
          value={state.inherited ? undefined : state.voice_profile_id}
          options={options}
          disabled={busy || options.length === 0}
          onChange={(value: string) => {
            onChoose(value);
          }}
        />
        {!state.inherited && (
          <>
            <Button size="small" icon={<SoundOutlined />} loading={busy} onClick={onPreview}>
              试听
            </Button>
            <Popconfirm
              title="解绑这个旁白？"
              description="解绑后回到全局音色，不是「没有声音」"
              okText="解绑"
              cancelText="算了"
              onConfirm={() => {
                onChoose(null);
              }}
            >
              <Button size="small" disabled={busy}>
                解绑
              </Button>
            </Popconfirm>
          </>
        )}
      </span>
      {options.length === 0 && <span style={note}>音色库里还没有能用的卡——先去引擎页「音色库」建一个</span>}
    </>
  );
}
