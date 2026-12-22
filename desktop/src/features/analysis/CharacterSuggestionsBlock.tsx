/** 全篇角色命名建议（M1）：系统从跨集对白推断「集|标签 → 名字」，用户确认才生效。
 *
 * 与同卡的逐集手改互补：每条都带原句证据，采纳只写精确集号键并由后端重建故事档案；
 * 忽略不写映射。建议跨集扫描，但键仍按集隔离，不假设不同集的同一个 S01 是同一人。
 */
import { App as AntdApp, Alert, Button, Tag, Tooltip } from 'antd';
import { useCallback, useEffect, useState } from 'react';
import type { ReactElement } from 'react';
import type { CharacterSuggestion } from '@dramaclip/protocol';
import { analysisApi } from '../../services/client';
import { tokens } from '../../styles/theme';

const META = {
  fontSize: tokens.text.meta.size,
  lineHeight: tokens.text.meta.leading,
} as const;

const EVIDENCE_LABEL: Record<string, string> = {
  self_report: '自报家门',
  vocative_reply: '对话称呼',
};

function evidenceText(item: CharacterSuggestion): string {
  const first = item.evidence[0];
  if (!first) return '';
  const kind = EVIDENCE_LABEL[first.kind] ?? '对白证据';
  return `${kind}：「${first.text}」`;
}

function SuggestionRow({
  item,
  busy,
  onAdopt,
  onDismiss,
}: {
  item: CharacterSuggestion;
  busy: boolean;
  onAdopt: (item: CharacterSuggestion) => void;
  onDismiss: (item: CharacterSuggestion) => void;
}): ReactElement {
  return (
    <div
      style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceSm, flexWrap: 'wrap' }}
    >
      <Tag style={{ marginInlineEnd: 0 }}>第{item.episode_number}集</Tag>
      <span style={{ ...META, color: tokens.textSecondary, fontFamily: tokens.fontFamilyMono }}>
        {item.label}
      </span>
      <span style={{ ...META, color: tokens.textTertiary }}>→</span>
      <strong style={{ fontSize: tokens.text.body.size }}>{item.name}</strong>
      <Tooltip title={evidenceText(item)}>
        <Tag color={item.confidence === 'high' ? 'green' : 'default'} style={{ marginInlineEnd: 0 }}>
          {item.confidence === 'high' ? '高可信' : '待确认'}
        </Tag>
      </Tooltip>
      {evidenceText(item) && (
        <span
          style={{
            ...META,
            color: tokens.textTertiary,
            flexBasis: '100%',
            overflow: 'hidden',
            textOverflow: 'ellipsis',
            whiteSpace: 'nowrap',
          }}
        >
          {evidenceText(item)}
        </span>
      )}
      <span style={{ display: 'flex', gap: tokens.spaceSm, marginLeft: 'auto' }}>
        <Button size="small" type="primary" loading={busy} onClick={() => { onAdopt(item); }}>
          采纳
        </Button>
        <Button size="small" type="text" disabled={busy} onClick={() => { onDismiss(item); }}>
          忽略
        </Button>
      </span>
    </div>
  );
}

function SuggestionList({
  items,
  busyKey,
  resolving,
  warnings,
  onResolve,
  onAdoptAll,
  onAdopt,
  onDismiss,
}: {
  items: CharacterSuggestion[];
  busyKey: string | null;
  resolving: boolean;
  warnings: string[];
  onResolve: () => void;
  onAdoptAll: () => void;
  onAdopt: (item: CharacterSuggestion) => void;
  onDismiss: (item: CharacterSuggestion) => void;
}): ReactElement {
  return (
    <div
      style={{
        display: 'flex',
        flexDirection: 'column',
        gap: tokens.spaceSm,
        borderTop: `1px solid ${tokens.borderSecondary}`,
        paddingTop: tokens.spaceSm,
      }}
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceSm }}>
        <strong style={{ fontSize: tokens.text.body.size }}>命名建议（{String(items.length)}）</strong>
        <span style={{ ...META, color: tokens.textTertiary }}>
          跨集扫描对白推断，采纳后写入本集映射并更新故事档案
        </span>
        <span style={{ marginLeft: 'auto', display: 'flex', gap: tokens.spaceSm }}>
          <Button size="small" loading={resolving} onClick={onResolve}>
            重新扫描
          </Button>
          <Button
            size="small"
            type="primary"
            disabled={items.length === 0}
            loading={busyKey === '__all__'}
            onClick={onAdoptAll}
          >
            全部采纳
          </Button>
        </span>
      </div>

      {warnings.map((warning) => (
        <Alert key={warning} type="warning" showIcon title={warning} style={{ paddingBlock: 4 }} />
      ))}

      {items.map((item) => (
        <SuggestionRow
          key={item.speaker_key}
          item={item}
          busy={busyKey === item.speaker_key || busyKey === '__all__'}
          onAdopt={onAdopt}
          onDismiss={onDismiss}
        />
      ))}
    </div>
  );
}

