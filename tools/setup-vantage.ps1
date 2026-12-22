# One-time setup of Vantage's sensor reader. Run in an ADMIN PowerShell, in the Vantage folder:
#
#   powershell -ExecutionPolicy Bypass -File .\tools\setup-vantage.ps1
#   powershell -ExecutionPolicy Bypass -File .\tools\setup-vantage.ps1 -Remove
#
# (From an earlier monitor's setup, renamed. It never touches another program's task, folders or reader:
# everything here is named Vantage.)
#
# It copies the LibreHardwareMonitor library, sensor-reader.ps1, fps-reader.ps1 and the pinned PresentMon
# console exe (tools\presentmon\, checked against its SHA256 and Intel's signature first) to
# C:\Program Files\Vantage (only administrators can change them), makes C:\ProgramData\Vantage for the
# readings (everyone can read, only administrators write) and two scheduled tasks, "Vantage-Sensors" and
# "Vantage-FPS": your user only, on demand (no triggers), highest privileges, only while you are logged on.
# Vantage runs them while it is open (the FPS one only during a game); neither starts here.
#
# Step 11: it also copies power-helper.ps1 there, the one script Vantage runs elevated (with a Windows admin prompt)
# when you press Apply or Reset under Settings > Power & temperature caps; its outcome goes to ProgramData\Vantage.
#
# -Remove first puts back any cap Vantage set (the helper's reset-all, if it is there), then deletes both tasks and
# both folders, and stops the FPS trace session. LibreHardwareMonitor, PawnIO
# and the PresentMon download in tools\presentmon stay.
# Neither ever deletes or fills a folder that holds anything this script didn't put there.
# Run setup again after updating LibreHardwareMonitor, PawnIO or sensor-reader.ps1.
#Requires -RunAsAdministrator
param([switch]$Remove)

$env:PSModulePath = "$PSHOME\Modules;$env:ProgramFiles\WindowsPowerShell\Modules"
$ErrorActionPreference = 'Stop'

$TASK = 'Vantage-Sensors'
$FPS_TASK = 'Vantage-FPS'
$FPS_SESSION = 'VantageFPS'
# PresentMon, pinned: the console exe of GameTechDev/PresentMon release v2.6.1 (see README.md). The download
# is kept in tools\presentmon\ (never in git). Its path is $presentMonPath, never $presentMon: PowerShell
# variable names ignore case, so that would overwrite $PRESENTMON (this broke an earlier setup once).
$PRESENTMON = 'PresentMon-2.6.1-x64.exe'
$PRESENTMON_SHA256 = '809C339627136CB618B1C702A330045614D90BED42A9A4C74F0D817D8142845A'
$CODE = "$env:ProgramFiles\Vantage"
$DATA = "$env:ProgramData\Vantage"
$DLLS = 'System.Runtime.CompilerServices.Unsafe', 'System.Buffers', 'System.Numerics.Vectors', 'System.Memory',
    'BlackSharp.Core', 'HidSharp', 'RAMSPDToolkit-NDD', 'DiskInfoToolkit', 'LibreHardwareMonitorLib'
# what each folder may hold: only these, so another program's "Vantage" folder is never ours to empty
$CODE_FILES = @($DLLS | ForEach-Object { "$_.dll" }) + 'sensor-reader.ps1', 'fps-reader.ps1', $PRESENTMON, 'power-helper.ps1'
$DATA_FILES = 'sensors.json', 'sensors.json.tmp', 'fps.json', 'fps.json.tmp', 'power.json', 'power.json.tmp'

$ADMINS = New-Object Security.Principal.SecurityIdentifier 'S-1-5-32-544'
$SYSTEM = New-Object Security.Principal.SecurityIdentifier 'S-1-5-18'
$USERS = New-Object Security.Principal.SecurityIdentifier 'S-1-5-32-545'

