# Vantage's power & temperature caps helper (step 11). Vantage runs it ELEVATED (a Windows admin prompt) only when
# you press Apply or Reset in Settings > Power & temperature caps, one fixed action per run:
#
#   -Action gpu-limit -Value <W>   set the GPU power limit (nvidia-smi -pl), within the card's own min / max
#   -Action gpu-reset              set the GPU power limit back to the card's default (it also resets at reboot)
#   -Action cpu-max -Value <%>     set the Windows power plan's maximum processor state, plugged in and on battery
#                                  (99 turns off turbo); the old values are saved first, once
#   -Action cpu-reset              put the saved old values back exactly (the plan they were read from)
#   -Action reset-all              both resets
#
# The setup (tools\setup-vantage.ps1) copies it to C:\Program Files\Vantage, where only administrators can change
# it; Vantage only ever runs that copy. It checks every value itself (Vantage checks first too), applies it, reads it
# back and writes the outcome to C:\ProgramData\Vantage\power.json ("last", matched by -Id), next to the saved CPU
# values ("saved"). It changes nothing else: no clocks, fans, offsets or other settings, and no other power plan.
param(
    [ValidateSet('gpu-limit', 'gpu-reset', 'cpu-max', 'cpu-reset', 'reset-all')][string]$Action,
    [string]$Value = '',
    [ValidatePattern('^[0-9a-f]{0,32}$')][string]$Id = ''
)
$ErrorActionPreference = 'Stop'
if (-not $Action) { Write-Output 'Expected -Action.'; exit 2 }

$NVSMI = "$env:SystemRoot\System32\nvidia-smi.exe"
$POWERCFG = "$env:SystemRoot\System32\powercfg.exe"
$DATA = "$env:ProgramData\Vantage"
$STATE = Join-Path $DATA 'power.json'
$CPU_MIN = 50   # the lowest maximum processor state Vantage offers (%)
$SUB = 'SUB_PROCESSOR'
$MAXSTATE = 'PROCTHROTTLEMAX'

function Read-State {
    try { return (Get-Content -LiteralPath $STATE -Raw -Encoding UTF8 | ConvertFrom-Json) } catch { return $null }
}

function Write-State($saved, $last) {
    $tmp = "$STATE.tmp"
    [ordered]@{ saved = $saved; last = $last } | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $tmp -Encoding UTF8
    Move-Item -LiteralPath $tmp -Destination $STATE -Force
}

# ---- GPU: the card's own numbers, from nvidia-smi (W)
function Get-GpuLimits {
    $out = & $NVSMI --query-gpu=power.limit,power.default_limit,power.min_limit,power.max_limit --format=csv,noheader,nounits 2>&1
    if ($LASTEXITCODE -ne 0) { throw "nvidia-smi could not read the power limits ($(($out | Out-String).Trim()))." }
    $parts = @((@($out)[0] -split ',') | ForEach-Object { $_.Trim() })
    $n = @($parts | ForEach-Object { $x = 0.0; if ([double]::TryParse($_, [Globalization.NumberStyles]::Float, [Globalization.CultureInfo]::InvariantCulture, [ref]$x)) { $x } })
    if ($n.Count -ne 4) { throw "nvidia-smi gave power limits Vantage can't read ($((@($out)[0]) -replace '[^\w., ]', ''))." }
    return [ordered]@{ limit = $n[0]; default = $n[1]; min = $n[2]; max = $n[3] }
}

function Set-GpuLimit([double]$watts) {
    $before = Get-GpuLimits
    if ($watts -lt $before.min -or $watts -gt $before.max) {
        throw "$watts W is outside the card's range ($($before.min)-$($before.max) W). Nothing was changed."
    }
    $text = $watts.ToString('0.##', [Globalization.CultureInfo]::InvariantCulture)
    $out = & $NVSMI -i 0 -pl $text 2>&1
    if ($LASTEXITCODE -ne 0) { throw "nvidia-smi refused the power limit ($(($out | Out-String).Trim()))." }
    $after = Get-GpuLimits
    if ([math]::Abs($after.limit - $watts) -gt 1) { throw "The card reports $($after.limit) W after asking for $watts W." }
    return [ordered]@{ before = $before.limit; after = $after.limit; default = $after.default }
}

# ---- CPU: the active power plan's maximum processor state (%)
function Get-ActiveScheme {
    $out = (& $POWERCFG /getactivescheme 2>&1) | Out-String
    $m = [regex]::Match($out, '[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}')
    if ($LASTEXITCODE -ne 0 -or -not $m.Success) { throw 'Windows did not say which power plan is active.' }
    return $m.Value.ToLower()
}

