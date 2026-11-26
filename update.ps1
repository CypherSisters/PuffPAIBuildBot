<#
    PuffPAI BuildBot updater (Windows, PowerShell 5.1 or newer), D247.
    Brings the BuildBot you already have to a newer build, in place: same folder, same bot, same vault and PIN.

    The zip way: unpack the new build anywhere (not inside your BuildBot folder), open that folder and double-click
    "Update BuildBot.cmd". It asks for your BuildBot folder: drag that folder into the window and press Enter. Or:
        powershell -NoProfile -ExecutionPolicy Bypass -File update.ps1 "C:\PuffPAI\BuildBotv2"
    From any copy of this file, -From names the new build's folder or .zip.

    The git way, in your git clone (test 16 has no updater, so it comes from the new branch first):
        git fetch origin test17
        git show FETCH_HEAD:update.ps1 > $env:TEMP\update-buildbot.ps1; powershell -NoProfile -ExecutionPolicy Bypass -File $env:TEMP\update-buildbot.ps1 -Branch test17

    Undo the last update:  powershell -NoProfile -ExecutionPolicy Bypass -File update.ps1 -Back   (in the updated folder)

    It asks one question before it changes anything. -DryRun shows every step and changes nothing.
    The steps themselves are in scripts\update_bot.py, run with your BuildBot's own .venv Python. This file only finds
    that Python and, for the git way, fetches the branch from your clone's own origin. Nothing else is downloaded,
    unless the new build needs different Python parts (it says so before it asks).
    ASCII only in what it prints.
#>

[CmdletBinding()]
param(
    [Parameter(Position = 0)][string]$Folder = "",   # the BuildBot folder you have (the one with Start BuildBot.cmd)
    [string]$From = "",                              # the new build: its folder or .zip (default: the folder this file is in)
    [string]$Branch = "",                            # the git way: the branch on origin
    [string[]]$Bot = @(),                            # a bot that uses the folder but has no launcher there
    [switch]$Back,                                   # undo the last update
    [switch]$DryRun,                                 # show every step and change nothing
    [switch]$Start,                                  # start BuildBot when it is done
    [switch]$Help
)

$ErrorActionPreference = "Continue"   # native git and python say their own errors; each exit code is checked
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path

function Say ($m) { Write-Host $m }
function Pause-IfAlone {
    if ($env:PUFFPAI_NO_PAUSE) { return }
    try { if ([Console]::IsInputRedirected) { return } } catch { return }
    try { [void](Read-Host "Press Enter to close this window") } catch { }
}
function Fail ($m) { Say ""; Say $m; Pause-IfAlone; exit 1 }

if ($Help) {
    Say "BuildBot updater for Windows."
    Say ""
    Say "    update.ps1 [FOLDER] [-From ZIP-OR-FOLDER] [-DryRun] [-Start]    the zip way"
    Say "    update.ps1 -Branch NAME [-Folder FOLDER] [-DryRun]              the git way (FOLDER: here)"
    Say "    update.ps1 -Back [-Folder FOLDER]                               undo the last update"
    Say ""
    Say "  FOLDER   your BuildBot folder, the one with Start BuildBot.cmd in it (asked when missing)"
    Say "  -From    the new build: the folder you unpacked it in, or its .zip (default: this file's folder)"
    Say "  -Branch  the git way: the branch on your clone's origin, for example test17"
    Say "  -Bot     a bot that uses the folder but has no launcher there (repeat it)"
    Say "  -Back    put back the build and bot files from before the last update"
    Say "  -DryRun  show every step and change nothing"
    Say "  -Start   start BuildBot when it is done"
    exit 0
}

function Clean-Path ([string]$p) { return $p.Trim().Trim('"').Trim("'").Trim() }

