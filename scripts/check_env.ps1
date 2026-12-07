<#
.SYNOPSIS
    Kiểm tra máy đã đủ để chạy UTest chưa: Python 3.12+, gcc, g++, thư viện Python.
.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\scripts\check_env.ps1
.NOTES
    Mã thoát: 0 = đủ, 1 = thiếu. File này phải lưu UTF-8 *có BOM*.
#>
param(
    # Bỏ qua kiểm tra thư viện Python (run.ps1 tự cài chúng).
    [switch]$SkipDeps,
    # Hai tham số dưới chỉ dùng khi cần kiểm tra thư mục khác.
    [string]$BackendDir = '',
    [string]$FallbackCompilerDir = 'C:\CTOOLS\mingw32\bin'
)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'lib.ps1')
if (-not $BackendDir) { $BackendDir = Join-Path (Split-Path -Parent $PSScriptRoot) 'backend' }

$problems = 0
function Write-Ok([string]$Text) { Write-Host '[ OK ]  ' -ForegroundColor Green -NoNewline; Write-Host $Text }
function Write-Note([string]$Text) { Write-Host "        $Text" -ForegroundColor DarkGray }
function Write-Warn([string]$Text) { Write-Host '[ CHÚ Ý ] ' -ForegroundColor Yellow -NoNewline; Write-Host $Text }
function Write-Missing([string]$Text, [string[]]$Fix) {
    $script:problems++
    Write-Host '[THIẾU] ' -ForegroundColor Red -NoNewline
    Write-Host $Text
    Write-Host '        Cách sửa:' -ForegroundColor Yellow
    foreach ($line in $Fix) { Write-Host "          $line" }
}

Write-Host ''
Write-Host '== Kiểm tra môi trường UTest ==' -ForegroundColor Cyan

# --------------------------------------------------------------------------- Python
$pythonFix = @(
    '1. Cài Python 3.12:   winget install -e --id Python.Python.3.12',
    '   (hoặc tải ở https://www.python.org/downloads/windows/ và tick "Add python.exe to PATH")',
    '2. Đóng cửa sổ này, mở lại rồi chạy lại.',
    'Nếu gõ "python" chỉ hiện "Python was not found": đó là lối tắt Microsoft Store, tắt ở',
    'Settings > Apps > Advanced app settings > App execution aliases (python.exe, python3.exe).'
)
$venv = Get-Venv -BackendDir $BackendDir
if ($venv.Ok) {
    Write-Ok "Python $($venv.Info.Version) ($($venv.Info.Bits)-bit), môi trường ảo: $($venv.Dir)"
} else {
    $python = Find-Python
    if ($python -and $python.Version -ge $script:MinPython) {
        Write-Ok "Python $($python.Version) ($($python.Bits)-bit): $($python.Path)"
        if ($venv.Exists) {
            Write-Note 'backend\.venv đang hỏng (thường do chép thư mục từ máy khác); run.ps1 sẽ tạo lại.'
        }
    } elseif ($python) {
        Write-Missing "Python quá cũ: $($python.Version) tại $($python.Path) (cần 3.12 trở lên)." $pythonFix
    } else {
        Write-Missing 'Không tìm thấy Python 3.12 trở lên.' $pythonFix
    }
}

# --------------------------------------------------------------------------- gcc / g++
$compilerFix = @(
    'Cài MinGW-w64 (gồm cả gcc và g++), chọn MỘT trong hai cách:',
    'Cách A - WinLibs:',
    '   winget install -e --id BrechtSanders.WinLibs.POSIX.UCRT',
    'Cách B - MSYS2 (https://www.msys2.org):',
    '   winget install -e --id MSYS2.MSYS2',
    '   Mở "MSYS2 UCRT64" từ menu Start, gõ: pacman -S --needed mingw-w64-ucrt-x86_64-gcc',
    '   Thêm vào PATH (chạy trong PowerShell):',
    '   [Environment]::SetEnvironmentVariable(''Path'', [Environment]::GetEnvironmentVariable(''Path'',''User'') + '';C:\msys64\ucrt64\bin'', ''User'')',
    'Sau đó đóng cửa sổ này, mở lại rồi chạy lại.'
)
$knownDirs = @('C:\msys64\ucrt64\bin', 'C:\msys64\mingw64\bin', 'C:\msys64\mingw32\bin',
    'C:\mingw64\bin', 'C:\mingw32\bin', 'C:\MinGW\bin', 'C:\TDM-GCC-64\bin')
