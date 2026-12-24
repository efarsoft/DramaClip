/** 关于（独立页面；业主裁决 2026-09-15 替代规格 §4.8 的覆盖层方案）。
 *
 * 「检查更新」未实装——缺席而非假控件，实装后在此补。
 */
import { Button } from 'antd';
import { BookOutlined, DownloadOutlined } from '@ant-design/icons';
import { useEffect, useState, type CSSProperties, type ReactElement } from 'react';
import { useNavigate } from 'react-router-dom';
import { PageHeader, PageSection, PageShell } from '../../components/layout/PageKit';
import {
  appVersion,
  audiocppRuntimeApi,
  llamaRuntimeApi,
  systemApi,
  type RuntimeStatus,
} from '../../services/client';
import { errorText } from '../engines/errorText';
import { NETDISK_LINKS } from '../engines/netdiskLinks';
import { tokens, layout } from '../../styles/theme';
import { OPEN_SOURCE } from './openSource';
import logo from '../../assets/logo.png';
import wechatQrcode from '../../assets/images/wechat-qrcode.jpg';
import wechatGroup from '../../assets/images/wechat-group.jpg';

/** 授权与合规声明（素材授权责任归使用者；视频文件永不离开本机，云端推理按引擎选择明示）。
 *  AI 标注段（业主裁决 2026-10-15）：用户开关、默认关闭——平台标注要求因平台而异，
 *  是否标注由使用者按发布平台自行决定。 */
const MANUAL_URL = 'https://feishu.doubao.com/docx/N0ZGdWUrjoeJ9uxydZAcAw4Inzh';

const COMPLIANCE =
  '素材授权责任由使用者承担；本软件不代为取得或证明素材授权，亦不提供规避原创性检测的功能。原始视频文件与项目数据库默认留在本机，切分与渲染在本机完成；语音识别、配音、画面理解、文案与配乐可选用云端服务，引擎中心会标注服务商、计费、关闭方式与本地替代，启用时相应内容（文本 / 音频分片 / 画面帧 / 配乐风格描述）会发送至对应服务商。成片含 AI 合成语音与 AI 生成文案：是否在成片上标注「AI 生成」由使用者自行决定（「设置 → 出片 → AI 生成标注」，默认关闭）；发布到具体平台时，请按当地法规与平台规则自行标注 AI 生成内容。';

export function AboutPage(): ReactElement {
  return (
    <PageShell>
      <PageHeader
        title="帮助与关于"
        desc="反馈支持 · 项目信息 · 版本 · 许可与声明；数据目录、日志与成品目录已移至「设置 → 存储与目录」。"
        actions={
          <Button icon={<BookOutlined />} href={MANUAL_URL} target="_blank" rel="noreferrer">
            使用手册
          </Button>
        }
      />
      <ProjectBlock />
      <DownloadInstallCard />
      <div style={{ display: 'grid', gridTemplateColumns: 'minmax(0,1fr) minmax(0,1fr)', gap: tokens.space2xl, alignItems: 'start' }}>
        <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.space2xl, minWidth: 0, maxWidth: layout.readable.width }}>
          <DataEntryCard />
          <WechatBlock />
        </div>
        <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.space2xl, minWidth: 0 }}>
          <VersionBlock />
          <PageSection title="开源许可">
            <div style={{ ...COPY, marginBottom: tokens.spaceSm }}>
              本项目代码以 MIT License 开源；随包分发的第三方组件与运行时下载的模型权重依各自上游许可（模型许可登记见仓库 docs/model_licenses.md）。
            </div>
            <div style={COPY}>{OPEN_SOURCE.join(' · ')}</div>
          </PageSection>
          <PageSection title="授权与合规声明">
            <div style={COPY}>{COMPLIANCE}</div>
          </PageSection>
        </div>
      </div>
      <div
        style={{
          fontSize: tokens.text.meta.size,
          lineHeight: tokens.text.meta.leading,
          color: tokens.textTertiary,
          textAlign: 'center',
        }}
      >
        © 2026 DramaClip · 本地优先的短剧高光剪辑工具
      </div>
    </PageShell>
  );
}

/** 卡内说明文案：完整句子最低 body 14/22（§1.2 ①），行高随字阶成对走。 */
const COPY: CSSProperties = {
  fontSize: tokens.text.body.size,
  lineHeight: tokens.text.body.leading,
  color: tokens.textTertiary,
};

