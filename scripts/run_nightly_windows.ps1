#!/usr/bin/env pwsh
# Windows nightly 真机回归入口（P5-3）。
#
# 不是普通单测：它复用 scripts/verify_modes.py 的九模式真媒体门禁，要求这台机器
# 已经有 data/data.db（真实分析结果）、模型/TTS 运行环境、已配置的 LLM，以及一份
# 真实短剧素材目录。缺任何一项都以退出码 2 结束——那是“环境未就绪”，不是产品失败；
# verify_modes.py 自身用 1 表示断言失败（产品/门禁问题）。
#
# 素材目录取 DRAMACLIP_NIGHTLY_MEDIA（仓库变量，由 nightly.yml 注入）或 -Media，
# 没有默认值：素材在哪是每台机器自己的事，写死一个路径换台机器就成假「环境未就绪」。
# 报告按时间戳落 nightly-reports/<yyyyMMdd-HHmmss>/，同目录写 nightly-status.json，
# 供 CI artifact 与本地排查都拿到同一份“退出码 + 产物位置”。
param(
  [string]$Media = $env:DRAMACLIP_NIGHTLY_MEDIA,
  [string]$OutRoot = "nightly-reports",
  # 首跑/换素材时用它跳过漂移对比：默认基线是另一部剧的量，直接比会一串假红。
  [switch]$NoBaseline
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

# 用法错误先于环境检查报出来：没给素材目录就去查数据库/ffmpeg，报的是别的缺口。
if ([string]::IsNullOrWhiteSpace($Media)) {
  Exit-Setup "未提供素材目录：设仓库变量 DRAMACLIP_NIGHTLY_MEDIA，或运行时传 -Media <目录>"
}

if (-not (Test-Path $python)) { Exit-Setup "缺少 service/.venv Python：$python" }
if (-not (Test-Path $verify)) { Exit-Setup "缺少 scripts/verify_modes.py" }
if (-not (Test-Path $dataDb)) { Exit-Setup "缺少 data/data.db（先在真机完成一次分析）" }
# 仅“数据库文件存在”不够：空库也会让 verify_modes 跑到编排阶段才失败，被误读成产品红灯。
# 这里先只读点一下项目/集数，0 数据直接归到“环境未就绪”。
$dbCounts = & $python -c "import sqlite3,sys; c=sqlite3.connect('file:'+sys.argv[1]+'?mode=ro', uri=True); print(c.execute('select count(*) from projects').fetchone()[0]); print(c.execute('select count(*) from episodes').fetchone()[0])" $dataDb 2>$null
if ($LASTEXITCODE -ne 0) { Exit-Setup "无法读取 data/data.db（先在真机完成一次分析）" }
$projectCount = [int]($dbCounts | Select-Object -First 1)
$episodeCount = [int]($dbCounts | Select-Object -Skip 1 -First 1)
if ($projectCount -lt 1 -or $episodeCount -lt 1) {
  Exit-Setup "data/data.db 没有可回归的真实项目（projects=$projectCount, episodes=$episodeCount）"
}
if (-not (Test-Path $ffmpeg)) { Exit-Setup "缺少 resources/ffmpeg/ffmpeg.exe" }
if (-not (Test-Path $Media)) { Exit-Setup "素材目录不存在：$Media（检查 DRAMACLIP_NIGHTLY_MEDIA / -Media）" }

New-Item -ItemType Directory -Force -Path $outDir | Out-Null
Write-Host "[nightly] 素材：$Media"
Write-Host "[nightly] 报告：$outDir"
Write-Host "[nightly] 九模式真媒体门禁开始（预计 15-25 分钟）"

$verifyArgs = @("--modes", "all", "--quality-gate", "--out", $outDir, "--media", $Media)
if ($NoBaseline) {
  Write-Host "[nightly] 跳过漂移对比（-NoBaseline：基线属于别的素材）"
  $verifyArgs += "--no-baseline"
}

& $python $verify @verifyArgs
$code = $LASTEXITCODE
$status = if ($code -eq 0) { "passed" } elseif ($code -eq 1) { "product-failed" } else { "environment" }
@{ status = $status; exit_code = $code; media = $Media; at = (Get-Date).ToString("o") } |
  ConvertTo-Json | Set-Content -Encoding utf8 (Join-Path $outDir "nightly-status.json")
Write-Host "[nightly] 结束：$status（exit=$code）"
exit $code