$compilers = @{}
$installShown = $false
# gcc cannot create files below a folder whose name has non-ASCII characters (for example a
# Vietnamese Windows user name). UTest then builds elsewhere; this check does the same.
$tempDir = [System.IO.Path]::GetTempPath()
$buildRoot = Get-BuildRoot -BackendDir $BackendDir
$tempFixShown = $false
if ($buildRoot -ne $tempDir) {
    Write-Note "Thư mục tạm (TEMP) có ký tự ngoài ASCII; code C/C++ được build trong: $buildRoot"
}
foreach ($item in @(@{ Name = 'gcc'; Language = 'c'; Std = 'C11' }, @{ Name = 'g++'; Language = 'cpp'; Std = 'C++17' })) {
    $name = $item.Name
    $path = Find-Compiler -Name $name -FallbackDir $FallbackCompilerDir
    if (-not $path) {
        $fix = $compilerFix
        $present = $knownDirs | Where-Object { Test-Path -LiteralPath (Join-Path $_ "$name.exe") } | Select-Object -First 1
        if ($present) {
            $fix = @(
                "Đã có $name tại $present nhưng chưa nằm trong PATH. Chạy trong PowerShell:",
                "[Environment]::SetEnvironmentVariable('Path', [Environment]::GetEnvironmentVariable('Path','User') + ';$present', 'User')",
                'Sau đó đóng cửa sổ này, mở lại rồi chạy lại.')
        } elseif ($installShown) {
            $fix = @('Giống mục gcc ở trên: một lần cài MinGW-w64 có cả gcc và g++.')
        } else {
            $installShown = $true
        }
        Write-Missing "Không tìm thấy $name (cần để chạy code $(if ($name -eq 'gcc') { 'C' } else { 'C++' }))." $fix
        continue
    }
    $check = Test-Compiler -Path $path -Language $item.Language -WorkRoot $buildRoot
    if ($check.Ok) {
        $compilers[$name] = $check
        Write-Ok "$name $($check.Version) ($($check.Bits), $($check.Target)): $path - build thử $($item.Std) được"
    } else {
        $fix = $compilerFix
        if ($buildRoot -match '[^\x00-\x7F]') {
            $fix = @(
                "Nguyên nhân: đường dẫn thư mục tạm (TEMP) có ký tự tiếng Việt / ngoài ASCII:",
                "   $tempDir",
                'gcc không tạo được file ở đó; cài lại MinGW KHÔNG giúp. Dùng thư mục tạm không dấu,',
                'rồi kiểm tra và chạy UTest trong CÙNG cửa sổ PowerShell (đứng ở thư mục UTest):',
                '   New-Item -ItemType Directory -Force C:\utest_tmp',
                '   $env:TEMP = ''C:\utest_tmp''; $env:TMP = $env:TEMP',
                '   powershell -ExecutionPolicy Bypass -File .\run.ps1')
            if ($tempFixShown) { $fix = @('Giống mục gcc ở trên: thư mục tạm (TEMP) có ký tự ngoài ASCII.') }
            $tempFixShown = $true
        } elseif ($path -match '[^\x00-\x7F]') {
            $fix = @('Nguyên nhân có thể: đường dẫn cài trình biên dịch có ký tự tiếng Việt / ngoài ASCII.',
                'Chuyển MinGW-w64 sang thư mục không dấu (ví dụ C:\mingw64) và sửa PATH.')
        }
        Write-Missing "$name tại $path không dùng được." (@(($check.Error -split "`r?`n" | Select-Object -First 8)) + $fix)
    }
}
if ($compilers.Count -eq 2) {
    if ($compilers['gcc'].Target -ne $compilers['g++'].Target) {
        Write-Warn 'gcc và g++ thuộc hai bộ khác nhau; nên để cả hai cùng một thư mục bin.'
    }
    if ($compilers['g++'].Bits -eq '32-bit') {
        Write-Note 'Trình biên dịch 32-bit vẫn dùng được; chương trình test bị giới hạn khoảng 2 GB bộ nhớ.'
    }
}

# --------------------------------------------------------------------------- packages
if (-not $SkipDeps) {
    $requirements = Join-Path $BackendDir 'requirements.txt'
    $depsFix = @(
        'Chạy .\run.ps1 (hoặc bấm đúp start.bat): thư viện được cài tự động, cần có Internet.',
        'Hoặc cài tay, đứng ở thư mục gốc của UTest:',
        '   python -m venv backend\.venv        (chỉ khi chưa có backend\.venv)',
        '   backend\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt')
    if (-not $venv.Ok) {
        Write-Missing 'Chưa có môi trường ảo backend\.venv dùng được nên chưa có thư viện Python.' $depsFix
    } else {
        $missing = @(Get-MissingPackages -VenvPython $venv.Python -Requirements $requirements)
        if ($missing.Count) {
            Write-Missing "Thiếu thư viện Python: $($missing -join '; ')" $depsFix
        } else {
            Write-Ok 'Thư viện Python (backend\requirements.txt): đủ'
        }
    }
}

Write-Host ''
if ($problems) {
    Write-Host "Kết quả: còn thiếu $problems mục. Sửa theo hướng dẫn ở trên." -ForegroundColor Red
    exit 1
}
Write-Host 'Kết quả: đủ điều kiện chạy UTest.' -ForegroundColor Green
exit 0
