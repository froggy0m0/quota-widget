param(
    [Parameter(Mandatory = $true)]
    [string]$ExecutablePath,
    [ValidateRange(1, 10)]
    [int]$Iterations = 5,
    [ValidateRange(5, 120)]
    [int]$TimeoutSeconds = 30,
    [switch]$ProfileStartup
)

$ErrorActionPreference = 'Stop'
$resolvedExecutable = (Resolve-Path -LiteralPath $ExecutablePath).Path

if (-not ('QuotaWidgetWindowProbe' -as [type])) {
    Add-Type -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Text;

public static class QuotaWidgetWindowProbe
{
    [UnmanagedFunctionPointer(CallingConvention.Winapi)]
    private delegate bool EnumWindowsProc(IntPtr window, IntPtr parameter);

    [DllImport("user32.dll")]
    private static extern bool EnumWindows(EnumWindowsProc callback, IntPtr parameter);

    [DllImport("user32.dll")]
    private static extern bool IsWindow(IntPtr window);

    [DllImport("user32.dll")]
    private static extern bool IsWindowVisible(IntPtr window);

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    private static extern int GetWindowTextLength(IntPtr window);

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    private static extern int GetWindowText(IntPtr window, StringBuilder text, int maxLength);

    [DllImport("user32.dll")]
    private static extern bool PostMessage(IntPtr window, uint message, IntPtr wParam, IntPtr lParam);

    public static IntPtr[] FindVisibleWidgetWindows()
    {
        var found = new List<IntPtr>();
        EnumWindowsProc callback = delegate(IntPtr window, IntPtr parameter)
        {
            if (!IsWindowVisible(window)) return true;
            int length = GetWindowTextLength(window);
            if (length == 0) return true;
            var title = new StringBuilder(length + 1);
            GetWindowText(window, title, title.Capacity);
            string value = title.ToString();
            if (value == "Codex Quota" || value == "Claude Quota") found.Add(window);
            return true;
        };
        EnumWindows(callback, IntPtr.Zero);
        return found.ToArray();
    }

    public static bool IsVisible(IntPtr window)
    {
        return IsWindow(window) && IsWindowVisible(window);
    }

    public static bool RequestClose(IntPtr window)
    {
        return PostMessage(window, 0x0010, IntPtr.Zero, IntPtr.Zero);
    }
}
'@ | Out-Null
}

function Get-Median([double[]]$Values) {
    $ordered = @($Values | Sort-Object)
    $middle = [int][Math]::Floor($ordered.Length / 2)
    if ($ordered.Length % 2 -eq 1) {
        return [double]$ordered[$middle]
    }
    return (([double]$ordered[$middle - 1] + [double]$ordered[$middle]) / 2)
}

$existingWindows = [QuotaWidgetWindowProbe]::FindVisibleWidgetWindows()
if ($existingWindows.Length -gt 0) {
    throw 'Close all visible Quota Widget windows before measuring.'
}

$results = @()
$startupSamples = [System.Collections.Generic.List[double]]::new()
$windowCloseSamples = [System.Collections.Generic.List[double]]::new()
$processExitSamples = [System.Collections.Generic.List[double]]::new()

for ($run = 1; $run -le $Iterations; $run++) {
    $startupWatch = [System.Diagnostics.Stopwatch]::StartNew()
    $arguments = @('--provider', 'codex')
    if ($ProfileStartup) { $arguments += '--profile-startup' }
    $process = Start-Process -FilePath $resolvedExecutable `
        -ArgumentList $arguments -PassThru
    $deadline = [DateTime]::UtcNow.AddSeconds($TimeoutSeconds)
    $window = [IntPtr]::Zero

    while ($window -eq [IntPtr]::Zero) {
        $visibleWindows = [QuotaWidgetWindowProbe]::FindVisibleWidgetWindows()
        if ($visibleWindows.Length -gt 1) {
            throw 'More than one Quota Widget window appeared; measurement stopped.'
        }
        if ($visibleWindows.Length -eq 1) {
            $window = $visibleWindows[0]
            break
        }
        if ([DateTime]::UtcNow -ge $deadline) {
            throw "Widget did not appear within $TimeoutSeconds seconds."
        }
        if ($process.HasExited) {
            throw "Widget process exited with code $($process.ExitCode) before its window appeared."
        }
        Start-Sleep -Milliseconds 20
    }
    $startupWatch.Stop()

    $closeToExitWatch = [System.Diagnostics.Stopwatch]::StartNew()
    $windowCloseWatch = [System.Diagnostics.Stopwatch]::StartNew()
    if (-not [QuotaWidgetWindowProbe]::RequestClose($window)) {
        throw 'Windows did not accept the widget close request.'
    }
    $closeDeadline = [DateTime]::UtcNow.AddSeconds($TimeoutSeconds)
    while ([QuotaWidgetWindowProbe]::IsVisible($window)) {
        if ([DateTime]::UtcNow -ge $closeDeadline) {
            throw "Widget window did not close within $TimeoutSeconds seconds."
        }
        Start-Sleep -Milliseconds 10
    }
    $windowCloseWatch.Stop()

    $processExited = $process.WaitForExit($TimeoutSeconds * 1000)
    $closeToExitWatch.Stop()

    $startupMs = $startupWatch.Elapsed.TotalMilliseconds
    $windowCloseMs = $windowCloseWatch.Elapsed.TotalMilliseconds
    $processExitMs = if ($processExited) { $closeToExitWatch.Elapsed.TotalMilliseconds } else { $null }
    $processExitDisplay = if ($null -eq $processExitMs) { ">$TimeoutSeconds s" } else { [Math]::Round($processExitMs, 1) }
    $results += [pscustomobject]@{
        Run = $run
        StartToVisibleMs = [Math]::Round($startupMs, 1)
        CloseToWindowGoneMs = [Math]::Round($windowCloseMs, 1)
        CloseToProcessExitMs = $processExitDisplay
    }
    $startupSamples.Add($startupMs)
    $windowCloseSamples.Add($windowCloseMs)
    if ($null -ne $processExitMs) {
        $processExitSamples.Add($processExitMs)
    }

    if (-not $processExited) {
        $results | Format-Table -AutoSize
        throw "Widget window closed, but its process did not exit within $TimeoutSeconds seconds."
    }
}

$results | Format-Table -AutoSize
$medianStartupMs = [Math]::Round((Get-Median $startupSamples.ToArray()), 1)
$medianWindowCloseMs = [Math]::Round((Get-Median $windowCloseSamples.ToArray()), 1)
$medianProcessExitMs = [Math]::Round((Get-Median $processExitSamples.ToArray()), 1)
Write-Output "Median start-to-visible: $medianStartupMs ms (target <= 2000 ms)"
Write-Output "Median close-to-window-gone: $medianWindowCloseMs ms (target <= 500 ms)"
Write-Output "Median close-to-process-exit: $medianProcessExitMs ms"
if ($ProfileStartup) {
    Write-Output "Startup phases: $env:TEMP\QuotaWidget-startup.log"
}
if ($medianStartupMs -gt 2000 -or $medianWindowCloseMs -gt 500) {
    throw 'Widget lifecycle performance target failed.'
}
