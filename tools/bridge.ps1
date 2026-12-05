<#
.SYNOPSIS
    tools/web_bridge.py 的薄封装：统一 UTF-8、自动挑 Python、参数原样透传。

.DESCRIPTION
    只做四件事，不掺业务逻辑：
      1) 把控制台输入/输出切成 UTF-8，避免 PowerShell 中文乱码；
      2) 按 TERAILS_BRIDGE_PYTHON → python → py -3.12 → py -3 的顺序挑一个
         Python 3.10+ 解释器；
      3) 把参数原样交给 web_bridge.py（不做任何解析或拼接，杜绝命令注入）；
      4) 无参数时默认执行 pack，并在双击场景下停留等回车，方便看结果。

    -InstallAlias 会把全局快捷命令 tb 幂等写入 PowerShell 的 $PROFILE，
    之后在任意目录都能直接敲 tb start A-05 / tb apply A-05 / tb finish A-05 ...

.EXAMPLES
    # 0) 首次：安装全局命令 tb（之后任意目录可用）
    tools\bridge.ps1 -InstallAlias
    . $PROFILE

    # 1) 开工一条龙：远程对齐 + 建/进 ../wt-A05 + 打包现场
    tb start A-05

    # 2) （网页端）粘现场，让 AI 只回 unified diff，复制回来

    # 3) 定向落盘到工作树
    tb apply A-05
    tb apply A-05 --from-file C:\tmp\fix.diff

    # 4) 合规提交（仅本地）
    tb commit A-05 --agent "WorkBuddy" --scope "terails/web/app.js" --ledger A-05/R1 -m "fix(web): 修滚动"

    # 5) 收工：push + 核对远端 + 回推结论 + 打印合入命令
    tb finish A-05 --ledger A-05/R1 --summary "滚动粘底已修复，pytest 47 passed"

    # 6) 服务其他本地 Git 项目（通用模式：无台账 / 无桌面端 / 无工作树）
    tb --repo D:\proj pack-decision       # 全景决策快照
    tb --repo D:\proj start               # 对齐远端 + 打包现场
    tb --repo D:\proj apply               # 预检 + y/N + git apply
    tb --repo D:\proj commit -m "fix: 一句话"
    tb --repo D:\proj finish --summary "已完成"

    # 7) 图形界面（点按钮的版本；桌面快捷方式用 create_gui_shortcut.ps1 生成）
    py -3.12 tools\bridge_gui.py

.NOTES
    本文件必须以「UTF-8 with BOM」保存：Windows PowerShell 5.1 不认无 BOM 的
    UTF-8 脚本，中文注释会被按 GBK 解码而导致语法错误。改动后请确认 BOM 仍在。

    直接双击 .ps1 是否运行取决于文件关联；若被记事本打开，请改用
    右键「使用 PowerShell 运行」，或执行：
        powershell -NoProfile -ExecutionPolicy Bypass -File tools\bridge.ps1 pack
    执行策略受限时，Bypass 只对本次进程生效，不改系统设置。
#>

$ErrorActionPreference = 'Stop'

# ---- UTF-8 全链路（PS 5.1 兼容写法）
try { [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false) } catch { }
try { [Console]::InputEncoding = New-Object System.Text.UTF8Encoding($false) } catch { }
try { $OutputEncoding = New-Object System.Text.UTF8Encoding($false) } catch { }
$env:PYTHONIOENCODING = 'utf-8'
$env:PYTHONUTF8 = '1'

$here = Split-Path -Parent $MyInvocation.MyCommand.Definition
$scriptPath = Join-Path $here 'web_bridge.py'
if (-not (Test-Path -LiteralPath $scriptPath)) {
    Write-Host "[bridge] 找不到 web_bridge.py：$scriptPath" -ForegroundColor Red
    exit 2
}

function Test-BridgePython {
    param([string[]]$Candidate)
    try {
        $exe = $Candidate[0]
        if (-not (Get-Command $exe -ErrorAction SilentlyContinue)) { return $false }
        $pre = @()
        if ($Candidate.Count -gt 1) { $pre = $Candidate[1..($Candidate.Count - 1)] }
        & $exe @pre -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" 2>$null | Out-Null
        return ($LASTEXITCODE -eq 0)
    }
    catch {
        return $false
    }
}

$candidates = New-Object System.Collections.ArrayList
if ($env:TERAILS_BRIDGE_PYTHON) { [void]$candidates.Add(@($env:TERAILS_BRIDGE_PYTHON)) }
[void]$candidates.Add(@('python'))
[void]$candidates.Add(@('py', '-3.12'))
[void]$candidates.Add(@('py', '-3'))

$pythonCmd = $null
foreach ($cand in $candidates) {
    if (Test-BridgePython -Candidate $cand) { $pythonCmd = $cand; break }
}

if ($null -eq $pythonCmd) {
    Write-Host "[bridge] 未找到 Python 3.10+。请安装，或用 TERAILS_BRIDGE_PYTHON 指定解释器路径。" -ForegroundColor Red
    exit 2
}

# ---- 参数透传（$args 保留原始形态，含 --xxx）
function Test-ExplorerParent {
    # 只有真正双击（父进程是 explorer）才停留等回车，避免被脚本/计划任务调用时卡住
    try {
        $self = Get-CimInstance Win32_Process -Filter "ProcessId=$PID" -ErrorAction Stop
        $parent = Get-Process -Id $self.ParentProcessId -ErrorAction SilentlyContinue
        if ($null -ne $parent) { return ($parent.ProcessName -eq 'explorer') }
    }
    catch { }
    return $false
}

$bridgeArgs = @($args)
# -InstallAlias / --install-alias 等价于 install-tb
if ($bridgeArgs.Count -gt 0 -and @('-InstallAlias', '--install-alias', '-install-tb') -contains $bridgeArgs[0]) {
    if ($bridgeArgs.Count -gt 1) {
        $rest = $bridgeArgs[1..($bridgeArgs.Count - 1)]
    }
    else {
        $rest = @()
    }
    $bridgeArgs = @('install-tb') + $rest
}

$doubleClick = $false
if ($bridgeArgs.Count -eq 0) {
    $bridgeArgs = @('pack')
    $doubleClick = (Test-ExplorerParent) -and (-not [Console]::IsInputRedirected)
    Write-Host "[bridge] 未提供子命令，默认执行 pack（打包现场到剪贴板）。" -ForegroundColor DarkGray
}

$exe = $pythonCmd[0]
$pre = @()
if ($pythonCmd.Count -gt 1) { $pre = $pythonCmd[1..($pythonCmd.Count - 1)] }

& $exe @pre $scriptPath @bridgeArgs
$code = $LASTEXITCODE

if ($doubleClick) {
    Write-Host ""
    Read-Host "[bridge] 按回车关闭窗口" | Out-Null
}

exit $code
