/** 发布前自查清单（报告项⑤）：动作清单 + 发布包一键复制；勾选态仅本次访问有效。 */
import { CopyOutlined } from '@ant-design/icons';
import { App as AntdApp, Button, Checkbox } from 'antd';
import { useState, type ReactElement } from 'react';
import { titlesApi } from '../../services/client';
import { PageSection } from '../../components/layout/PageKit';
import { tokens } from '../../styles/theme';
import { buildPublishCopy, CHECKLIST_ITEMS } from './publishCopy';

export function PublishChecklistSection({ planId }: { planId: string }): ReactElement {
  const { message } = AntdApp.useApp();
  const [checked, setChecked] = useState<boolean[]>(CHECKLIST_ITEMS.map(() => false));
  const [copying, setCopying] = useState(false);
  const copy = (): void => {
    if (planId === '') return;
    setCopying(true);
    void titlesApi
      .publishPack(planId)
      .then((pack) =>
        navigator.clipboard.writeText(buildPublishCopy(pack))
          .then(() => message.success('发布包与自查清单已复制'))
          .catch(() => message.error('复制到剪贴板失败')),
      )
      .catch((error: unknown) => message.error(
        error instanceof Error && error.message !== '' ? error.message : '发布包加载失败',
      ))
      .finally(() => { setCopying(false); });
  };
  return (
    <PageSection
      title="发布前自查"
      extra={
        <Button
          size="small"
          icon={<CopyOutlined />}
          loading={copying}
          disabled={planId === ''}
          onClick={copy}
        >
          一键复制发布包
        </Button>
      }
      dense
    >
      <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceXs }}>
        {CHECKLIST_ITEMS.map((item, index) => (
          <Checkbox
            key={item}
            checked={checked[index]}
            onChange={(event) => {
              setChecked(checked.map((value, i) => (i === index ? event.target.checked : value)));
            }}
          >
            <span style={{ fontSize: tokens.text.meta.size, lineHeight: tokens.text.meta.leading, color: tokens.textSecondary }}>
              {item}
            </span>
          </Checkbox>
        ))}
      </div>
      <div style={{ marginTop: tokens.spaceXs, fontSize: tokens.text.badge.size, lineHeight: tokens.text.badge.leading, color: tokens.textTertiary }}>
        勾选态仅本次访问有效；清单是动作提醒，不是授权存证
      </div>
    </PageSection>
  );
}
