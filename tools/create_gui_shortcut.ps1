<#
.SYNOPSIS
    在当前用户桌面创建「AI 协作桥接器」快捷方式（幂等，可重复运行）。

.DESCRIPTION
    做四件事：
      1) 依次探测 py -3.12 / py -3 / python / python3，挑第一个「能 import tkinter」的解释器；
      2) 优先用同目录的 pythonw.exe 启动，避免弹出黑色控制台窗口；
      3) 把快捷方式指向 tools\bridge_gui.py（不写死任何项目目录，界面里自行选择仓库）；
      4) 已存在则原地更新，不会重复堆叠。

.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File tools\create_gui_shortcut.ps1
#>

[CmdletBinding()]
param(
    [string]$ShortcutName = 'AI 协作桥接器'
)

$ErrorActionPreference = 'Stop'

# ---- 控制台 UTF-8（避免中文乱码）
try { [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false) } catch { }
$env:PYTHONIOENCODING = 'utf-8'
$env:PYTHONUTF8 = '1'

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$guiPath = Join-Path $scriptDir 'bridge_gui.py'

if (-not (Test-Path -LiteralPath $guiPath)) {
    Write-Host "[x] 找不到 $guiPath" -ForegroundColor Red
    exit 1
}

function Get-ExePath {
    param([string]$Launcher, [string[]]$PrefixArgs)

    $tmp = [IO.Path]::GetTempFileName()
    try {
        $code = "import sys,pathlib;pathlib.Path(r'$tmp').write_text(sys.executable,encoding='utf-8')"
        $probe = $PrefixArgs + @('-c', $code)
        & $Launcher @probe 2>$null | Out-Null
        if ($LASTEXITCODE -ne 0) { return $null }
        $text = [IO.File]::ReadAllText($tmp, [Text.Encoding]::UTF8).Trim()
        if ([string]::IsNullOrWhiteSpace($text)) { return $null }
        return $text
    } catch {
        return $null
    } finally {
        Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue
    }
}

function Test-Tkinter {
    param([string]$Exe)
    try {
        & $Exe -c "import tkinter" 2>$null | Out-Null
        return ($LASTEXITCODE -eq 0)
    } catch {
        return $false
    }
}

# ---- 1) 挑选解释器
$candidates = @(
    @{ Cmd = 'py';     Args = @('-3.12') },
    @{ Cmd = 'py';     Args = @('-3') },
    @{ Cmd = 'python'; Args = @() },
    @{ Cmd = 'python3'; Args = @() }
)

$pythonExe = $null
$chosen = $null
foreach ($item in $candidates) {
    $cmd = Get-Command $item.Cmd -ErrorAction SilentlyContinue
    if (-not $cmd) { continue }
    $exe = Get-ExePath -Launcher $cmd.Source -PrefixArgs $item.Args
    if (-not $exe) { continue }
    if (-not (Test-Path -LiteralPath $exe)) { continue }
    if (-not (Test-Tkinter -Exe $exe)) {
        Write-Host "[-] 跳过 $exe（缺少 tkinter）" -ForegroundColor DarkGray
        continue
    }
    $pythonExe = $exe
    $chosen = "$($item.Cmd) $($item.Args -join ' ')".Trim()
    break
}

if (-not $pythonExe) {
    Write-Host "[x] 没有找到带 tkinter 的 Python（3.10+）。请先安装完整版 Python 再重试。" -ForegroundColor Red
    Write-Host "    提示：py -3.12 -c \"import tkinter\" 能通过即可。" -ForegroundColor DarkGray
    exit 1
}

Write-Host "[ok] 解释器：$pythonExe（$chosen）" -ForegroundColor Green

# ---- 2) 优先 pythonw.exe（无黑框）
$launchExe = $pythonExe
$dir = Split-Path -Parent $pythonExe
$candidateW = Join-Path $dir 'pythonw.exe'
if (Test-Path -LiteralPath $candidateW) {
    $launchExe = $candidateW
    Write-Host "[ok] 启动器：pythonw.exe（无控制台窗口）" -ForegroundColor Green
} else {
    Write-Host "[!] 未找到 pythonw.exe，改用 python.exe（会带一个控制台窗口）" -ForegroundColor Yellow
}

# ---- 3) 桌面路径
$desktop = [Environment]::GetFolderPath('Desktop')
if ([string]::IsNullOrWhiteSpace($desktop) -or -not (Test-Path -LiteralPath $desktop)) {
    Write-Host "[x] 无法定位当前用户桌面目录" -ForegroundColor Red
    exit 1
}
$lnkPath = Join-Path $desktop ($ShortcutName + '.lnk')
$existed = Test-Path -LiteralPath $lnkPath

# ---- 4) 创建/更新快捷方式
$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($lnkPath)
$shortcut.TargetPath = $launchExe
$shortcut.Arguments = '"' + $guiPath + '"'
$shortcut.WorkingDirectory = $scriptDir
$shortcut.IconLocation = $launchExe + ',0'
$shortcut.Description = 'AI 协作桥接器：决策打包 / 开工 / 落盘 / 提交 / 收工'
$shortcut.WindowStyle = 1
$shortcut.Save()

if ($existed) {
    Write-Host "[ok] 已更新快捷方式：$lnkPath" -ForegroundColor Green
} else {
    Write-Host "[ok] 已创建快捷方式：$lnkPath" -ForegroundColor Green
}

Write-Host ""
Write-Host "双击桌面「$ShortcutName」即可打开；首次启动会恢复上次项目，也可点「浏览…」切换。" -ForegroundColor Cyan
Write-Host "若想改回命令行：tb --help" -ForegroundColor DarkGray
exit 0
