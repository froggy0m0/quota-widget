param(
    [Parameter(Mandatory = $true)]
    [string]$ExecutablePath,
    [ValidateRange(1, 5)]
    [int]$Iterations = 3,
    [ValidateRange(5, 60)]
    [int]$TimeoutSeconds = 30,
    [switch]$InteractiveClose
)

$ErrorActionPreference = 'Stop'
$resolvedExecutable = (Resolve-Path -LiteralPath $ExecutablePath).Path
Add-Type -AssemblyName System.Drawing

if (-not ('QuotaWidgetVisualCloseProbe' -as [type])) {
    Add-Type -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Imaging;
using System.Runtime.InteropServices;
using System.Text;

public static class QuotaWidgetVisualCloseProbe
{
    [StructLayout(LayoutKind.Sequential)]
    private struct WindowRect
    {
        public int Left;
        public int Top;
        public int Right;
        public int Bottom;
    }

    [UnmanagedFunctionPointer(CallingConvention.Winapi)]
    private delegate bool EnumWindowsProc(IntPtr window, IntPtr parameter);

    [DllImport("user32.dll")]
    private static extern bool EnumWindows(EnumWindowsProc callback, IntPtr parameter);

    [DllImport("user32.dll")]
    private static extern bool IsWindow(IntPtr window);

    [DllImport("user32.dll")]
    private static extern bool IsWindowVisible(IntPtr window);

    [DllImport("user32.dll")]
    private static extern bool IsHungAppWindow(IntPtr window);

    [DllImport("user32.dll")]
    private static extern uint GetWindowThreadProcessId(IntPtr window, out uint processId);

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    private static extern int GetWindowTextLength(IntPtr window);

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    private static extern int GetWindowText(IntPtr window, StringBuilder text, int maxLength);

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    private static extern int GetClassName(IntPtr window, StringBuilder className, int maxCount);

    [DllImport("user32.dll")]
    private static extern bool GetWindowRect(IntPtr window, out WindowRect rect);

    [DllImport("user32.dll")]
    private static extern bool PostMessage(IntPtr window, uint message, IntPtr wParam, IntPtr lParam);

    [DllImport("user32.dll")]
    private static extern bool SetProcessDPIAware();

    [DllImport("user32.dll")]
    private static extern int GetSystemMetrics(int index);

    public static void MakeDpiAware()
    {
        SetProcessDPIAware();
    }

    public static IntPtr[] FindVisibleWidgetWindows()
    {
        var found = new List<IntPtr>();
        EnumWindowsProc callback = delegate(IntPtr window, IntPtr parameter)
        {
            if (!IsWindowVisible(window)) return true;
            if (GetWindowTitle(window) == "Codex Quota" || GetWindowTitle(window) == "Claude Quota")
                found.Add(window);
            return true;
        };
        EnumWindows(callback, IntPtr.Zero);
        return found.ToArray();
    }

    public static IntPtr[] FindProcessWindows(int processId, bool visibleOnly)
    {
        var found = new List<IntPtr>();
        EnumWindowsProc callback = delegate(IntPtr window, IntPtr parameter)
        {
            uint ownerProcessId;
            GetWindowThreadProcessId(window, out ownerProcessId);
            if (ownerProcessId != (uint)processId) return true;
            if (visibleOnly && !IsWindowVisible(window)) return true;
            found.Add(window);
            return true;
        };
        EnumWindows(callback, IntPtr.Zero);
        return found.ToArray();
    }

    public static IntPtr[] FindVisibleWindowsOverlapping(int x, int y, int width, int height)
    {
        var found = new List<IntPtr>();
        int right = x + width;
        int bottom = y + height;
        EnumWindowsProc callback = delegate(IntPtr window, IntPtr parameter)
        {
            if (!IsWindowVisible(window)) return true;
            WindowRect rect;
            if (!GetWindowRect(window, out rect)) return true;
            if (rect.Right <= x || rect.Bottom <= y || rect.Left >= right || rect.Top >= bottom)
                return true;
            found.Add(window);
            return true;
        };
        EnumWindows(callback, IntPtr.Zero);
        return found.ToArray();
    }

    public static int GetProcessId(IntPtr window)
    {
        uint processId;
        GetWindowThreadProcessId(window, out processId);
        return (int)processId;
    }

    public static bool IsVisible(IntPtr window)
    {
        return IsWindow(window) && IsWindowVisible(window);
    }

    public static bool IsHung(IntPtr window)
    {
        return IsWindow(window) && IsHungAppWindow(window);
    }

    public static bool RequestClose(IntPtr window)
    {
        return PostMessage(window, 0x0010, IntPtr.Zero, IntPtr.Zero);
    }

    public static string GetWindowTitle(IntPtr window)
    {
        int length = GetWindowTextLength(window);
        var title = new StringBuilder(Math.Max(length + 1, 2));
        GetWindowText(window, title, title.Capacity);
        return title.ToString();
    }

    public static string GetWindowClass(IntPtr window)
    {
        var name = new StringBuilder(256);
        GetClassName(window, name, name.Capacity);
        return name.ToString();
    }

    public static int[] GetWindowBounds(IntPtr window)
    {
        WindowRect rect;
        if (!GetWindowRect(window, out rect)) return new int[0];
        return new int[] { rect.Left, rect.Top, rect.Right - rect.Left, rect.Bottom - rect.Top };
    }

    public static int[] GetVirtualScreenBounds()
    {
        return new int[] {
            GetSystemMetrics(76), GetSystemMetrics(77),
            GetSystemMetrics(78), GetSystemMetrics(79)
        };
    }

    public static Bitmap CaptureVirtualScreen()
    {
        int[] bounds = GetVirtualScreenBounds();
        return Capture(bounds[0], bounds[1], bounds[2], bounds[3]);
    }

    public static double ChangedPixelPercent(
        Bitmap baseline, int originX, int originY, int x, int y, int width, int height,
        int sampleStep, int channelThreshold)
    {
        if (width <= 0 || height <= 0 || sampleStep <= 0) return -1;
        int baseX = x - originX;
        int baseY = y - originY;
        if (baseX < 0 || baseY < 0 || baseX + width > baseline.Width || baseY + height > baseline.Height)
            return -1;

        using (Bitmap current = Capture(x, y, width, height))
        {
            int changed = 0;
            int sampled = 0;
            for (int py = 0; py < height; py += sampleStep)
            {
                for (int px = 0; px < width; px += sampleStep)
                {
                    Color before = baseline.GetPixel(baseX + px, baseY + py);
                    Color after = current.GetPixel(px, py);
                    if (Math.Abs(before.R - after.R) > channelThreshold ||
                        Math.Abs(before.G - after.G) > channelThreshold ||
                        Math.Abs(before.B - after.B) > channelThreshold)
                        changed++;
                    sampled++;
                }
            }
            return sampled == 0 ? 0 : changed * 100.0 / sampled;
        }
    }

    private static Bitmap Capture(int x, int y, int width, int height)
    {
        var bitmap = new Bitmap(width, height, PixelFormat.Format32bppArgb);
        using (Graphics graphics = Graphics.FromImage(bitmap))
        {
            graphics.CopyFromScreen(x, y, 0, 0, new Size(width, height), CopyPixelOperation.SourceCopy);
        }
        return bitmap;
    }
}
'@ -ReferencedAssemblies System.Drawing.dll | Out-Null
}