function Get-MaxState($scheme) {
    # the last two hex numbers of the query are the plugged-in (AC) and battery (DC) values, in any Windows language
    $out = (& $POWERCFG /query $scheme $SUB $MAXSTATE 2>&1) | Out-String
    $hex = @([regex]::Matches($out, '0x([0-9a-fA-F]+)') | ForEach-Object { [Convert]::ToInt32($_.Groups[1].Value, 16) })
    if ($LASTEXITCODE -ne 0 -or $hex.Count -lt 2) { throw 'Windows did not give the maximum processor state.' }
    return [ordered]@{ ac = $hex[-2]; dc = $hex[-1] }
}

function Set-MaxState($scheme, [int]$ac, [int]$dc) {
    & $POWERCFG /setacvalueindex $scheme $SUB $MAXSTATE $ac | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Windows refused the plugged-in value.' }
    & $POWERCFG /setdcvalueindex $scheme $SUB $MAXSTATE $dc | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Windows refused the battery value.' }
    if ((Get-ActiveScheme) -eq $scheme) { & $POWERCFG /setactive $scheme | Out-Null }  # applies it now; never switches plans
    $now = Get-MaxState $scheme
    if ($now.ac -ne $ac -or $now.dc -ne $dc) { throw "Windows reports $($now.ac) / $($now.dc) % after asking for $ac / $dc %." }
    return $now
}

$current = Read-State
$saved = if ($current -and $current.saved -and $current.saved.scheme) { $current.saved } else { $null }
$last = [ordered]@{ id = $Id; action = $Action; value = $Value; ok = $false; message = ''; time = [DateTimeOffset]::Now.ToUnixTimeSeconds() }
$words = New-Object System.Collections.Generic.List[string]
$failed = 0

# each part on its own, so reset-all still puts the CPU back if the GPU part fails (and the other way round)
function Invoke-Part([scriptblock]$part) {
    try { & $part } catch { $script:failed++; $script:words.Add("$($_.Exception.Message)") }
}

if ($Action -eq 'gpu-limit') {
    Invoke-Part {
        $w = 0.0
        if (-not [double]::TryParse($Value, [Globalization.NumberStyles]::Float, [Globalization.CultureInfo]::InvariantCulture, [ref]$w)) {
            throw 'Expected a number of watts. Nothing was changed.'
        }
        $r = Set-GpuLimit $w
        $last.gpu = $r
        $words.Add("GPU power limit set to $($r.after) W (was $($r.before) W).")
    }
}
if ($Action -eq 'gpu-reset' -or $Action -eq 'reset-all') {
    Invoke-Part {
        $limits = Get-GpuLimits
        $r = Set-GpuLimit $limits.default
        $last.gpu = $r
        $words.Add("GPU power limit back to its default, $($r.after) W.")
    }
}
if ($Action -eq 'cpu-max') {
    Invoke-Part {
        $p = 0
        if (-not [int]::TryParse($Value, [ref]$p) -or $p -lt $CPU_MIN -or $p -gt 100) {
            throw "Expected $CPU_MIN-100 %. Nothing was changed."
        }
        $scheme = Get-ActiveScheme
        $before = Get-MaxState $scheme
        if (-not $script:saved) {  # the values before Vantage's first change, kept until a reset puts them back
            $script:saved = [ordered]@{ scheme = $scheme; ac = $before.ac; dc = $before.dc }
            Write-State $script:saved $last
        } elseif ($script:saved.scheme -ne $scheme) {
            throw 'Another power plan is active than the one Vantage changed. Reset first. Nothing was changed.'
        }
        $now = Set-MaxState $scheme $p $p
        $last.cpu = [ordered]@{ before = $before; after = $now }
        $words.Add("Maximum processor state set to $p % (was $($before.ac) % plugged in, $($before.dc) % on battery).")
    }
}
if ($Action -eq 'cpu-reset' -or $Action -eq 'reset-all') {
    Invoke-Part {
        if ($script:saved) {
            $now = Set-MaxState $script:saved.scheme ([int]$script:saved.ac) ([int]$script:saved.dc)
            $last.cpu = [ordered]@{ after = $now }
            $words.Add("Maximum processor state back to $($now.ac) % plugged in, $($now.dc) % on battery.")
            $script:saved = $null
        } else {
            $words.Add('Maximum processor state: Vantage had not changed it, so it was left as it is.')
        }
    }
}
$last.ok = ($failed -eq 0)
$last.message = ($words -join ' ')
Write-State $saved $last
if ($failed) { exit 1 }
exit 0