# A folder made by someone else (or a link pointing elsewhere, or holding other files) is not ours.
function Test-Folder($path, $allowed) {
    if (-not (Test-Path -LiteralPath $path)) { return }
    $item = Get-Item -LiteralPath $path -Force
    $owner = (Get-Acl -LiteralPath $path).GetOwner([Security.Principal.SecurityIdentifier])
    if (-not $item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
        ($owner -ne $ADMINS -and $owner -ne $SYSTEM)) {
        throw "$path already exists and was not made by this script (owner or type is wrong). Nothing was changed."
    }
    $other = @(Get-ChildItem -LiteralPath $path -Force | Where-Object { $_.PSIsContainer -or $allowed -notcontains $_.Name })
    if ($other) {
        throw "$path holds files this script didn't put there ($(($other | Select-Object -First 3 -ExpandProperty Name) -join ', ')). Nothing was changed."
    }
}

# Administrators and SYSTEM full control, Users read only, nothing inherited from above.
function New-LockedFolder($path, $allowed) {
    Test-Folder $path $allowed
    $acl = New-Object Security.AccessControl.DirectorySecurity
    $acl.SetOwner($ADMINS)
    $acl.SetAccessRuleProtection($true, $false)
    foreach ($rule in @(@($ADMINS, 'FullControl'), @($SYSTEM, 'FullControl'), @($USERS, 'ReadAndExecute'))) {
        $acl.AddAccessRule((New-Object Security.AccessControl.FileSystemAccessRule(
                    $rule[0], $rule[1], 'ContainerInherit,ObjectInherit', 'None', 'Allow')))
    }
    if (-not (Test-Path -LiteralPath $path)) { [void][IO.Directory]::CreateDirectory($path, $acl) }
    Set-Acl -LiteralPath $path -AclObject $acl
}

# Ends Vantage's readers only: the tasks by their names, a reader process whose command line names a copy
# in $CODE exactly, a PresentMon running from $CODE, and Vantage's own trace session (other programs' readers
# run from other folders, under other names, and are never matched).
function Stop-Reader {
    foreach ($name in $TASK, $FPS_TASK) {
        if (Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue) { Stop-ScheduledTask -TaskName $name }
    }
    $mine = "*`"$CODE\sensor-reader.ps1`"*", "*`"$CODE\fps-reader.ps1`"*"
    Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" |
        Where-Object { $line = $_.CommandLine; $_.ProcessId -ne $PID -and ($mine | Where-Object { $line -like $_ }) } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Get-CimInstance Win32_Process -Filter "Name='$PRESENTMON'" |
        Where-Object { $_.ExecutablePath -eq "$CODE\$PRESENTMON" } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    & logman.exe stop $FPS_SESSION -ets 2>&1 | Out-Null  # nothing to stop is fine
    Start-Sleep -Seconds 1  # let them release the files
}

if ($Remove) {
    # check both folders first, so it either removes everything or changes nothing
    Test-Folder $CODE $CODE_FILES
    Test-Folder $DATA $DATA_FILES
    Stop-Reader
    $helper = "$CODE\power-helper.ps1"
    if (Test-Path -LiteralPath $helper) {
        # undo any cap first: the GPU limit to its default, the processor state to the values saved before Vantage's
        # first change (the saved values live in $DATA, which is deleted below)
        & $helper -Action reset-all
        try { "Power caps: $((Get-Content -LiteralPath "$DATA\power.json" -Raw -Encoding UTF8 | ConvertFrom-Json).last.message)" }
        catch { 'Power caps: the helper did not report back.' }
    }
    foreach ($name in $TASK, $FPS_TASK) {
        if (Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue) {
            Unregister-ScheduledTask -TaskName $name -Confirm:$false
            "Deleted the task $name."
        } else { "There was no task $name." }
    }
    foreach ($path in $CODE, $DATA) {
        if (Test-Path -LiteralPath $path) {
            Remove-Item -LiteralPath $path -Recurse -Force
            "Deleted $path."
        }
    }
    'Done. LibreHardwareMonitor and PawnIO are still installed.'
    return
}

$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$source = Get-ChildItem "$env:LOCALAPPDATA\Microsoft\WinGet\Packages" -Directory -Filter 'LibreHardwareMonitor.LibreHardwareMonitor_*' |
    Where-Object { Test-Path "$($_.FullName)\LibreHardwareMonitorLib.dll" } | Select-Object -First 1