function Get-WindowTable([int]$ProcessId) {
    $handles = @([QuotaWidgetVisualCloseProbe]::FindProcessWindows($ProcessId, $false))
    foreach ($handle in $handles) {
        $bounds = @([QuotaWidgetVisualCloseProbe]::GetWindowBounds($handle))
        $boundsText = 'unavailable'
        if ($bounds.Length -eq 4) { $boundsText = $bounds -join ',' }
        [pscustomobject]@{
            Handle = ('0x{0:X}' -f $handle.ToInt64())
            Visible = [QuotaWidgetVisualCloseProbe]::IsVisible($handle)
            Class = [QuotaWidgetVisualCloseProbe]::GetWindowClass($handle)
            Title = [QuotaWidgetVisualCloseProbe]::GetWindowTitle($handle)
            Bounds = $boundsText
        }
    }
}

function Get-WindowObservation([IntPtr]$Handle) {
    $ownerProcessId = [QuotaWidgetVisualCloseProbe]::GetProcessId($Handle)
    $processName = 'exited or unavailable'
    try { $processName = (Get-Process -Id $ownerProcessId -ErrorAction Stop).ProcessName } catch { }
    $bounds = @([QuotaWidgetVisualCloseProbe]::GetWindowBounds($Handle))
    $boundsText = 'unavailable'
    if ($bounds.Length -eq 4) { $boundsText = $bounds -join ',' }
    [pscustomobject]@{
        Handle = ('0x{0:X}' -f $Handle.ToInt64())
        ProcessId = $ownerProcessId
        Process = $processName
        Visible = [QuotaWidgetVisualCloseProbe]::IsVisible($Handle)
        Hung = [QuotaWidgetVisualCloseProbe]::IsHung($Handle)
        Class = [QuotaWidgetVisualCloseProbe]::GetWindowClass($Handle)
        Title = [QuotaWidgetVisualCloseProbe]::GetWindowTitle($Handle)
        Bounds = $boundsText
    }
}

