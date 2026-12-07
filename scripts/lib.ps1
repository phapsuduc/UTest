# Shared helpers for run.ps1, check_env.ps1 and backup_db.ps1 (dot-source this file).
# Compatible with Windows PowerShell 5.1. Keep this file saved as UTF-8 *with BOM*.

$script:MinPython = [version]'3.12'

# Run a program, capture its output, never throw. ExitCode -1 = could not start or timed out.
function Invoke-Tool {
    param(
        [Parameter(Mandatory = $true)][string]$Path,
        [string[]]$Arguments = @(),
        [int]$TimeoutSec = 30,
        [hashtable]$Environment = @{}
    )
    # Windows command-line quoting: double the backslashes before a quote and at the end.
    $quoted = foreach ($a in $Arguments) {
        if ($a -ne '' -and $a -notmatch '[\s"]') { $a }
        else { '"' + (($a -replace '(\\*)"', '$1$1\"') -replace '(\\+)$', '$1$1') + '"' }
    }
    $info = New-Object System.Diagnostics.ProcessStartInfo
    $info.FileName = $Path
    $info.Arguments = $quoted -join ' '
    $info.UseShellExecute = $false
    $info.CreateNoWindow = $true
    $info.RedirectStandardOutput = $true
    $info.RedirectStandardError = $true
    $info.StandardOutputEncoding = [System.Text.Encoding]::UTF8
    $info.StandardErrorEncoding = [System.Text.Encoding]::UTF8
    foreach ($key in $Environment.Keys) { $info.EnvironmentVariables[$key] = [string]$Environment[$key] }
    try {
        $process = [System.Diagnostics.Process]::Start($info)
    } catch {
        return [pscustomobject]@{ ExitCode = -1; Out = ''; Err = $_.Exception.Message }
    }
    $out = $process.StandardOutput.ReadToEndAsync()
    $err = $process.StandardError.ReadToEndAsync()
    if (-not $process.WaitForExit($TimeoutSec * 1000)) {
        try { $process.Kill() } catch { }
        return [pscustomobject]@{ ExitCode = -1; Out = ''; Err = "Quá thời gian $TimeoutSec giây." }
    }
    return [pscustomobject]@{ ExitCode = $process.ExitCode; Out = $out.Result.Trim(); Err = $err.Result.Trim() }
}

# Ask an interpreter who it is. $null when it is not a working Python (for example the
# Microsoft Store shortcut "python.exe", which only prints "Python was not found").
function Get-PythonInfo {
    param([string]$Path, [string[]]$PrefixArgs = @())
    $code = "import sys,struct,venv,ensurepip;print('%d.%d.%d'%sys.version_info[:3]);print(struct.calcsize('P')*8);print(sys.executable)"
    $r = Invoke-Tool -Path $Path -Arguments ($PrefixArgs + @('-c', $code)) -Environment @{ PYTHONIOENCODING = 'utf-8' }
    if ($r.ExitCode -ne 0) { return $null }
    $lines = @($r.Out -split "`r?`n")
    if ($lines.Count -lt 3 -or $lines[0] -notmatch '^\d+\.\d+\.\d+$') { return $null }
    return [pscustomobject]@{ Version = [version]$lines[0]; Bits = $lines[1]; Path = $lines[2] }
}

# Best installed Python: the first one that is new enough, else the newest old one, else $null.
function Find-Python {
    $candidates = @()
    $launcher = Get-Command 'py.exe' -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($launcher) { $candidates += , @($launcher.Source, '-3') }
    foreach ($name in 'python.exe', 'python3.exe') {
        foreach ($cmd in @(Get-Command $name -CommandType Application -All -ErrorAction SilentlyContinue)) {
            $candidates += , @($cmd.Source)
        }
    }
    $roots = @()
    if ($env:LOCALAPPDATA) { $roots += Join-Path $env:LOCALAPPDATA 'Programs\Python' }
    if ($env:ProgramFiles) { $roots += $env:ProgramFiles }
    foreach ($root in $roots) {
        Get-ChildItem -Path $root -Directory -Filter 'Python3*' -ErrorAction SilentlyContinue |
            Sort-Object { [int]($_.Name -replace '\D', '') } -Descending |
            ForEach-Object {
                $exe = Join-Path $_.FullName 'python.exe'
                if (Test-Path -LiteralPath $exe) { $candidates += , @($exe) }
            }
    }

    $old = $null
    foreach ($c in $candidates) {
        $prefix = @($c | Select-Object -Skip 1)
        $info = Get-PythonInfo -Path $c[0] -PrefixArgs $prefix
        if (-not $info) { continue }
        if ($info.Version -ge $script:MinPython) { return $info }
        if (-not $old -or $info.Version -gt $old.Version) { $old = $info }
    }
    return $old
}

# State of backend\.venv: Exists = folder is there, Info = $null when it does not work.
function Get-Venv {
    param([string]$BackendDir)
    $dir = Join-Path $BackendDir '.venv'
    $python = Join-Path $dir 'Scripts\python.exe'
    $info = $null
    if (Test-Path -LiteralPath $python) { $info = Get-PythonInfo -Path $python }
    return [pscustomobject]@{
        Dir    = $dir
        Python = $python
        Exists = (Test-Path -LiteralPath $dir)
        Info   = $info
        Ok     = [bool]($info -and $info.Version -ge $script:MinPython)
    }
}

# Missing or outdated packages, one line each. Empty = everything in requirements.txt is there.
function Get-MissingPackages {
    param([string]$VenvPython, [string]$Requirements)
    $script = Join-Path $PSScriptRoot 'check_deps.py'
    $r = Invoke-Tool -Path $VenvPython -Arguments @('-X', 'utf8', $script, $Requirements) -TimeoutSec 60
    if ($r.ExitCode -eq 0) { return @() }
    if ($r.ExitCode -eq 1 -and $r.Out) { return @($r.Out -split "`r?`n") }
    return @("không kiểm tra được: $($r.Err)")
}

