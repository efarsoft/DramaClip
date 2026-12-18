/** 偏好设置页 V2（2026-12 对齐设计稿 #view-settings）：数据/过滤在 hooks，本文件只装配。 */
import { Alert, Button } from 'antd';
import { useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { PageSection, PageShell } from '../../components/layout/PageKit';
import { SpecSectionCard } from './SettingsFields';
import {
  AnchorNav,
  EngineStrip,
  SaveBar,
  SettingsHeader,
  StorageGroup,
} from './SettingsChrome';
import { useSettingsDraft } from './useSettingsDraft';
import {
  computeVisibility,
  useActiveAnchor,
} from './settingsNavigation';
import './settingsWorkspace.css';

export function SettingsPage(): React.ReactElement {
  const navigate = useNavigate();
  const draftApi = useSettingsDraft();
  const { draft, original, loadError, reload, sections } = draftApi;
  const [query, setQuery] = useState('');

  const visibility = useMemo(
    () => computeVisibility(sections, draft, query),
    [sections, draft, query],
  );
  const anchorIds = visibility.anchorIds;
  const activeAnchor = useActiveAnchor([...anchorIds], draft !== null);

  const sectionByAnchor = useMemo(() => {
    const map = new Map<string, (typeof sections)[number]>();
    for (const section of sections) {
      map.set(section.id === 'production' ? 'sec-production' : `sec-${section.id}`, section);
    }
    return map;
  }, [sections]);

  if (draft === null || original === null) {
    return (
      <PageShell>
        <PageSection>
          {loadError !== '' ? (
            <Alert
              type="error"
              showIcon
              title={loadError}
              action={<Button size="small" onClick={() => { void reload(); }}>重试</Button>}
            />
          ) : (
            '加载中…'
          )}
        </PageSection>
      </PageShell>
    );
  }

  const changedKeys = Object.keys(draft).filter((key) => draft[key] !== original[key]);

  return (
    <PageShell>
      <div className="dc-settings">
        <SettingsHeader query={query} onQuery={setQuery} />
        <EngineStrip onOpenEngines={() => { void navigate('/engines'); }} />

        <div className="dc-settings-layout">
          <AnchorNav visibleIds={anchorIds} active={activeAnchor} />

          <div className="dc-set-main">
            {!visibility.anyResult && (
              <PageSection>
                <div className="dc-empty-search">没有匹配「{query}」的设置项，换个关键词试试。</div>
              </PageSection>
            )}

            {visibility.sections.map((vis) => {
              const meta = sectionByAnchor.get(vis.anchorId);
              if (!meta) return null;
              return (
                <SpecSectionCard
                  key={meta.id}
                  id={vis.anchorId}
                  title={meta.title}
                  subtitle={meta.subtitle}
                  advancedTitle={meta.advancedTitle}
                  visibility={vis}
                  draft={draft}
                  searching={query.trim() !== ''}
                  onPatch={draftApi.patchDraft}
                />
              );
            })}

            {anchorIds.has('sec-storage') && (
              <StorageGroup
                extraVisible={visibility.extra}
                outputDir={draft['export.output_dir'] ?? ''}
                savedOutputDir={original['export.output_dir'] ?? ''}
                onOutputChange={(next) => { draftApi.patchDraft('export.output_dir', next); }}
                onImported={reload}
              />
            )}
          </div>
        </div>

        {changedKeys.length > 0 && (
          <SaveBar
            count={changedKeys.length}
            saving={draftApi.saving}
            onReset={draftApi.resetDraft}
            onSave={() => {
              void draftApi.saveChanged(changedKeys);
            }}
          />
        )}
      </div>
    </PageShell>
  );
}
