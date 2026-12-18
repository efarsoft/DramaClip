/** 音色库读写（0.2.8 A-M2）：一份列表 + 若干动作，卡与项目选择共用。
 *
 *  动作失败一律把服务端原话摆出来（`failed`）：换音色失败被吞掉，用户会以为
 *  换成另一把嗓子只是「听着有点像」。
 */
import { App as AntdApp } from 'antd';
import { useCallback, useEffect, useState } from 'react';
import type { VoiceProfileView } from '@dramaclip/protocol';
import { pickAudioFile, projectApi, voiceApi } from '../../services/client';
import { nameFromPath, sortCards } from './voiceLibrary';
import { playProfilePreview } from './voicePreview';

export interface VoiceLibrary {
  /** null = 还没读到（首次加载）；[] = 确实一张都没有。 */
  items: VoiceProfileView[] | null;
  error: string;
  /** 全局动作（导入/提取/改名/归档/绑定）最近一次失败；在页顶统一展示，不广播到每张卡。 */
  failed: string;
  /** 按音色卡隔离的试听错误：只在对应卡内显示，避免一张卡失败铺满整屏。 */
  cardErrors: Record<string, string>;
  /** 正在跑的动作：'extract' / 'import' / 卡 id；同一时刻只允许一个，避免重复建卡。 */
  busy: string;
  reload: () => Promise<void>;
  extract: (projectId: string) => Promise<VoiceProfileView | null>;
  /** 导入一段现成人声做参考音（走系统选文件框，选完立刻建卡）。 */
  importReference: (engine: string) => Promise<void>;
  rename: (profileId: string, name: string) => Promise<void>;
  archive: (profileId: string) => Promise<void>;
  bind: (projectId: string, profileId: string | null) => Promise<void>;
  preview: (profile: VoiceProfileView) => Promise<void>;
}

/** 首次读取 + 动作状态机（读不到与「没有」分开报）。 */
function useVoiceStore(): Pick<
  VoiceLibrary,
  'items' | 'error' | 'failed' | 'busy' | 'reload'
> & { patch: (next: { busy?: string; failed?: string }) => void } {
  const [items, setItems] = useState<VoiceProfileView[] | null>(null);
  const [error, setError] = useState('');
  const [failed, setFailed] = useState('');
  const [busy, setBusy] = useState('');
  const reload = useCallback(async (): Promise<void> => {
    try {
      setItems(sortCards(await voiceApi.list()));
      setError('');
    } catch (err: unknown) {
      // 读不到就说读不到：空列表会被当成「一张卡都没有」，比报错更误导
      setError(err instanceof Error ? err.message : String(err));
    }
  }, []);
  useEffect(() => {
    void reload();
  }, [reload]);
  const patch = useCallback((next: { busy?: string; failed?: string }) => {
    if (next.busy !== undefined) setBusy(next.busy);
    if (next.failed !== undefined) setFailed(next.failed);
  }, []);
  return { items, error, failed, busy, reload, patch };
}

export function useVoiceLibrary(): VoiceLibrary {
  const { message } = AntdApp.useApp();
  const store = useVoiceStore();
  const { reload, patch } = store;
  // 试听错误按卡隔离：key=profile.id。单卡失败不写进全局 failed，避免整屏同一句报错。
  const [cardErrors, setCardErrors] = useState<Record<string, string>>({});

  /** 单个动作的统一壳：置忙 → 执行 → 重读列表 → 提示；失败把原话留在 `failed`。 */
  const mutate = useCallback(
    async (key: string, action: () => Promise<string>): Promise<void> => {
      patch({ busy: key, failed: '' });
      try {
        const done = await action();
        await reload();
        if (done !== '') message.success(done);
      } catch (err: unknown) {
        patch({ failed: err instanceof Error ? err.message : String(err) });
      } finally {
        patch({ busy: '' });
      }
    },
    [message, patch, reload],
  );

  const extract = useCallback(
    async (projectId: string): Promise<VoiceProfileView | null> => {
      patch({ busy: 'extract', failed: '' });
      try {
        const created = await voiceApi.extractFromProject(projectId);
        await reload();
        message.success('音色提取好了，试听一下再设旁白');
        return created;
      } catch (err: unknown) {
        patch({ failed: err instanceof Error ? err.message : String(err) });
        return null;
      } finally {
        patch({ busy: '' });
      }
    },
    [message, patch, reload],
  );

  const importReference = useCallback(
    async (engine: string): Promise<void> => {
      const path = await pickAudioFile();
      if (path === null || path === '') return; // 用户取消（null）与空路径都不当作失败
      await mutate('import', async () => {
        // 走 voice.import 而不是 voice.create：同内容复用、同名加后缀、超限当场拒，
        // 这三件都只有服务端知道（它才有库和内容摘要）。回执原话照抄，不在这里另编一句。
        const result = await voiceApi.importReference({
          path,
          engine,
          name: nameFromPath(path),
        });
        return result.message;
      });
    },
    [mutate],
  );

  const rename = useCallback(
    async (profileId: string, name: string): Promise<void> => {
      await mutate(profileId, async () => {
        await voiceApi.update(profileId, { name });
        return '名字改好了';
      });
    },
    [mutate],
  );

  const archive = useCallback(
    async (profileId: string): Promise<void> => {
      await mutate(profileId, async () => {
        const view = await voiceApi.archive(profileId);
        if (view.referenced_by > 0) {
          // 有权归档，但要说清后果：那些项目下次出片会报「音色已归档」
          message.warning(
            `还有 ${String(view.referenced_by)} 个项目绑着它，归档后那些项目出片会提示音色已归档`,
          );
        }
        return '已归档';
      });
    },
    [message, mutate],
  );

  const bind = useCallback(
    async (projectId: string, profileId: string | null): Promise<void> => {
      await mutate(profileId ?? 'unbind', async () => {
        const result = await projectApi.setVoice(projectId, profileId);
        return result.voice_profile_id === '' ? '已解绑，之后用全局音色' : `旁白改为：${result.name}`;
      });
    },
    [mutate],
  );

  const preview = useCallback(
    async (profile: VoiceProfileView): Promise<void> => {
      patch({ busy: profile.id, failed: '' });
      setCardErrors((prev) =>
        Object.fromEntries(Object.entries(prev).filter(([key]) => key !== profile.id)),
      );
      try {
        await playProfilePreview(profile);
      } catch (err: unknown) {
        const text = err instanceof Error ? err.message : String(err);
        setCardErrors((prev) => ({ ...prev, [profile.id]: text }));
        message.error('试听没成：见该音色卡上的原因');
      } finally {
        patch({ busy: '' });
      }
    },
    [message, patch],
  );

  return {
    items: store.items,
    error: store.error,
    failed: store.failed,
    cardErrors,
    busy: store.busy,
    reload,
    extract,
    importReference,
    rename,
    archive,
    bind,
    preview,
  };
}
