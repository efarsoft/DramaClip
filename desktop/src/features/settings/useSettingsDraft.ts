/** 设置页数据面：settings.get 全量载入、目录选项异步注入、差异保存。
 *
 * 从 SettingsPage 抽出，让页面组件只负责布局与交互；保存成功后整体 reload，
 * 服务端回填（如自动生成的 token、归一化值）能回到草稿。
 */
import { App as AntdApp } from 'antd';
import { useCallback, useEffect, useMemo, useState } from 'react';
import { narrationApi, rpc, subtitleApi } from '../../services/client';
import { errorText } from '../engines/errorText';
import {
  buildSections,
  type CatalogName,
  type DynamicOptions,
  type Option,
  type SectionSpec,
  type SettingsMap,
} from './sections';

export interface SettingsDraftApi {
  original: SettingsMap | null;
  draft: SettingsMap | null;
  saving: boolean;
  loadError: string;
  sections: readonly SectionSpec[];
  reload: () => Promise<void>;
  patchDraft: (key: string, value: string) => void;
  resetDraft: () => void;
  saveChanged: (changedKeys: readonly string[]) => Promise<void>;
}

export function useSettingsDraft(): SettingsDraftApi {
  const { message } = AntdApp.useApp();
  const [original, setOriginal] = useState<SettingsMap | null>(null);
  const [draft, setDraft] = useState<SettingsMap | null>(null);
  const [saving, setSaving] = useState(false);
  const [loadError, setLoadError] = useState('');

  const reload = useCallback(async () => {
    setLoadError('');
    try {
      const values = await rpc<SettingsMap>('settings.get');
      setOriginal(values);
      setDraft({ ...values });
    } catch (error) {
      setLoadError(errorText(error, '偏好设置加载失败'));
    }
  }, []);

  useEffect(() => {
    void reload();
  }, [reload]);

  const [catalog, setCatalog] = useState<{ styles: Option[]; presets: Option[] }>({
    styles: [],
    presets: [],
  });
  const [problems, setProblems] = useState<Record<CatalogName, string>>({
    styles: '',
    presets: '',
  });

  const loadCatalog = useCallback((catalogName: CatalogName) => {
    const options: Promise<Option[]> =
      catalogName === 'styles'
        ? narrationApi
            .listStyles()
            .then((styles) => styles.map((style) => ({ label: style.name, value: style.style_id })))
        : subtitleApi
            .listPresets()
            .then((presets) =>
              presets.map((preset) => ({ label: preset.preset_name, value: preset.preset_id })),
            );
    void options
      .then((next) => {
        setCatalog((prev) => ({ ...prev, [catalogName]: next }));
        setProblems((prev) => ({ ...prev, [catalogName]: '' }));
      })
      .catch((error: unknown) => {
        setProblems((prev) => ({
          ...prev,
          [catalogName]: errorText(error, '服务端未给出原因'),
        }));
      });
  }, []);

  useEffect(() => {
    loadCatalog('styles');
    loadCatalog('presets');
  }, [loadCatalog]);

  const dynamic: DynamicOptions = useMemo(
    () => ({ styles: catalog.styles, presets: catalog.presets, problems, retry: loadCatalog }),
    [catalog, problems, loadCatalog],
  );
  const sections = useMemo(() => buildSections(dynamic), [dynamic]);

  const patchDraft = useCallback((key: string, value: string): void => {
    setDraft((prev) => (prev === null ? prev : { ...prev, [key]: value }));
  }, []);

  const resetDraft = useCallback((): void => {
    if (original !== null) setDraft({ ...original });
  }, [original]);

  const saveChanged = useCallback(
    async (changedKeys: readonly string[]): Promise<void> => {
      if (draft === null || original === null) return;
      setSaving(true);
      try {
        const values = Object.fromEntries(
          changedKeys.map((key) => [key, draft[key] ?? '']),
        );
        await rpc('settings.update', { values });
        message.success('设置已保存');
        await reload();
      } catch (error) {
        message.error(error instanceof Error ? error.message : String(error));
      } finally {
        setSaving(false);
      }
    },
    [draft, original, message, reload],
  );

  return {
    original,
    draft,
    saving,
    loadError,
    sections,
    reload,
    patchDraft,
    resetDraft,
    saveChanged,
  };
}
