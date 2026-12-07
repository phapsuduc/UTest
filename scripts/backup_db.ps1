<#
.SYNOPSIS
    Sao lưu cơ sở dữ liệu UTest sang backups\utest-<thời gian>.db
.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\scripts\backup_db.ps1
.NOTES
    Chạy được cả khi UTest đang hoạt động. File này phải lưu UTF-8 *có BOM*.
#>
param(
    # Mặc định: biến môi trường UTEST_DB, nếu không có thì backend\data\utest.db
    [string]$Database = '',
    # Mặc định: thư mục backups ở gốc dự án
    [string]$OutDir = ''
)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'lib.ps1')
$root = Split-Path -Parent $PSScriptRoot
$backend = Join-Path $root 'backend'

if (-not $Database) {
    $Database = if ($env:UTEST_DB) { $env:UTEST_DB } else { Join-Path $backend 'data\utest.db' }
}
# A relative UTEST_DB is relative to backend\, where the server runs.
if (-not [System.IO.Path]::IsPathRooted($Database)) { $Database = Join-Path $backend $Database }
if (-not $OutDir) { $OutDir = Join-Path $root 'backups' }
$OutDir = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($OutDir)

if (-not (Test-Path -LiteralPath $Database -PathType Leaf)) {
    Write-Host "Không thấy cơ sở dữ liệu: $Database" -ForegroundColor Red
    Write-Host 'File này được tạo khi UTest chạy lần đầu.'
    exit 1
}
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
$target = Join-Path $OutDir ('utest-{0}.db' -f (Get-Date -Format 'yyyyMMdd-HHmmss'))
if (Test-Path -LiteralPath $target) {
    $target = Join-Path $OutDir ('utest-{0}.db' -f (Get-Date -Format 'yyyyMMdd-HHmmss-fff'))
}

$venv = Get-Venv -BackendDir $backend
$python = if ($venv.Ok) { $venv.Info } else { Find-Python }
if ($python) {
    $interpreter = if ($venv.Ok) { $venv.Python } else { $python.Path }
    $r = Invoke-Tool -Path $interpreter -TimeoutSec 120 -Arguments @(
        '-X', 'utf8', (Join-Path $PSScriptRoot 'sqlite_backup.py'), $Database, $target)
    if ($r.ExitCode -ne 0) {
        Write-Host $r.Err -ForegroundColor Red
        exit 1
    }
    $detail = "đã kiểm tra, $($r.Out) contract"
} else {
    # A plain file copy can be torn while UTest writes, so no backup without Python.
    Write-Host 'Không tìm thấy Python để sao lưu an toàn. Chạy run.ps1 một lần để cài đặt.' -ForegroundColor Red
    exit 1
}

$size = [math]::Round((Get-Item -LiteralPath $target).Length / 1KB, 1)
Write-Host "Đã sao lưu ($detail, $size KB):" -ForegroundColor Green
Write-Host "  $target"
exit 0