if (-not $source) { throw "LibreHardwareMonitor not found under $env:LOCALAPPDATA\Microsoft\WinGet\Packages (winget install LibreHardwareMonitor.LibreHardwareMonitor)." }
if (-not (Get-Service -Name PawnIO -ErrorAction SilentlyContinue)) {
    throw 'PawnIO is not installed (the driver the library reads the CPU and board sensors through; winget install namazso.PawnIO).'
}
$reader = Join-Path $PSScriptRoot 'sensor-reader.ps1'
$fpsReader = Join-Path $PSScriptRoot 'fps-reader.ps1'
$powerHelper = Join-Path $PSScriptRoot 'power-helper.ps1'
# This script downloads nothing. The exe comes from https://github.com/GameTechDev/PresentMon/releases/tag/v2.6.1
$presentMonPath = Join-Path $PSScriptRoot "presentmon\$PRESENTMON"
if (-not (Test-Path -LiteralPath $presentMonPath)) {
    throw "Missing $presentMonPath. Download $PRESENTMON from GameTechDev/PresentMon release v2.6.1 on GitHub (see README.md) into that folder. Nothing was changed."
}
$hash = (Get-FileHash -LiteralPath $presentMonPath -Algorithm SHA256).Hash
if ($hash -ne $PRESENTMON_SHA256) { throw "$presentMonPath is not the pinned file (SHA256 $hash). Nothing was changed." }
$signature = Get-AuthenticodeSignature -LiteralPath $presentMonPath
if ($signature.Status -ne 'Valid' -or $signature.SignerCertificate.Subject -notlike 'CN=Intel Corporation,*') {
    throw "$presentMonPath is not signed by Intel ($($signature.Status)). Nothing was changed."
}
$files = @($DLLS | ForEach-Object { "$($source.FullName)\$_.dll" }) + $reader + $fpsReader + $presentMonPath + $powerHelper
$missing = @($files | Where-Object { -not (Test-Path -LiteralPath $_) })
if ($missing) { throw "Missing: $($missing -join ', ')" }

Test-Folder $CODE $CODE_FILES
Test-Folder $DATA $DATA_FILES
Stop-Reader
New-LockedFolder $CODE $CODE_FILES
New-LockedFolder $DATA $DATA_FILES
Copy-Item -LiteralPath $files -Destination $CODE -Force
Get-ChildItem -LiteralPath $CODE | Unblock-File
"Copied $($files.Count) files to $CODE."
"Made $DATA for the readings."

# conhost --headless: the console program gets no window, not even for a moment.
$system32 = [Environment]::SystemDirectory
$principal = New-ScheduledTaskPrincipal -UserId $identity.Name -LogonType Interactive -RunLevel Highest
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew
$service = New-Object -ComObject Schedule.Service
$service.Connect()
$tasks = @(@($TASK, 'sensor-reader.ps1', 'Vantage: reads temperatures and fans (read only). Started and stopped by Vantage.'),
    @($FPS_TASK, 'fps-reader.ps1', 'Vantage: frame rates of a running game from Windows events (PresentMon, read only). Started by Vantage; stops itself when the game ends or Vantage closes.'))
foreach ($t in $tasks) {
    $arguments = "--headless `"$system32\WindowsPowerShell\v1.0\powershell.exe`" -NoProfile -NonInteractive " +
        "-ExecutionPolicy Bypass -File `"$CODE\$($t[1])`""
    $action = New-ScheduledTaskAction -Execute "$system32\conhost.exe" -Argument $arguments -WorkingDirectory $CODE
    Register-ScheduledTask -TaskName $t[0] -Action $action -Principal $principal -Settings $settings `
        -Description $t[2] -Force | Out-Null
    # Without this only an elevated program may start the task. Your user may see, run and end it,
    # but not change it. (16 = don't add any other permission for the task's user.)
    $registered = $service.GetFolder('\').GetTask($t[0])  # not "$task": the same name as $TASK
    $registered.SetSecurityDescriptor("D:P(A;;FA;;;BA)(A;;FA;;;SY)(A;;GRGX;;;$($identity.User.Value))", 16)
    "Registered the task $($t[0]) for $($identity.Name) (on demand, highest privileges, no triggers)."
    "Task permissions: $($registered.GetSecurityDescriptor(4))"
}
"PresentMon: $PRESENTMON, SHA256 $hash, signed by Intel."
"Done. Nothing was started."
