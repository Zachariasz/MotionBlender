<#
.SYNOPSIS
    Run a Python script in Autodesk MotionBuilder batch mode with a hard timeout watchdog.

.DESCRIPTION
    Launches motionbuilder.exe -batch -suspendMessages -File <File>, enforces a strict
    WaitForExit timeout, and kills ONLY the spawned batch process ID on timeout or hang
    (such as license checkout prompts or C++ deadlocks), leaving any interactive
    MotionBuilder session untouched.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$File,

    [int]$TimeoutSeconds = 20,

    [string]$MotionBuilderExe = ""
)

$ErrorActionPreference = "Stop"

if ($TimeoutSeconds -lt 1) {
    Write-Error "TimeoutSeconds must be >= 1."
    exit 2
}

$resolvedFile = Resolve-Path -LiteralPath $File -ErrorAction SilentlyContinue
if (-not $resolvedFile) {
    Write-Error "Batch script not found: $File"
    exit 2
}

if (-not $MotionBuilderExe) {
    foreach ($year in @("2026", "2027", "2025", "2024")) {
        $candidate = "C:\Program Files\Autodesk\MotionBuilder $year\bin\x64\motionbuilder.exe"
        if (Test-Path -LiteralPath $candidate) {
            $MotionBuilderExe = $candidate
            break
        }
    }
}

if (-not $MotionBuilderExe -or -not (Test-Path -LiteralPath $MotionBuilderExe)) {
    Write-Error "MotionBuilder executable not found: $MotionBuilderExe"
    exit 2
}

$process = Start-Process -FilePath $MotionBuilderExe `
    -ArgumentList @("-batch", "-suspendMessages", "-File", $resolvedFile.Path) `
    -PassThru `
    -NoNewWindow

$timeoutMs = $TimeoutSeconds * 1000
if (-not $process.WaitForExit($timeoutMs)) {
    try {
        Stop-Process -Id $process.Id -Force -ErrorAction SilentlyContinue
    } catch {
    }
    Write-Output "TIMEOUT_KILLED: Batch run exceeded ${TimeoutSeconds}s (PID $($process.Id))."
    exit 124
}

# Flush ExitCode population after timed WaitForExit returns true.
$process.WaitForExit()
$exitCode = $process.ExitCode
if ($null -eq $exitCode) {
    $exitCode = 0
}
Write-Output ("EXIT_CODE=" + $exitCode)
exit $exitCode