/** 品牌块：Logo + 名称 + 一句话定位。 */
function ProjectBlock(): ReactElement {
  return (
    <PageSection title="项目信息">
      <div style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceMd }}>
        <img
          src={logo}
          alt="DramaClip"
          style={{
            width: tokens.glyph.brandBox,
            height: tokens.glyph.brandBox,
            borderRadius: tokens.radiusControl,
            display: 'block',
          }}
        />
        <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceXs, minWidth: 0 }}>
          <span
            style={{
              fontSize: tokens.text.body.size,
              lineHeight: tokens.text.body.leading,
              fontWeight: tokens.text.body.weightLatin,
              color: tokens.textPrimary,
            }}
          >
            DramaClip
          </span>
          <span
            style={{
              fontSize: tokens.text.body.size,
              lineHeight: tokens.text.body.leading,
              color: tokens.textTertiary,
            }}
          >
            本地优先的短剧高光剪辑工具——视频处理、编剧与成片渲染在本机完成；语音识别、配音、画面理解可在本地引擎与云端服务间选择。
          </span>
        </div>
      </div>
    </PageSection>
  );
}

function targetVariant(state: RuntimeStatus): string {
  const recommended = state.recommended_variant ?? '';
  return recommended !== '' ? recommended : state.variant;
}

/** 下载与安装：固定网盘地址 + 按本机显卡推荐适配版本 + 运行时离线包导入指引。 */
function DownloadInstallCard(): ReactElement {
  const [adapt, setAdapt] = useState('');
  const [adaptReady, setAdaptReady] = useState(false);
  useEffect(() => {
    let stopped = false;
    void Promise.all([
      audiocppRuntimeApi
        .status()
        .then((state) => {
          const variant = targetVariant(state);
          return variant === '' ? '' : `语音 audio.cpp / ${variant}`;
        })
        .catch(() => ''),
      llamaRuntimeApi
        .status()
        .then((state) => {
          const variant = targetVariant(state);
          return variant === '' ? '' : `视觉 llama.cpp / ${variant}`;
        })
        .catch(() => ''),
    ]).then((parts) => {
      if (stopped) return;
      setAdapt(parts.filter((part) => part !== '').join('；'));
      setAdaptReady(true);
    });
    return () => {
      stopped = true;
    };
  }, []);
  return (
    <PageSection title="下载与安装">
      <div style={COPY}>
        客户端安装包与运行时离线包使用以下固定网盘地址，版本更新不换链接。
      </div>
      <div
        style={{
          display: 'flex',
          flexWrap: 'wrap',
          gap: tokens.spaceSm,
          marginTop: tokens.spaceMd,
        }}
      >
        {NETDISK_LINKS.map((item) => (
          <Button
            key={item.label}
            icon={<DownloadOutlined />}
            href={item.url}
            target="_blank"
            rel="noreferrer"
          >
            {item.code !== undefined ? `${item.label}（提取码 ${item.code}）` : item.label}
          </Button>
        ))}
      </div>
      <div style={{ ...COPY, marginTop: tokens.spaceMd }}>
        {!adaptReady
          ? '正在检测本机适配版本…'
          : adapt !== ''
            ? <>本机建议下载：<b>{adapt}</b></>
            : '暂未检测到本机适配版本，请以「引擎中心 → 运行环境」里标注的本机档位为准。'}
      </div>
      <ol
        style={{
          ...COPY,
          margin: `${tokens.spaceSm}px 0 0`,
          paddingLeft: tokens.spaceLg,
          display: 'flex',
          flexDirection: 'column',
          gap: tokens.spaceXs,
        }}
      >
        <li>从网盘进入最新客户端目录，下载安装包并完成安装。</li>
        <li>
          如需离线补齐运行时，按上方提示进入 <b>DramaClip-runtimes</b> 对应变体目录
          （如&nbsp;
          <span style={{ fontFamily: tokens.fontFamilyMono }}>audio.cpp/vulkan</span>
          &nbsp;、&nbsp;
          <span style={{ fontFamily: tokens.fontFamilyMono }}>llama.cpp/vulkan</span>
          ），下载该目录下全部归档与 manifest.json，无需下载整个包。NVIDIA 显卡按驱动版本选
          CUDA 档，AMD / Intel 或无独显选 Vulkan 或 CPU 档。
        </li>
        <li>
          打开「引擎中心 → 运行环境」，点击对应运行时的「从本地离线包导入」，选择该变体目录即可。
        </li>
      </ol>
    </PageSection>
  );
}

