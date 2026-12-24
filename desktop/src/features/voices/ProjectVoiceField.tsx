/** 项目旁白选择（规格 05 §2）：一行说清「现在是谁在念」+ 换人 + 解绑。
 *
 *  没绑卡时括号里必须是**实际生效**的声音（服务端解析链算出来），不是空白：
 *  留空会逼用户先出片才知道自己听的是谁。
 */
import { SoundOutlined } from '@ant-design/icons';
import { App as AntdApp, Button, Popconfirm, Select } from 'antd';
import { useCallback, useEffect, useState, type ReactElement } from 'react';
import { useParams } from 'react-router-dom';
import type { ProjectVoiceState, VoiceProfileView } from '@dramaclip/protocol';
import { PageSection } from '../../components/layout/PageKit';
import { projectApi, voiceApi } from '../../services/client';
import { tokens } from '../../styles/theme';
import { capabilityLabel, effectiveVoiceLabel, engineLabel } from './voiceLibrary';
import { useVoiceLibrary } from './useVoiceLibrary';

/** 路由嵌入的懒加载块（router.tsx 不传 props）：projectId 缺省时自取路由参数，
 *  与 OverviewBlock 同一模式；直挂时也可显式传。 */
export function ProjectVoiceSection({ projectId }: { projectId?: string }): ReactElement {
  const params = useParams();
  const id = projectId ?? params.projectId ?? '';
  const { message } = AntdApp.useApp();
  const library = useVoiceLibrary();
  const [state, setState] = useState<ProjectVoiceState | null>(null);
  const [error, setError] = useState('');
  const [cloning, setCloning] = useState(false);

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

  /** 从本剧已分析台词里克隆主角声音，并直接绑为本剧旁白（两步合成一个动作，
   *  用户点的是「给这部剧换主角音色」，不该再让他去音色库手动找刚建的卡）。 */
  const cloneLead = async (): Promise<void> => {
    setCloning(true);
    try {
      const created = await voiceApi.extractFromProject(id);
      await projectApi.setVoice(id, created.id);
      await library.reload();
      await load();
      message.success(`已克隆「${created.name}」并设为本剧旁白`);
    } catch (err: unknown) {
      message.error(err instanceof Error ? err.message : String(err));
    } finally {
      setCloning(false);
    }
  };

  const bound =
    state === null ? undefined : (library.items ?? []).find((item) => item.id === state.voice_profile_id);

  return (
    <PageSection title="旁白音色">
      <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceSm, minWidth: 0 }}>
        <div style={{ fontSize: tokens.text.body.size, color: tokens.textSecondary }}>旁白</div>
        <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceSm, minWidth: 0 }}>
          <Body
            state={state}
            error={error}
            boundName={bound?.name ?? ''}
            boundCapability={bound === undefined ? '' : capabilityLabel(bound)}
            inheritedVoice={
              state === null ? '' : effectiveVoiceLabel(state.effective_voice, library.items)
            }
            options={options}
            busy={library.busy !== '' || cloning}
            cloning={cloning}
            onClone={() => {
              void cloneLead();
            }}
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
  inheritedVoice,
  options,
  busy,
  cloning,
  onClone,
  onChoose,
  onPreview,
}: {
  state: ProjectVoiceState | null;
  error: string;
  boundName: string;
  boundCapability: string;
  inheritedVoice: string;
  options: { value: string; label: string; disabled: boolean }[];
  busy: boolean;
  cloning: boolean;
  onClone: () => void;
  onChoose: (profileId: string | null) => void;
  onPreview: () => void;
}): ReactElement {
  const note = { fontSize: tokens.text.badge.size, color: tokens.textTertiary };
  if (error !== '') return <span style={{ ...note, color: tokens.colorWarning }}>读不出当前旁白：{error}</span>;
  if (state === null) return <span style={note}>读取中…</span>;
  const fallback = inheritedVoice === '' ? '未设置（出片时会提示）' : inheritedVoice;
  return (
    <>
      <span
        data-testid="project-voice-current"
        style={{
          display: 'block',
          minWidth: 0,
          fontSize: tokens.text.body.size,
          lineHeight: 1.6,
          color: tokens.textPrimary,
          overflowWrap: 'anywhere',
        }}
      >
        {state.inherited
          ? `跟随全局（当前：${fallback}）`
          : `${boundName === '' ? state.name : boundName}${boundCapability === '' ? '' : ` · ${boundCapability}`} · ${engineLabel(state.engine)}`}
      </span>
      {state.problem !== '' && (
        <span style={{ ...note, color: tokens.colorWarning }}>现在出片会失败：{state.problem}</span>
      )}
      <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceSm, minWidth: 0 }}>
        <Select
          size="small"
          style={{ width: '100%' }}
          placeholder="换成音色库里的一个"
          value={state.inherited ? undefined : state.voice_profile_id}
          options={options}
          disabled={busy || options.length === 0}
          onChange={(value: string) => {
            onChoose(value);
          }}
        />
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: tokens.spaceSm, alignItems: 'center' }}>
          <Button
            size="small"
            loading={cloning}
            disabled={busy && !cloning}
            title="自动挑本剧台词最多的角色，抽一段干净台词克隆音色，并设为本剧旁白"
            onClick={onClone}
          >
            克隆本剧主角音色
          </Button>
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
        </div>
      </div>
      {options.length === 0 && <span style={note}>音色库里还没有能用的卡——先去引擎页「音色库」建一个</span>}
    </>
  );
}