function Get-ProfileTextSince([string]$Path, [long]$Offset) {
    if (-not (Test-Path -LiteralPath $Path)) { return '' }
    $stream = [IO.File]::Open($Path, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::ReadWrite)
    try {
        if ($stream.Length -le $Offset) { return '' }
        $stream.Seek($Offset, [IO.SeekOrigin]::Begin) | Out-Null
        $reader = [IO.StreamReader]::new($stream, [Text.Encoding]::UTF8, $false, 1024, $true)
        try { return $reader.ReadToEnd() } finally { $reader.Dispose() }
    } finally {
        $stream.Dispose()
    }
}

[QuotaWidgetVisualCloseProbe]::MakeDpiAware()
$alreadyVisible = @([QuotaWidgetVisualCloseProbe]::FindVisibleWidgetWindows())
if ($alreadyVisible.Length -gt 0) {
    foreach ($handle in $alreadyVisible) {
        $existingProcessId = [QuotaWidgetVisualCloseProbe]::GetProcessId($handle)
        Write-Output "Existing widget window (PID $existingProcessId)"
        Get-WindowTable $existingProcessId | Format-Table -AutoSize
    }
    throw 'Close all visible Quota Widget windows before measuring.'
}

$results = @()
for ($run = 1; $run -le $Iterations; $run++) {
    $screenBounds = @([QuotaWidgetVisualCloseProbe]::GetVirtualScreenBounds())
    $baseline = [QuotaWidgetVisualCloseProbe]::CaptureVirtualScreen()
    $process = $null
    try {
        $pythonTempDirectory = @($env:TMPDIR, $env:TEMP, $env:TMP) |
            Where-Object { -not [string]::IsNullOrWhiteSpace($_) } |
            Select-Object -First 1
        if (-not $pythonTempDirectory) { $pythonTempDirectory = [IO.Path]::GetTempPath() }
        $profilePath = Join-Path $pythonTempDirectory 'QuotaWidget-startup.log'
        $profileOffset = 0L
        if ($InteractiveClose -and (Test-Path -LiteralPath $profilePath)) {
            $profileOffset = (Get-Item -LiteralPath $profilePath).Length
        }
        $startupWatch = [System.Diagnostics.Stopwatch]::StartNew()
        $arguments = @('--provider', 'codex', '--profile-startup')
        $process = Start-Process -FilePath $resolvedExecutable `
            -ArgumentList $arguments -PassThru
        $startupDeadline = [DateTime]::UtcNow.AddSeconds($TimeoutSeconds)
        $widgetWindow = [IntPtr]::Zero

        while ($widgetWindow -eq [IntPtr]::Zero) {
            $visible = @([QuotaWidgetVisualCloseProbe]::FindVisibleWidgetWindows())
            if ($visible.Length -gt 1) {
                throw 'More than one widget window appeared; measurement stopped.'
            }
            if ($visible.Length -eq 1) {
                $widgetWindow = $visible[0]
                break
            }
            if ($process.HasExited) {
                throw "Widget process exited with code $($process.ExitCode) before its window appeared."
            }
            if ([DateTime]::UtcNow -ge $startupDeadline) {
                throw "Widget did not appear within $TimeoutSeconds seconds."
            }
            Start-Sleep -Milliseconds 20
        }
        $startupWatch.Stop()

        $widgetProcessId = [QuotaWidgetVisualCloseProbe]::GetProcessId($widgetWindow)
        $visibleBefore = @([QuotaWidgetVisualCloseProbe]::FindProcessWindows($widgetProcessId, $true))
        $region = $null
        foreach ($handle in $visibleBefore) {
            $windowBounds = @([QuotaWidgetVisualCloseProbe]::GetWindowBounds($handle))
            if ($windowBounds.Length -ne 4 -or $windowBounds[2] -le 0 -or $windowBounds[3] -le 0) {
                continue
            }
            if ($null -eq $region) {
                $region = @($windowBounds[0], $windowBounds[1],
                            ($windowBounds[0] + $windowBounds[2]),
                            ($windowBounds[1] + $windowBounds[3]))
            } else {
                $region[0] = [Math]::Min($region[0], $windowBounds[0])
                $region[1] = [Math]::Min($region[1], $windowBounds[1])
                $region[2] = [Math]::Max($region[2], $windowBounds[0] + $windowBounds[2])
                $region[3] = [Math]::Max($region[3], $windowBounds[1] + $windowBounds[3])
            }
        }
        if ($null -eq $region) {
            throw 'Could not get visible widget process window bounds for the screen comparison.'
        }
        $region[0] = [Math]::Max($region[0], $screenBounds[0])
        $region[1] = [Math]::Max($region[1], $screenBounds[1])
        $region[2] = [Math]::Min($region[2], $screenBounds[0] + $screenBounds[2])
        $region[3] = [Math]::Min($region[3], $screenBounds[1] + $screenBounds[3])
        $regionWidth = $region[2] - $region[0]
        $regionHeight = $region[3] - $region[1]
        if ($regionWidth -le 0 -or $regionHeight -le 0) {
            throw 'Widget windows are outside the captured desktop bounds.'
        }
        Write-Output "Run ${run}: windows owned by widget process before close (PID $widgetProcessId)"
        Get-WindowTable $widgetProcessId | Format-Table -AutoSize

        $closeWatch = [System.Diagnostics.Stopwatch]::StartNew()
        $closeRequestedMs = 0.0
        if ($InteractiveClose) {
            $closeRequestedMs = $null
            $profilePattern = '(?m)^\[DEBUG-startup-a91d\] pid=' + $widgetProcessId + ' .* close requested\r?$'
            Write-Output 'Close this run with the widget menu: right-click the deer, choose 종료.'
            Write-Output "Watching close event in startup log: $profilePath"
        } elseif (-not [QuotaWidgetVisualCloseProbe]::RequestClose($widgetWindow)) {
            throw 'Windows did not accept the widget close request.'
        }

        $mainWindowGoneMs = $null
        $allVisibleWindowsGoneMs = $null
        $visualClearMs = $null
        $clearCandidateMs = $null
        $processExitMs = $null
        $lastChangedPercent = 100.0
        $ghostWindowObserved = $false
        $observedWindows = @{}
        $processWindowObservations = @{}
        $deadline = [DateTime]::UtcNow.AddSeconds($TimeoutSeconds)

        while ([DateTime]::UtcNow -lt $deadline) {
            if ($InteractiveClose -and $null -eq $closeRequestedMs) {
                $profileText = Get-ProfileTextSince $profilePath $profileOffset
                if ($profileText -match $profilePattern) {
                    $closeRequestedMs = $closeWatch.Elapsed.TotalMilliseconds
                    $deadline = [DateTime]::UtcNow.AddSeconds($TimeoutSeconds)
                } elseif ($process.HasExited) {
                    throw "Widget process exited before the menu close action was observed in $profilePath."
                } else {
                    Start-Sleep -Milliseconds 50
                    continue
                }
            }

            $elapsedMs = $closeWatch.Elapsed.TotalMilliseconds - $closeRequestedMs
            if ($null -eq $mainWindowGoneMs -and -not [QuotaWidgetVisualCloseProbe]::IsVisible($widgetWindow)) {
                $mainWindowGoneMs = $elapsedMs
            }

            $visibleProcessWindows = @([QuotaWidgetVisualCloseProbe]::FindProcessWindows($widgetProcessId, $true))
            if ($null -eq $allVisibleWindowsGoneMs -and $visibleProcessWindows.Length -eq 0) {
                $allVisibleWindowsGoneMs = $elapsedMs
            }
            foreach ($handle in $visibleProcessWindows) {
                $handleText = '0x{0:X}' -f $handle.ToInt64()
                $observation = Get-WindowObservation $handle
                if (-not $processWindowObservations.ContainsKey($handleText)) {
                    $processWindowObservations[$handleText] = [pscustomobject]@{
                        FirstSeenAfterCloseMs = [Math]::Round($elapsedMs, 1)
                        LastSeenAfterCloseMs = [Math]::Round($elapsedMs, 1)
                        SeenSamples = 1
                        Handle = $observation.Handle
                        ProcessId = $observation.ProcessId
                        Process = $observation.Process
                        Hung = $observation.Hung
                        Class = $observation.Class
                        Title = $observation.Title
                        Bounds = $observation.Bounds
                    }
                } else {
                    $existingObservation = $processWindowObservations[$handleText]
                    $existingObservation.LastSeenAfterCloseMs = [Math]::Round($elapsedMs, 1)
                    $existingObservation.SeenSamples++
                    $existingObservation.Hung = $existingObservation.Hung -or $observation.Hung
                    $existingObservation.Class = $observation.Class
                    $existingObservation.Title = $observation.Title
                    $existingObservation.Bounds = $observation.Bounds
                }
            }

            $overlappingHandles = @([QuotaWidgetVisualCloseProbe]::FindVisibleWindowsOverlapping(
                $region[0], $region[1], $regionWidth, $regionHeight
            ))
            foreach ($handle in $overlappingHandles) {
                $handleText = '0x{0:X}' -f $handle.ToInt64()
                if (-not $observedWindows.ContainsKey($handleText)) {
                    $observation = Get-WindowObservation $handle
                    if ($null -eq $observation) { continue }
                    $observedWindows[$handleText] = [pscustomobject]@{
                        FirstSeenAfterCloseMs = [Math]::Round($elapsedMs, 1)
                        LastSeenAfterCloseMs = [Math]::Round($elapsedMs, 1)
                        SeenSamples = 1
                        Handle = $observation.Handle
                        ProcessId = $observation.ProcessId
                        Process = $observation.Process
                        Hung = $observation.Hung
                        Class = $observation.Class
                        Title = $observation.Title
                        Bounds = $observation.Bounds
                    }
                } else {
                    $existingObservation = $observedWindows[$handleText]
                    $existingObservation.LastSeenAfterCloseMs = [Math]::Round($elapsedMs, 1)
                    $existingObservation.SeenSamples++
                    $existingObservation.Hung = $existingObservation.Hung -or `
                        [QuotaWidgetVisualCloseProbe]::IsHung($handle)
                    $existingObservation.Class = [QuotaWidgetVisualCloseProbe]::GetWindowClass($handle)
                    $existingObservation.Title = [QuotaWidgetVisualCloseProbe]::GetWindowTitle($handle)
                    $bounds = @([QuotaWidgetVisualCloseProbe]::GetWindowBounds($handle))
                    if ($bounds.Length -eq 4) { $existingObservation.Bounds = $bounds -join ',' }
                }
                if ($observedWindows[$handleText].Hung -or
                    $observedWindows[$handleText].Class -match '^Ghost') {
                    $ghostWindowObserved = $true
                }
            }

            $lastChangedPercent = [QuotaWidgetVisualCloseProbe]::ChangedPixelPercent(
                $baseline, $screenBounds[0], $screenBounds[1],
                $region[0], $region[1], $regionWidth, $regionHeight, 4, 16
            )
            if ($lastChangedPercent -ge 0 -and $lastChangedPercent -le 1.0) {
                if ($null -eq $clearCandidateMs) {
                    $clearCandidateMs = $elapsedMs
                } elseif ($elapsedMs - $clearCandidateMs -ge 250) {
                    $visualClearMs = $clearCandidateMs
                }
            } else {
                $clearCandidateMs = $null
                $visualClearMs = $null
            }

            if ($null -eq $processExitMs -and $process.HasExited) {
                $processExitMs = $elapsedMs
            }
            if ($null -ne $mainWindowGoneMs -and $null -ne $allVisibleWindowsGoneMs -and
                $null -ne $visualClearMs -and $null -ne $processExitMs) {
                break
            }
            Start-Sleep -Milliseconds 50
        }
        $closeWatch.Stop()

        $visibleAfter = @(Get-WindowTable $widgetProcessId)
        if ($visibleAfter.Length -gt 0) {
            Write-Output "Run ${run}: window handles still owned by widget process at completion"
            $visibleAfter | Format-Table -AutoSize
        }
        if ($processWindowObservations.Count -gt 0) {
            Write-Output "Run ${run}: visible windows owned by widget process after close"
            @($processWindowObservations.Values | Sort-Object FirstSeenAfterCloseMs) | Format-Table -AutoSize
        }
        if ($observedWindows.Count -gt 0) {
            Write-Output "Run ${run}: visible windows overlapping the widget area after close"
            @($observedWindows.Values | Sort-Object FirstSeenAfterCloseMs) | Format-Table -AutoSize
        } else {
            Write-Output "Run ${run}: no visible top-level window overlapped the widget area after close was requested."
        }

        $mainWindowGoneValue = $null
        $allVisibleWindowsGoneValue = $null
        $visualClearValue = $null
        $processExitValue = $null
        if ($null -ne $mainWindowGoneMs) { $mainWindowGoneValue = [Math]::Round($mainWindowGoneMs, 1) }
        if ($null -ne $allVisibleWindowsGoneMs) { $allVisibleWindowsGoneValue = [Math]::Round($allVisibleWindowsGoneMs, 1) }
        if ($null -ne $visualClearMs) { $visualClearValue = [Math]::Round($visualClearMs, 1) }
        if ($null -ne $processExitMs) { $processExitValue = [Math]::Round($processExitMs, 1) }
        $results += [pscustomobject]@{
            Run = $run
            StartToVisibleMs = [Math]::Round($startupWatch.Elapsed.TotalMilliseconds, 1)
            MainWindowGoneMs = $mainWindowGoneValue
            AllVisibleWindowsGoneMs = $allVisibleWindowsGoneValue
            ScreenRegionClearMs = $visualClearValue
            ScreenChangedPixelsPercent = [Math]::Round($lastChangedPercent, 2)
            GhostWindowObserved = $ghostWindowObserved
            ProcessExitMs = $processExitValue
        }
    } finally {
        if ($null -ne $process -and -not $process.HasExited) {
            $remainingHandles = @([QuotaWidgetVisualCloseProbe]::FindProcessWindows($process.Id, $true))
            foreach ($handle in $remainingHandles) {
                [QuotaWidgetVisualCloseProbe]::RequestClose($handle) | Out-Null
            }
            $process.WaitForExit(3000) | Out-Null
            if (-not $process.HasExited) {
                Write-Warning "Diagnostic process $($process.Id) is still running; close that test window manually."
            }
        }
        $baseline.Dispose()
    }
}

$results | Format-Table -AutoSize
$failed = @($results | Where-Object {
    $null -eq $_.MainWindowGoneMs -or $_.MainWindowGoneMs -gt 500 -or
    $null -eq $_.AllVisibleWindowsGoneMs -or $_.AllVisibleWindowsGoneMs -gt 500 -or
    $null -eq $_.ScreenRegionClearMs -or $_.ScreenRegionClearMs -gt 500 -or
    $_.GhostWindowObserved -or $null -eq $_.ProcessExitMs -or $_.ProcessExitMs -gt 5000
})
if ($failed.Length -gt 0) {
    throw 'Visual close target failed; use the window table and screen-region change percentage to identify the leftover surface.'
}
Write-Output 'PASS: widget windows and screen area cleared within 500 ms, no ghost window was observed, and the process exited within 5000 ms.'
