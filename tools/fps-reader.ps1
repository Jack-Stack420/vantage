# Vantage's FPS reader. Run elevated by the scheduled task "Vantage-FPS" (tools\setup-vantage.ps1 installs it
# in C:\Program Files\Vantage with the pinned PresentMon console exe).
# (From an earlier monitor's FPS reader, renamed: its own task, mutex, trace session and file.)
#
# Read only: PresentMon listens to Windows' own frame events (ETW). Nothing is injected into or hooked
# onto any program, and nothing is written to any hardware.
#
# Vantage holds the mutex Local\Vantage-FPS-Want while a game runs. This script:
#   - first closes anything left over: a PresentMon from this folder, the trace session VantageFPS;
#   - without that mutex, stops there (Vantage runs the task once at startup for exactly this);
#   - with it, runs PresentMon and writes C:\ProgramData\Vantage\fps.json once a second: every
#     program that presented frames that second (exe name, process id, frame times, present mode);
#   - stops when the mutex is gone (the game ended, Vantage quit or crashed) or PresentMon ends,
#     and then closes the trace session, so no event-reading session is left behind.
# It takes no input from any file or argument.

$ErrorActionPreference = 'Stop'
$CODE = $PSScriptRoot
$OUT = "$env:ProgramData\Vantage\fps.json"
$PM = Join-Path $CODE 'PresentMon-2.6.1-x64.exe'
$SESSION = 'VantageFPS'
$WANT = 'Local\Vantage-FPS-Want'
$MAX_FRAMES = 1000  # frame times kept per program per second (1000 fps)

function Write-State($state, $procs, $errors) {
    $data = [ordered]@{ v = 1; time = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds() / 1000.0; state = $state; pid = $PID
        errors = @($errors); procs = @($procs) }
    $temp = "$OUT.tmp"
    [IO.File]::WriteAllText($temp, (ConvertTo-Json $data -Depth 5 -Compress))
    Move-Item -LiteralPath $temp -Destination $OUT -Force
}

function Test-Wanted {
    $mutex = $null
    if ([Threading.Mutex]::TryOpenExisting($WANT, [ref]$mutex)) { $mutex.Dispose(); return $true }
    return $false
}

function Stop-Leftovers {
    Get-CimInstance Win32_Process -Filter "Name='PresentMon-2.6.1-x64.exe'" |
        Where-Object { $_.ExecutablePath -eq $PM } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    & logman.exe stop $SESSION -ets 2>&1 | Out-Null  # nothing to stop is fine
}

Stop-Leftovers
if (-not (Test-Wanted)) {
    Write-State 'stopped' @() @()
    return
}

$info = New-Object Diagnostics.ProcessStartInfo $PM
$info.Arguments = "--output_stdout --no_console_stats --v1_metrics --session_name $SESSION --stop_existing_session " +
    "--exclude dwm.exe --no_track_input --no_track_gpu"
$info.UseShellExecute = $false
$info.RedirectStandardOutput = $true
$info.RedirectStandardError = $true
$info.CreateNoWindow = $true
$errors = @()
$process = $null
try {
    $process = [Diagnostics.Process]::Start($info)
    $errText = $process.StandardError.ReadToEndAsync()
    $columns = $null
    $frames = @{}  # process id -> @{ name; ms (list); mode }
    $next = [DateTime]::UtcNow.AddSeconds(1)
    $read = $process.StandardOutput.ReadLineAsync()
    Write-State 'running' @() @()
    while ($true) {
        if ($read.Wait(200)) {
            $line = $read.Result
            if ($null -eq $line) { break }  # PresentMon ended
            $read = $process.StandardOutput.ReadLineAsync()
            $cells = $line.Split(',')
            if ($null -eq $columns) {
                $columns = @{}  # names ignore case: MsBetweenPresents or msBetweenPresents
                for ($i = 0; $i -lt $cells.Count; $i++) { $columns[$cells[$i]] = $i }
                $frameColumn = @('msBetweenPresents', 'FrameTime') | Where-Object { $columns.ContainsKey($_) } |
                    Select-Object -First 1
                foreach ($need in 'Application', 'ProcessID', 'PresentMode') {
                    if (-not $columns.ContainsKey($need)) { throw "PresentMon gave no $need column." }
                }
                if (-not $frameColumn) { throw 'PresentMon gave no frame time column.' }
                $frameAt = $columns[$frameColumn]
            } elseif ($cells.Count -gt $frameAt) {
                $id = $cells[$columns['ProcessID']]
                $entry = $frames[$id]
                if ($null -eq $entry) {
                    $entry = @{ name = $cells[$columns['Application']]; ms = New-Object Collections.Generic.List[double]
                        mode = '' }
                    $frames[$id] = $entry
                }
                $ms = 0.0
                if ([double]::TryParse($cells[$frameAt], [Globalization.NumberStyles]::Float,
                        [Globalization.CultureInfo]::InvariantCulture, [ref]$ms) -and $ms -gt 0 -and
                    $entry.ms.Count -lt $MAX_FRAMES) {
                    $entry.ms.Add([Math]::Round($ms, 2))
                }
                $entry.mode = $cells[$columns['PresentMode']]
            }
        }
        if ([DateTime]::UtcNow -ge $next) {
            $next = [DateTime]::UtcNow.AddSeconds(1)
            $procs = foreach ($id in $frames.Keys) {
                $e = $frames[$id]
                if ($e.ms.Count) {
                    [ordered]@{ pid = [int]$id; name = $e.name; frames = $e.ms.Count; ms = $e.ms.ToArray(); mode = $e.mode }
                }
            }
            $frames = @{}
            Write-State 'running' $procs @()
            if (-not (Test-Wanted) -or $process.HasExited) { break }
        }
    }
    if ($process.HasExited -and $process.ExitCode) {
        $text = "$($errText.Result)".Trim()
        $errors += "PresentMon stopped (code $($process.ExitCode)): $($text.Substring(0, [Math]::Min(200, $text.Length)))"
    }
} catch {
    $errors += "$($_.Exception.Message)"
} finally {
    if ($process -and -not $process.HasExited) { $process.Kill(); [void]$process.WaitForExit(3000) }
    & logman.exe stop $SESSION -ets 2>&1 | Out-Null
    Write-State $(if ($errors) { 'error' } else { 'stopped' }) @() $errors
}