export function CharacterSuggestionsBlock({
  projectId,
  onApplied,
}: {
  projectId: string;
  /** 采纳落映射并重建档案后：父层刷新映射、集详情/概览等外部数据。 */
  onApplied?: () => void;
}): ReactElement {
  const { message } = AntdApp.useApp();
  const [items, setItems] = useState<CharacterSuggestion[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [resolving, setResolving] = useState(false);
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [warnings, setWarnings] = useState<string[]>([]);

  const refresh = useCallback(async (): Promise<void> => {
    try {
      const res = await analysisApi.characterSuggestions(projectId, 'pending');
      setItems(res.suggestions);
    } catch {
      /* 建议是增强能力，读不到不挡人物卡主流程 */
    } finally {
      setLoaded(true);
    }
  }, [projectId]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const runResolve = async (): Promise<void> => {
    setResolving(true);
    try {
      const res = await analysisApi.characterResolve(projectId);
      setItems(res.suggestions);
      setWarnings([]);
      if (res.generated === 0) {
        message.info('这轮对白里没有足够明确的称呼/自报证据，可继续用批量改名手动指定');
      } else {
        message.success(`找到 ${String(res.generated)} 条命名建议`);
      }
    } catch (error) {
      message.error(`扫描命名建议失败：${String(error)}`);
    } finally {
      setResolving(false);
    }
  };

  const handleAdopt = async (targets: CharacterSuggestion[]): Promise<void> => {
    if (targets.length === 0) return;
    const keys = targets.map((item) => item.speaker_key);
    setBusyKey(keys.length === 1 ? (keys[0] ?? '__all__') : '__all__');
    try {
      const res = await analysisApi.characterAdopt(projectId, { keys });
      setItems(res.pending);
      setWarnings(res.warnings);
      if (res.bible.rebuilt) {
        message.success(`已采纳 ${String(res.count)} 个名字，故事档案已更新`);
      } else {
        message.warning(`名字已保存，但故事档案未自动刷新：${res.bible.error ?? '可稍后手动重建'}`);
      }
      onApplied?.();
    } catch (error) {
      message.error(`采纳失败：${String(error)}`);
    } finally {
      setBusyKey(null);
    }
  };

  const handleDismiss = async (item: CharacterSuggestion): Promise<void> => {
    setBusyKey(item.speaker_key);
    try {
      const res = await analysisApi.characterDismiss(projectId, [item.speaker_key]);
      setItems(res.pending);
    } catch (error) {
      message.error(`忽略失败：${String(error)}`);
    } finally {
      setBusyKey(null);
    }
  };

  if (loaded && items.length === 0) {
    return (
      <div style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceSm }}>
        <Button size="small" type="link" loading={resolving} onClick={() => void runResolve()}>
          扫描全篇命名建议
        </Button>
        <span style={{ ...META, color: tokens.textTertiary }}>
          从各集对话称呼与自报里推断角色名，确认后才生效
        </span>
      </div>
    );
  }

  return (
    <SuggestionList
      items={items}
      busyKey={busyKey}
      resolving={resolving}
      warnings={warnings}
      onResolve={() => void runResolve()}
      onAdoptAll={() => void handleAdopt(items)}
      onAdopt={(item) => void handleAdopt([item])}
      onDismiss={(item) => void handleDismiss(item)}
    />
  );
}