# Same search order as backend\runner\cpp_runner.py: PATH first, then the fallback folder.
function Find-Compiler {
    param([string]$Name, [string]$FallbackDir)
    $cmd = Get-Command "$Name.exe" -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($cmd) { return $cmd.Source }
    if ($FallbackDir) {
        $exe = Join-Path $FallbackDir "$Name.exe"
        if (Test-Path -LiteralPath $exe) { return $exe }
    }
    return $null
}

# Folder in which C / C++ code is built. Same order as _make_workdir in cpp_runner.py: gcc cannot
# create files below a non-ASCII path (Vietnamese Windows user name), so another folder is used.
function Get-BuildRoot {
    param([string]$BackendDir)
    $temp = [System.IO.Path]::GetTempPath()
    if ($temp -notmatch '[^\x00-\x7F]') { return $temp }
    $candidates = @(Join-Path $BackendDir 'data\tmp')
    if ($env:ProgramData) { $candidates += Join-Path $env:ProgramData 'utest-tmp' }
    $candidates += "$($env:SystemDrive)\utest-tmp"
    foreach ($dir in $candidates) {
        if ($dir -match '[^\x00-\x7F]') { continue }
        try {
            New-Item -ItemType Directory -Force -Path $dir -ErrorAction Stop | Out-Null
            return $dir
        } catch { }
    }
    return $temp
}

# Version, bitness, and a real build + run with the flags UTest uses.
function Test-Compiler {
    param([string]$Path, [ValidateSet('c', 'cpp')][string]$Language, [string]$WorkRoot = '')
    $result = [pscustomobject]@{ Path = $Path; Version = '?'; Target = '?'; Bits = '?'; Ok = $false; Error = '' }
    if (-not $WorkRoot) { $WorkRoot = [System.IO.Path]::GetTempPath() }
    $work = Join-Path $WorkRoot ('utest_check_' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $work | Out-Null
    try {
        $env_ = @{
            PATH   = (Split-Path -Parent $Path) + ';' + $env:PATH
            LC_ALL = 'C'; LANG = 'C'; TMP = $work; TEMP = $work; TMPDIR = $work
        }
        $v = Invoke-Tool -Path $Path -Arguments @('-dumpfullversion', '-dumpversion') -Environment $env_
        if ($v.ExitCode -ne 0) { $result.Error = "$($v.Err)"; return $result }
        $result.Version = @($v.Out -split "`r?`n")[0]
        $m = Invoke-Tool -Path $Path -Arguments @('-dumpmachine') -Environment $env_
        $result.Target = $m.Out
        $result.Bits = if ($m.Out -match '^(x86_64|amd64|aarch64|arm64)') { '64-bit' }
                       elseif ($m.Out -match '^(i\d86|mingw32|arm)') { '32-bit' } else { '?' }

        if ($Language -eq 'c') {
            $source = Join-Path $work 'probe.c'
            $text = "#include <stdio.h>`n#include <stdbool.h>`nint main(void) { bool ok = true; if (ok) puts(`"utest-ok`"); return 0; }`n"
            $std = '-std=c11'
        } else {
            $source = Join-Path $work 'probe.cpp'
            $text = "#include <iostream>`n#include <string>`n#include <vector>`nint main() { std::vector<std::string> v{`"utest-ok`"}; for (const auto& s : v) std::cout << s; return 0; }`n"
            $std = '-std=c++17'
        }
        [System.IO.File]::WriteAllText($source, $text)
        $exe = Join-Path $work 'probe.exe'
        $build = Invoke-Tool -Path $Path -TimeoutSec 90 -Environment $env_ -Arguments @(
            $std, '-O1', '-msse2', '-mfpmath=sse', '-static', $source, '-o', $exe, '-lm')
        if ($build.ExitCode -ne 0) { $result.Error = "Build thử thất bại: $($build.Err)"; return $result }
        $run = Invoke-Tool -Path $exe -Environment $env_
        if ($run.ExitCode -ne 0 -or $run.Out -ne 'utest-ok') {
            $result.Error = "Build được nhưng không chạy được file .exe (có thể bị phần mềm diệt virus chặn). $($run.Err)"
            return $result
        }
        $result.Ok = $true
        return $result
    } finally {
        Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue
    }
}

# IPv4 addresses other PCs can use; adapters with a default gateway (real LAN / Wi-Fi) first.
function Get-LanAddress {
    $found = foreach ($nic in [System.Net.NetworkInformation.NetworkInterface]::GetAllNetworkInterfaces()) {
        if ($nic.OperationalStatus -ne 'Up' -or $nic.NetworkInterfaceType -eq 'Loopback') { continue }
        $props = $nic.GetIPProperties()
        $hasGateway = [bool](@($props.GatewayAddresses | Where-Object {
            $_.Address.AddressFamily -eq 'InterNetwork' -and $_.Address.ToString() -ne '0.0.0.0' }).Count)
        foreach ($unicast in $props.UnicastAddresses) {
            if ($unicast.Address.AddressFamily -ne 'InterNetwork') { continue }
            $ip = $unicast.Address.ToString()
            if ($ip -like '127.*' -or $ip -like '169.254.*') { continue }
            [pscustomobject]@{
                Address    = $ip
                Adapter    = $nic.Name
                HasGateway = $hasGateway
                Private    = ($ip -match '^(10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.)')
            }
        }
    }
    return @($found | Sort-Object @{ Expression = 'HasGateway'; Descending = $true },
                                  @{ Expression = 'Private'; Descending = $true }, Adapter)
}