function VersionBlock(): ReactElement {
  const [app, setApp] = useState('');
  const [appProblem, setAppProblem] = useState('');
  const [service, setService] = useState('');
  const [serviceProblem, setServiceProblem] = useState('');
  const [tick, setTick] = useState(0);
  const retry = (): void => {
    setTick((prev) => prev + 1);
  };
  useEffect(() => {
    let stopped = false;
    void appVersion()
      .then((value) => {
        if (stopped) return;
        setApp(value);
        setAppProblem('');
      })
      .catch((error: unknown) => {
        if (!stopped) setAppProblem(errorText(error, '宿主未给出版本'));
      });
    void systemApi
      .ping()
      .then((ping) => {
        if (stopped) return;
        setService(ping.service_version);
        setServiceProblem('');
      })
      .catch((error: unknown) => {
        if (stopped) return;
        setService('');
        setServiceProblem(errorText(error, '服务端未给出原因'));
      });
    return () => {
      stopped = true;
    };
  }, [tick]);
  return (
    <PageSection title="版本">
      <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceXs }}>
        <VersionRow label="应用" value={app} problem={appProblem} onRetry={retry} />
        <VersionRow label="Python 服务" value={service} problem={serviceProblem} onRetry={retry} />
      </div>
    </PageSection>
  );
}

/** 版本行：元信息字阶，版本号本身走等宽（§1.3 数字必配 mono）。
 * 三态各归各记号：还在问＝`…`，问到了＝v 号，问不到＝`—` + 原话 + 重试（规格 H3 §3.3）。 */
function VersionRow({
  label,
  value,
  problem,
  onRetry,
}: {
  label: string;
  value: string;
  problem: string;
  onRetry: () => void;
}): ReactElement {
  const shown = value !== '' ? `v${value}` : problem === '' ? '…' : '—';
  return (
    <span
      style={{
        fontSize: tokens.text.meta.size,
        lineHeight: tokens.text.meta.leading,
        color: tokens.textSecondary,
        display: 'flex',
        alignItems: 'center',
        gap: tokens.spaceXs,
      }}
    >
      {`${label} `}
      <span style={{ fontFamily: tokens.fontFamilyMono }}>{shown}</span>
      {problem !== '' && (
        <>
          <span style={{ color: tokens.errorText }}>{`取不到：${problem}`}</span>
          <Button size="small" onClick={onRetry}>
            重试
          </Button>
        </>
      )}
    </span>
  );
}

/** 本地数据入口：路径/清理/迁移已收敛到设置页，这里只保留跳转，避免两处重复维护。 */
function DataEntryCard(): ReactElement {
  const navigate = useNavigate();
  return (
    <PageSection title="本地数据与目录">
      <div style={COPY}>
        成品、数据库、模型、日志与回收站目录，以及存储空间清理、成片导出位置与数据目录迁移，
        已统一收敛到「设置 → 存储与目录」。
      </div>
      <div style={{ marginTop: tokens.spaceMd }}>
        <Button type="primary" onClick={() => { void navigate('/settings'); }}>
          前往存储与目录
        </Button>
      </div>
    </PageSection>
  );
}

/** 联系与反馈卡：公众号（更新动态/技巧）与交流群（反馈/交流）两码并存。
 * 群码 7 天有效，随版本发布换码——换码只覆盖 assets/images/wechat-group.jpg。
 * 同一张群码一共三处：这里、README（docs/images/wechat-group.png）、
 * 飞书手册「六、反馈与建议」的图块。三处同源，用 tools/crop_wechat_group.py 出两份资产。 */
function WechatBlock(): ReactElement {
  const qrcodes: readonly { readonly src: string; readonly alt: string; readonly label: string }[] = [
    { src: wechatQrcode, alt: '微信公众号二维码', label: '公众号' },
    { src: wechatGroup, alt: '微信群二维码（DramaClip 短剧剪辑交流群）', label: '交流群' },
  ];
  return (
    <PageSection title="联系与反馈">
      <div style={{ display: 'flex', gap: tokens.spaceLg, alignItems: 'flex-start', flexWrap: 'wrap' }}>
        {qrcodes.map((item) => (
          <div
            key={item.label}
            style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceXs, alignItems: 'center', flexShrink: 0 }}
          >
            <img
              src={item.src}
              alt={item.alt}
              style={{ width: 112, height: 112, borderRadius: tokens.radiusControl }}
            />
            <span style={{ fontSize: tokens.text.badge.size, lineHeight: tokens.text.badge.leading, color: tokens.textSecondary }}>
              {item.label}
            </span>
          </div>
        ))}
        <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceXs, minWidth: 0, flex: 1 }}>
          <span style={{ fontSize: tokens.text.body.size, fontWeight: 600, color: tokens.textPrimary }}>
            关注公众号 · 加入交流群
          </span>
          <div style={COPY}>
            公众号：更新动态、使用技巧与短剧推广实操。交流群：问题反馈与使用交流——反馈时请带上
            版本号（上方「版本」区）与报错截图。群码 7 天有效，过期请到 GitHub Releases 最新版本页扫码。
          </div>
        </div>
      </div>
    </PageSection>
  );
}