if (-not $Folder) {
    if ($Branch) { $Folder = (Get-Location).ProviderPath }
    elseif ($Back) { $Folder = $Here }
    else {
        Say ""
        Say "BuildBot update"
        Say ("New build: " + $(if ($From) { $From } else { $Here }))
        Say "Which BuildBot do you want to update? Drag its folder (the one with Start BuildBot.cmd in it) into this"
        Say "window, or paste its path, then press Enter."
        try { $Folder = Read-Host "BuildBot folder" } catch { $Folder = "" }
    }
}
$Folder = Clean-Path $Folder
if (-not $Folder) { Fail "No folder was given, so nothing was changed." }
if (-not (Test-Path -LiteralPath $Folder -PathType Container)) {
    # A double-click or a drop goes through cmd, which changes a name with %...% in it before this file sees it.
    Fail ("There is no folder at " + $Folder + ". Nothing was changed. If your folder's name has a % in it, Windows changed it on the way: open PowerShell and type" +
          " powershell -NoProfile -ExecutionPolicy Bypass -File """ + (Join-Path $Here "update.ps1") + """ and press Enter; it asks for the folder.")
}
$Folder = (Resolve-Path -LiteralPath $Folder).ProviderPath.TrimEnd("\")
$Py = Join-Path $Folder ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $Py)) {
    Fail ($Folder + " has no .venv\Scripts\python.exe, so it is not a BuildBot that install.ps1 set up. Give the folder with Start BuildBot.cmd in it. Nothing was changed.")
}

$Script = Join-Path $Here "scripts\update_bot.py"
$PyArgs = @("--target", $Folder)
$Temp = ""
if ($Branch) {
    if ($Branch -notmatch '^[A-Za-z0-9][A-Za-z0-9._/-]{0,99}$' -or $Branch.Contains("..")) { Fail ("'" + $Branch + "' can't be a branch name. Nothing was changed.") }
    $top = (& git -C $Folder rev-parse --show-toplevel 2>$null)
    if ($LASTEXITCODE -ne 0 -or -not $top) { Fail ($Folder + " is not a git clone. For a BuildBot from a zip, use the zip way. Nothing was changed.") }
    $origin = (& git -C $Folder remote get-url origin 2>$null)
    if (-not $origin) { Fail "This clone has no origin, so there is nowhere to get the branch from. Nothing was changed." }
    $origin = ([string]$origin) -replace '(?<=://)[^/@\s]*@', ''        # a user name or token is never shown
    if ($DryRun) {
        Say ("(Practice run: the branch is not fetched. It uses origin/" + $Branch + " as this clone already has it.)")
    } else {
        Say ("Getting branch " + $Branch + " from origin (" + $origin + "). This is an ordinary git fetch: it downloads the new commit into git's own store and sets origin/" + $Branch + ", and changes no file in your folder and none of your branches. After this git is only read.")
        & git -C $Folder fetch origin ("+refs/heads/" + $Branch + ":refs/remotes/origin/" + $Branch)
        if ($LASTEXITCODE -ne 0) { Fail "git fetch did not work. The lines above say why. Nothing was changed." }
    }
    $sha = (& git -C $Folder rev-parse --verify --quiet ("refs/remotes/origin/" + $Branch + "^{commit}"))
    if (-not $sha) { Fail ("origin/" + $Branch + " is not in this clone. Run without -DryRun, or first: git fetch origin " + $Branch) }
    $sha = ([string]$sha).Trim()
    # The steps come from the new build itself: test 16 and older have no updater.
    $lines = & git -C $Folder show ($sha + ":scripts/update_bot.py")
    if ($LASTEXITCODE -ne 0 -or -not $lines) { Fail ("Branch " + $Branch + " has no updater (scripts/update_bot.py). Nothing was changed.") }
    $Temp = Join-Path ([System.IO.Path]::GetTempPath()) ("update_bot-" + $PID + ".py")
    [System.IO.File]::WriteAllText($Temp, (($lines -join "`n") + "`n"), (New-Object System.Text.UTF8Encoding $false))
    $Script = $Temp
    $PyArgs += @("--git-branch", $Branch, "--git-commit", $sha)
} elseif ($Back) {
    $PyArgs += @("--back")
} else {
    if (-not $From) { $From = $Here }
    $From = Clean-Path $From
    if (-not (Test-Path -LiteralPath $From)) { Fail ("There is nothing at " + $From + ". Nothing was changed.") }
    $PyArgs += @("--source", (Resolve-Path -LiteralPath $From).ProviderPath)
}
if (-not (Test-Path -LiteralPath $Script)) { Fail ("The updater's steps are missing (" + $Script + "). Unpack the whole new build and run it again.") }
foreach ($b in $Bot) { $PyArgs += @("--bot", $b) }
if ($DryRun) { $PyArgs += @("--dry-run") }
if ($Start) { $PyArgs += @("--start") }

# -I: the Python of the BuildBot being updated, reading nothing from its old code, its folder or PYTHON* settings.
& $Py -I -B $Script @PyArgs
$code = $LASTEXITCODE
if ($Temp) { Remove-Item -LiteralPath $Temp -Force -ErrorAction SilentlyContinue }
Pause-IfAlone
exit $code
