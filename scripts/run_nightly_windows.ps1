#!/usr/bin/env pwsh
# Windows nightly 真机回归入口（P5-3）。
#
# 不是普通单测：它复用 scripts/verify_modes.py 的九模式真媒体门禁，要求这台机器
# 已经有 data/data.db（真实分析结果）、模型/TTS 运行环境、已配置的 LLM，以及一份
# 真实短剧素材目录。缺任何一项都以退出码 2 结束——那是“环境未就绪”，不是产品失败；
# verify_modes.py 自身用 1 表示断言失败（产品/门禁问题）。
#
# 素材目录取 DRAMACLIP_NIGHTLY_MEDIA，未设置时沿用门禁默认路径。
# 报告按时间戳落 nightly-reports/<yyyyMMdd-HHmmss>/，同目录写 nightly-status.json，
# 供 CI artifact 与本地排查都拿到同一份“退出码 + 产物位置”。
param(
  [string]$Media = $env:DRAMACLIP_NIGHTLY_MEDIA,
  [string]$OutRoot = "nightly-reports"
)

$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo

$python = Join-Path $repo "service/.venv/Scripts/python.exe"
$verify = Join-Path $repo "scripts/verify_modes.py"
$dataDb = Join-Path $repo "data/data.db"
$ffmpeg = Join-Path $repo "resources/ffmpeg/ffmpeg.exe"
$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$outDir = Join-Path $repo (Join-Path $OutRoot $stamp)

function Exit-Setup([string]$reason) {
  New-Item -ItemType Directory -Force -Path $outDir | Out-Null
  @{ status = "environment"; exit_code = 2; reason = $reason; at = (Get-Date).ToString("o") } |
    ConvertTo-Json | Set-Content -Encoding utf8 (Join-Path $outDir "nightly-status.json")
  Write-Host "[nightly] 环境未就绪：$reason" -ForegroundColor Yellow
  exit 2
}

if (-not (Test-Path $python)) { Exit-Setup "缺少 service/.venv Python：$python" }
if (-not (Test-Path $verify)) { Exit-Setup "缺少 scripts/verify_modes.py" }
if (-not (Test-Path $dataDb)) { Exit-Setup "缺少 data/data.db（先在真机完成一次分析）" }
if (-not (Test-Path $ffmpeg)) { Exit-Setup "缺少 resources/ffmpeg/ffmpeg.exe" }
if ([string]::IsNullOrWhiteSpace($Media)) {
  $Media = "D:\BaiduNetdiskDownload\小小球神不好惹"
}
if (-not (Test-Path $Media)) { Exit-Setup "素材目录不存在：$Media（设 DRAMACLIP_NIGHTLY_MEDIA）" }

New-Item -ItemType Directory -Force -Path $outDir | Out-Null
Write-Host "[nightly] 素材：$Media"
Write-Host "[nightly] 报告：$outDir"
Write-Host "[nightly] 九模式真媒体门禁开始（预计 15-25 分钟）"

& $python $verify --modes all --quality-gate --out $outDir
$code = $LASTEXITCODE
$status = if ($code -eq 0) { "passed" } elseif ($code -eq 1) { "product-failed" } else { "environment" }
@{ status = $status; exit_code = $code; media = $Media; at = (Get-Date).ToString("o") } |
  ConvertTo-Json | Set-Content -Encoding utf8 (Join-Path $outDir "nightly-status.json")
Write-Host "[nightly] 结束：$status（exit=$code）"
exit $code
