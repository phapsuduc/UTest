<#
.SYNOPSIS
    Chạy UTest.
.EXAMPLE
    .\run.ps1                    # cổng 8000, máy khác trong LAN truy cập được
.EXAMPLE
    .\run.ps1 -LocalOnly         # chỉ máy này truy cập được (127.0.0.1)
.EXAMPLE
    .\run.ps1 -LanOnly           # chỉ nghe trên địa chỉ IP LAN của máy (không nghe VPN, card khác)
.EXAMPLE
    .\run.ps1 -Port 8010         # đổi cổng
.EXAMPLE
    .\run.ps1 -LocalOnly -BehindProxy                    # sau reverse proxy chạy trên máy này
.EXAMPLE
    .\run.ps1 -BehindProxy -ProxyIp 192.168.1.5          # sau reverse proxy ở máy 192.168.1.5
.NOTES
    Mặc định UTest KHÔNG tin header X-Forwarded-For / X-Forwarded-Proto: code chạy trên máy này
    giả được chúng để né giới hạn đăng nhập sai. Chỉ dùng -BehindProxy khi thật sự có reverse proxy.
    -Reload: tự nạp lại khi sửa code (cho người phát triển UTest).
    -OpenBrowser: mở trình duyệt khi máy chủ sẵn sàng (start.bat dùng). -NoBrowser: không mở.
    File này phải lưu UTF-8 *có BOM*.
#>
param(
    [ValidateRange(1, 65535)][int]$Port = 8000,
    [switch]$LocalOnly,
    [switch]$LanOnly,
    [switch]$Reload,
    [switch]$OpenBrowser,
    [switch]$NoBrowser,
    [switch]$BehindProxy,
    # Địa chỉ IP (hoặc dải a.b.c.d/n) của reverse proxy, nhiều giá trị cách nhau dấu phẩy.
    [string]$ProxyIp = ''
)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'scripts\lib.ps1')
$backend = Join-Path $PSScriptRoot 'backend'
$requirements = Join-Path $backend 'requirements.txt'
$openPage = $OpenBrowser -and -not $NoBrowser

function Stop-WithMessage([string[]]$Lines) {
    Write-Host ''
    foreach ($line in $Lines) { Write-Host $line -ForegroundColor Red }
    exit 1
}

# Run a program in this console and return its exit code. Programs such as pip write notes to
# stderr, which must not be treated as a PowerShell error.
function Invoke-InConsole([string]$Program, [string[]]$Arguments) {
    $ErrorActionPreference = 'Continue'
    & $Program @Arguments | Out-Host
    return $LASTEXITCODE
}

if ($LocalOnly -and $LanOnly) { Stop-WithMessage 'Chỉ chọn một trong hai: -LocalOnly hoặc -LanOnly.' }
if ($ProxyIp -and -not $BehindProxy) { Stop-WithMessage '-ProxyIp chỉ dùng cùng -BehindProxy.' }
$proxyAddresses = @()
if ($BehindProxy) {
    $proxyAddresses = @($(if ($ProxyIp) { $ProxyIp } else { '127.0.0.1' }) -split '[,;\s]+' | Where-Object { $_ })
    foreach ($entry in $proxyAddresses) {
        # One address or a network. "*" and /0 would trust every client, so they are refused.
        $parts = $entry -split '/'
        $address = $null
        $valid = $parts.Count -le 2 -and $parts[0] -match '^(\d{1,3}(\.\d{1,3}){3}|[0-9A-Fa-f.]*:[0-9A-Fa-f:.]*)$' -and
            [System.Net.IPAddress]::TryParse($parts[0], [ref]$address)
        if ($valid -and $parts.Count -eq 2) {
            # Strict like Python ip_network: host bits must be zero (uvicorn ignores the entry
            # otherwise), and the network may not be so wide that it trusts a large part of the Internet.
            $v4 = $address.AddressFamily -eq 'InterNetwork'
            $maximum = if ($v4) { 32 } else { 128 }
            $minimum = if ($v4) { 8 } else { 16 }
            $valid = $parts[1] -match '^\d{1,3}$' -and [int]$parts[1] -ge $minimum -and [int]$parts[1] -le $maximum
            if ($valid) {
                $bytes = $address.GetAddressBytes()
                for ($bit = [int]$parts[1]; $bit -lt $maximum; $bit++) {
                    if ($bytes[[math]::Floor($bit / 8)] -band (128 -shr ($bit % 8))) { $valid = $false; break }
                }
            }
        }
        if (-not $valid) {
            Stop-WithMessage "-ProxyIp không hợp lệ: '$entry'. Ghi địa chỉ IP của proxy, ví dụ 127.0.0.1 hoặc 192.168.1.5; dải a.b.c.d/n phải có phần máy bằng 0 (ví dụ 192.168.1.0/24) và n >= 8 (IPv4) hoặc >= 16 (IPv6)."
        }
    }
}

