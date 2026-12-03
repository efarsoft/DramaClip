# DramaClip 一键开发环境（Windows PowerShell）
# 用法：powershell -ExecutionPolicy Bypass -File scripts/bootstrap.ps1
# 只负责“装好并体检”，不启动应用、不碰 data/。

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

Write-Host "[1/4] 前端依赖"
if (Test-Path "package-lock.json") { npm ci --no-audit --no-fund } else { npm install --no-audit --no-fund }

Write-Host "[2/4] Python 环境（service/.venv）"
if (Get-Command uv -ErrorAction SilentlyContinue) {
    Push-Location service
    uv sync --all-extras
    Pop-Location
} else {
    $py = Get-Command py -ErrorAction SilentlyContinue
    if ($py) { & py -3.12 -m venv service\.venv } else { & python -m venv service\.venv }
    & service\.venv\Scripts\python.exe -m pip install --upgrade pip
    Push-Location service
    & .\.venv\Scripts\python.exe -m pip install -e ".[dev]"
    Pop-Location
}

Write-Host "[3/4] 环境体检"
& service\.venv\Scripts\python.exe scripts\doctor.py
if ($LASTEXITCODE -ne 0) { throw "环境体检未通过：按上面 FAIL 项补齐后重跑" }

Write-Host "[4/4] 完成"
Write-Host "下一步：npm run dev"