# 1. Python and compilers
& (Join-Path $PSScriptRoot 'scripts\check_env.ps1') -SkipDeps
if ($LASTEXITCODE -ne 0) {
    Stop-WithMessage 'UTest chưa khởi động vì môi trường còn thiếu (xem các dòng [THIẾU] ở trên).'
}

# 2. Address and port
$lan = @(Get-LanAddress)
if ($LocalOnly) {
    $bind = '127.0.0.1'
    $localUrl = "http://localhost:$Port"
} elseif ($LanOnly) {
    $primary = $lan | Where-Object { $_.Private } | Select-Object -First 1
    if (-not $primary) {
        Stop-WithMessage '-LanOnly: không thấy địa chỉ mạng LAN nào (10.x, 172.16-31.x, 192.168.x). Kiểm tra mạng, hoặc dùng -LocalOnly.'
    }
    $bind = $primary.Address
    $localUrl = "http://$($bind):$Port"
} else {
    $bind = '0.0.0.0'
    $localUrl = "http://localhost:$Port"
}

$listeners = [System.Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners()
if (@($listeners | Where-Object { $_.Port -eq $Port }).Count) {
    # Windows would let a second server start next to a 127.0.0.1 one, so check up front.
    $running = $null
    foreach ($candidate in @("http://127.0.0.1:$Port") + @($lan | ForEach-Object { "http://$($_.Address):$Port" })) {
        try {
            $spec = Invoke-RestMethod -Uri "$candidate/openapi.json" -TimeoutSec 3
            if ($spec.info.title -eq 'UTest API') { $running = $candidate; break }
        } catch { }
    }
    if ($running -eq "http://127.0.0.1:$Port") { $running = "http://localhost:$Port" }
    if ($running) {
        if ($openPage) { Start-Process $running }
        Stop-WithMessage @(
            "UTest đang chạy sẵn trên cổng $Port : $running",
            'Dùng luôn địa chỉ đó. Muốn khởi động lại (ví dụ đổi cách truy cập) thì đóng cửa sổ UTest cũ trước.')
    }
    Stop-WithMessage @(
        "Cổng $Port đang được chương trình khác dùng.",
        "Chạy với cổng khác, ví dụ:  .\run.ps1 -Port 8010     (hoặc: start.bat -Port 8010)")
}

# 3. Virtual environment and packages
$venv = Get-Venv -BackendDir $backend
if (-not $venv.Ok) {
    $python = Find-Python
    $venvArgs = @('-m', 'venv')
    if ($venv.Exists) {
        Write-Host 'backend\.venv đang hỏng, tạo lại...' -ForegroundColor Yellow
        $venvArgs += '--clear'
    } else {
        Write-Host 'Lần chạy đầu: tạo môi trường ảo backend\.venv ...' -ForegroundColor Cyan
    }
    if ((Invoke-InConsole $python.Path ($venvArgs + $venv.Dir)) -ne 0) {
        Stop-WithMessage @('Không tạo được backend\.venv.',
            'Đóng mọi cửa sổ UTest khác, xóa thư mục backend\.venv rồi chạy lại.')
    }
}
if (@(Get-MissingPackages -VenvPython $venv.Python -Requirements $requirements).Count) {
    Write-Host 'Cài thư viện Python (cần Internet, có thể mất vài phút)...' -ForegroundColor Cyan
    $code = Invoke-InConsole $venv.Python @('-m', 'pip', 'install', '--disable-pip-version-check', '-r', $requirements)
    $missing = @(Get-MissingPackages -VenvPython $venv.Python -Requirements $requirements)
    if ($code -ne 0 -or $missing.Count) {
        Stop-WithMessage (@('Cài thư viện Python thất bại.') + $missing + @(
            'Kiểm tra kết nối Internet. Nếu công ty dùng proxy, đặt biến HTTPS_PROXY rồi chạy lại, ví dụ:',
            '  $env:HTTPS_PROXY = "http://proxy:8080"'))
    }
}

# 4. First administrator. The command asks questions only when no account exists yet.
Write-Host ''
if ([Console]::IsInputRedirected) {
    Write-Host 'Không có bàn phím (chạy tự động): bỏ qua bước tạo tài khoản quản trị. Nếu chưa có tài khoản,' -ForegroundColor Yellow
    Write-Host '  chạy trong thư mục backend:  .venv\Scripts\python.exe -m app.admin_cli ensure-admin' -ForegroundColor Yellow
} else {
    Push-Location -LiteralPath $backend
    try {
        # Called directly (no pipe): the prompts and the hidden password need the real console.
        $ErrorActionPreference = 'Continue'
        & $venv.Python -m app.admin_cli ensure-admin
        $adminCode = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = 'Stop'
        Pop-Location
    }
    if ($adminCode -ne 0) {
        Write-Host 'CHƯA có tài khoản quản trị: không ai đăng nhập được cho tới khi tạo. Chạy lại UTest,' -ForegroundColor Yellow
        Write-Host '  hoặc trong thư mục backend:  .venv\Scripts\python.exe -m app.admin_cli ensure-admin' -ForegroundColor Yellow
    }
}

# 5. Start
Write-Host ''
Write-Host '== UTest ==' -ForegroundColor Cyan
Write-Host "  Mở trên máy này:   $localUrl"
if ($LocalOnly) {
    Write-Host '  Chỉ máy này truy cập được (-LocalOnly).'
} elseif ($LanOnly) {
    Write-Host "  Máy khác cùng LAN: $localUrl"
} elseif ($lan.Count) {
    foreach ($a in $lan) { Write-Host "  Máy khác cùng LAN: http://$($a.Address):$Port   ($($a.Adapter))" }
    Write-Host "  Hoặc theo tên máy: http://$($env:COMPUTERNAME):$Port"
} else {
    Write-Host '  Chưa thấy mạng LAN nào: hiện chỉ dùng được trên máy này.'
}
if (-not $LocalOnly) {
    Write-Host '  CẢNH BÁO: code do tài khoản vai Dev nộp lên CHẠY TRÊN MÁY NÀY, và mật khẩu đi qua' -ForegroundColor Yellow
    Write-Host '  HTTP không mã hóa. Đăng nhập không thay cho sandbox. Chỉ cấp vai Dev cho người tin cậy,' -ForegroundColor Yellow
    Write-Host '  chỉ dùng trong mạng tin cậy (docs\DEPLOY_LAN.md).' -ForegroundColor Yellow
}
if ($BehindProxy) {
    Write-Host "  Sau reverse proxy: tin X-Forwarded-For / X-Forwarded-Proto từ $($proxyAddresses -join ', ')." -ForegroundColor Yellow
    if (@($proxyAddresses | Where-Object { $_ -match '^(127\.|::1)' }).Count) {
        Write-Host '  Proxy ở cùng máy: code được nộp cũng giả được header này để né giới hạn đăng nhập sai.' -ForegroundColor Yellow
    }
}
Write-Host '  Dừng UTest: bấm Ctrl+C hoặc đóng cửa sổ này.'
Write-Host ''

if ($openPage) {
    # Waits in the background until the server answers, then opens the default browser.
    # Probe an IP address: on Windows "localhost" tries ::1 first and takes over 2 s to give up.
    $probeUrl = if ($LanOnly) { $localUrl } else { "http://127.0.0.1:$Port" }
    $null = Start-Job -ArgumentList $probeUrl, $localUrl -ScriptBlock {
        param($ProbeUrl, $PageUrl)
        foreach ($attempt in 1..120) {
            Start-Sleep -Milliseconds 500
            try {
                $null = Invoke-RestMethod -Uri "$ProbeUrl/openapi.json" -TimeoutSec 2
                Start-Process $PageUrl
                break
            } catch { }
        }
    }
}

$serverArgs = @('-m', 'uvicorn', 'app.main:app', '--host', $bind, '--port', "$Port")
# Uvicorn trusts X-Forwarded-For from 127.0.0.1 unless told otherwise; without a real proxy any
# local program (including uploaded code) could use it to dodge the failed-login limit.
if ($BehindProxy) { $serverArgs += @('--proxy-headers', '--forwarded-allow-ips', ($proxyAddresses -join ',')) }
else { $serverArgs += '--no-proxy-headers' }
if ($Reload) { $serverArgs += '--reload' }
Push-Location -LiteralPath $backend
try {
    # Called directly (no pipe), so the server log appears in the window as it is written.
    $ErrorActionPreference = 'Continue'
    & $venv.Python @serverArgs
    $exitCode = $LASTEXITCODE
} finally {
    Pop-Location
}
exit $exitCode
