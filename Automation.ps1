#Requires -Version 5.1
[CmdletBinding(DefaultParameterSetName = 'Run')]
param(
    [Parameter(ParameterSetName = 'Run')][switch]$Run,
    [Parameter(ParameterSetName = 'Configure', Mandatory)][switch]$Configure,
    [Parameter(ParameterSetName = 'Enable', Mandatory)][switch]$Enable,
    [Parameter(ParameterSetName = 'Disable', Mandatory)][switch]$Disable
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
if ([Environment]::OSVersion.Platform -ne [PlatformID]::Win32NT) {
    throw 'Use Windows PowerShell on the PC where this account will run Edge Desk.'
}
$privateFolder = Join-Path $PSScriptRoot 'local'
$configFile = Join-Path $privateFolder 'private.xml'
$sources = @('public', 'monetry', 'kite')
$fields = [ordered]@{
    telegram = @('TG_TOKEN', 'TG_CHAT')
    whatsapp = @('TW_SID', 'TW_TOKEN', 'WA_FROM', 'WA_TO', 'WA_TEMPLATE')
}

function Get-EdgeFields([string]$Channel, [bool]$Scheduled, [bool]$KiteAlert) {
    foreach ($field in $fields[$Channel]) {
        if ($field -eq 'WA_TEMPLATE' -and -not ($Scheduled -or $KiteAlert)) { continue }
        $field
    }
}

function Test-EdgeField([string]$Field, [Security.SecureString]$Secret) {
    if (-not $Secret -or $Secret.Length -eq 0) { return $false }
    $text = [Net.NetworkCredential]::new('', $Secret).Password
    switch ($Field) {
        'TG_CHAT' { return $text -cmatch '^[1-9][0-9]{0,18}$' }
        'WA_FROM' { return $text -cmatch '^\+[1-9][0-9]{5,14}$' }
        'WA_TO' { return $text -cmatch '^\+[1-9][0-9]{5,14}$' }
        'WA_TEMPLATE' { return $text -cmatch '^HX[0-9a-fA-F]{32}$' }
        'TW_SID' { return $text -cmatch '^AC[0-9a-fA-F]{32}$' }
        default { return $text -notmatch '\s' }
    }
}

function Set-EdgePreferences {
    Write-Host 'Edge Desk personal setup'
    Write-Host 'This replaces the saved settings, including any previous destinations.'
    Write-Host '1. Public (recommended for NSE bots, no login)    2. Monetry    3. Kite CLI'
    $choice = (Read-Host 'Data source [1]').Trim()
    if (-not $choice) { $choice = '1' }
    if ($choice -notin @('1', '2', '3')) { throw 'Choose 1, 2 or 3.' }
    $source = $sources[([int]$choice - 1)]
    $secrets = @{}
    $bots = @()
    $updates = @()
    $notify = @()
    if ($source -eq 'kite') {
        Write-Host 'Run kite auth login separately. Never enter broker credentials here.'
    }
    Write-Host 'Use only your private chats. Enabling a channel permits sending messages when the server runs.'
    Write-Host 'NSE updates use delayed data at 09:35, 12:30 and 15:20 IST, plus an end-of-day research scan at 18:15.'
    foreach ($channel in $fields.Keys) {
        if ($channel -eq 'telegram') {
            Write-Host 'Use a dedicated Telegram bot without another poller or webhook. TG_CHAT is your numeric private chat ID.'
        } else {
            Write-Host 'WhatsApp uses Twilio message logs. Charges and provider restrictions may apply.'
            Write-Host 'Enter WA_FROM (Twilio sender) and WA_TO (your phone) with +countrycode and no whatsapp prefix.'
        }
        $bot = (Read-Host "Enable private NSE questions and replies on ${channel}? Type YES [no]").Trim() -eq 'YES'
        $scheduled = $false
        $kiteAlert = $false
        if ($bot) {
            $bots += $channel
            $scheduled = (Read-Host "Also send scheduled NSE updates and research calls on ${channel}? Type YES [no]").Trim() -eq 'YES'
            if ($scheduled) { $updates += $channel }
        }
        if ($source -eq 'kite') {
            $kiteAlert = (Read-Host "Enable separate intraday Kite alerts on ${channel}? Type YES [no]").Trim() -eq 'YES'
            if ($kiteAlert) { $notify += $channel }
        }
        if (-not ($bot -or $kiteAlert)) { continue }
        if ($channel -eq 'whatsapp' -and ($scheduled -or $kiteAlert)) {
            Write-Host 'Automatic WhatsApp messages require an approved HX template with one text variable {{1}}.'
        }
        foreach ($field in (Get-EdgeFields $channel $scheduled $kiteAlert)) {
            do {
                $value = Read-Host "Enter $field (hidden)" -AsSecureString
                if (-not $value -or $value.Length -eq 0) { throw "Missing $field. Preferences unchanged." }
                $valid = Test-EdgeField $field $value
                if (-not $valid) { Write-Warning "Invalid format for $field. See docs/automation.md, or press Ctrl+C to cancel." }
            } until ($valid)
            $secrets[$field] = $value
        }
        if ($channel -eq 'whatsapp') {
            if ([Net.NetworkCredential]::new('', $secrets.WA_FROM).Password -eq [Net.NetworkCredential]::new('', $secrets.WA_TO).Password) {
                throw 'Use distinct WhatsApp sender and recipient numbers. Preferences unchanged.'
            }
        }
    }
    $withMonetry = (Read-Host 'Start an already installed Monetry with Edge Desk? Type YES [no]') -eq 'YES'
    [void][IO.Directory]::CreateDirectory($privateFolder)
    # SecureString values in Windows CLIXML use the current user's DPAPI key.
    $prefs = @{ Version = 2; Source = $source; Secrets = $secrets; Monetry = $withMonetry
                Bots = $bots; Updates = $updates; Notify = $notify }
    $temp = Join-Path $privateFolder ([IO.Path]::GetRandomFileName())
    try {
        Export-Clixml -LiteralPath $temp -InputObject $prefs -Depth 5
        Move-Item -LiteralPath $temp -Destination $configFile -Force
    } finally {
        if ([IO.File]::Exists($temp)) { [IO.File]::Delete($temp) }
    }
    Write-Host "Saved settings for $source. Restart the server to apply."
}

function Get-EdgePreferences {
    if (-not (Test-Path -LiteralPath $configFile -PathType Leaf)) {
        return @{ Version = 2; Source = 'public'; Secrets = @{}; Bots = @(); Updates = @(); Notify = @() }
    }
    try {
        $prefs = Import-Clixml -LiteralPath $configFile
        if ($prefs.Version -notin @(1, 2) -or $prefs.Source -isnot [string] -or
            $prefs.Source -cnotin $sources -or $prefs.Secrets -isnot [hashtable]) {
            throw 'Invalid settings.'
        }
        if ($prefs.Version -eq 1) {
            # Older versions explicitly configured outbound Kite alerts only.
            $prefs.Bots = @()
            $prefs.Updates = @()
            $prefs.Notify = @()
            foreach ($channel in $fields.Keys) {
                if ($prefs.Source -eq 'kite' -and $prefs.Secrets.ContainsKey($fields[$channel][0])) {
                    $prefs.Notify += $channel
                }
            }
        }
        foreach ($channel in $prefs.Updates) {
            if ($channel -cnotin $prefs.Bots) { throw 'Scheduled updates require a bot.' }
        }
        if ($prefs.Notify.Count -and $prefs.Source -ne 'kite') { throw 'Kite alerts require Kite.' }
        return $prefs
    } catch {
        throw 'Cannot load private settings for this Windows account. Reconfigure locally.'
    }
}

function New-EdgeLaunch([hashtable]$Prefs) {
    $python = Get-Command -Name python.exe -CommandType Application | Select-Object -First 1
    $launch = [Diagnostics.ProcessStartInfo]::new()
    $launch.FileName = $python.Source
    $launch.WorkingDirectory = $PSScriptRoot
    $launch.UseShellExecute = $false
    $launch.Arguments = "-B terminal.py --source $($Prefs.Source)"
    foreach ($channel in $fields.Keys) {
        foreach ($key in $fields[$channel]) { $launch.EnvironmentVariables.Remove($key) }
        $kiteAlert = $channel -cin $Prefs.Notify
        $scheduled = $channel -cin $Prefs.Updates
        if (-not ($kiteAlert -or $channel -cin $Prefs.Bots)) { continue }
        foreach ($key in (Get-EdgeFields $channel $scheduled $kiteAlert)) {
            $secret = $Prefs.Secrets[$key]
            if ($secret -isnot [Security.SecureString] -or $secret.Length -eq 0) {
                throw "Incomplete $channel settings. Reconfigure locally."
            }
            $launch.EnvironmentVariables[$key] = [Net.NetworkCredential]::new('', $secret).Password
        }
    }
    foreach ($flag in @('bots', 'updates', 'notify')) {
        $selected = @($fields.Keys | Where-Object { $_ -cin $Prefs[$flag] })
        if ($selected.Count) { $launch.Arguments += " --$flag " + ($selected -join ' ') }
    }
    return $launch
}

function Start-EdgeTerminal {
    $prefs = Get-EdgePreferences
    if ($prefs.ContainsKey('Monetry') -and $prefs.Monetry -eq $true) {
        $connected = $false
        try {
            $state = Invoke-RestMethod 'http://127.0.0.1:8810/api/rt/status' -TimeoutSec 3
            $connected = $true
        } catch { $connected = $false }
        if (-not $connected) {
            $repo = Join-Path $privateFolder 'monetry'
            if (-not (Test-Path -LiteralPath (Join-Path $repo 'app.py'))) {
                $repo = Join-Path $PSScriptRoot '..\..\work\monetry'
            }
            $venv = Join-Path $repo '.venv\Scripts\python.exe'
            if ((Test-Path -LiteralPath $venv) -and (Test-Path -LiteralPath (Join-Path $repo 'app.py'))) {
                $rev = git -C $repo rev-parse HEAD
                if ($rev -eq '814f7f20ec8e86ccd29beec486413cad76f1bcdc') {
                    Start-Process -FilePath $venv -ArgumentList '-u','app.py' -WorkingDirectory $repo -WindowStyle Hidden
                } else { Write-Warning 'Unrecognized Monetry version. Start Monetry manually.' }
            } else { Write-Warning 'First install Monetry with Monetry.cmd.' }
        }
    }
    if (-not (Test-Path -LiteralPath (Join-Path $PSScriptRoot 'terminal.py') -PathType Leaf)) {
        throw 'Missing terminal.py. Extract the complete application first.'
    }
    $launch = New-EdgeLaunch $prefs
    $child = [Diagnostics.Process]::Start($launch)
    try {
        foreach ($keys in $fields.Values) {
            foreach ($key in $keys) { $launch.EnvironmentVariables.Remove($key) }
        }
        $child.WaitForExit()
        return $child.ExitCode
    } finally {
        $child.Dispose()
    }
}

function Set-EdgeStartup([bool]$Install) {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $taskName = "EdgeDesk-$($identity.User.Value)"
    $exe = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
    $arguments = '-NoProfile -NonInteractive -WindowStyle Hidden -File "' + $PSCommandPath + '" -Run'
    $existing = Get-ScheduledTask -TaskName $taskName -TaskPath '\' -ErrorAction SilentlyContinue
    if ($existing) {
        $actions = @($existing.Actions)
        if ($actions.Count -ne 1 -or $actions[0].Execute -ne $exe -or $actions[0].Arguments -ne $arguments) {
            throw 'A different task uses this name. Inspect it in Task Scheduler before changing startup.'
        }
    }
    if (-not $Install) {
        if ($existing) {
            if ($existing.State -eq 'Running') { Stop-ScheduledTask -TaskName $taskName -TaskPath '\' }
            Unregister-ScheduledTask -TaskName $taskName -TaskPath '\' -Confirm:$false
        }
        Write-Host 'Edge Desk sign-in task removed. Preferences retained.'
        return
    }
    if ($existing) {
        Enable-ScheduledTask -TaskName $taskName -TaskPath '\' | Out-Null
        Write-Host 'Sign-in task enabled.'
        return
    }
    $action = New-ScheduledTaskAction -Execute $exe -Argument $arguments -WorkingDirectory $PSScriptRoot
    $trigger = New-ScheduledTaskTrigger -AtLogOn -User $identity.Name
    $principal = New-ScheduledTaskPrincipal -UserId $identity.Name -LogonType Interactive -RunLevel Limited
    $settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero) `
        -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable
    Register-ScheduledTask -TaskName $taskName -TaskPath '\' -Action $action -Trigger $trigger `
        -Principal $principal -Settings $settings -Description 'Start personal Edge Desk at Windows sign-in.' | Out-Null
    Write-Host 'Registered for your next sign-in. No Windows password is stored.'
}

switch ($PSCmdlet.ParameterSetName) {
    'Configure' { Set-EdgePreferences }
    'Enable' { Set-EdgeStartup $true }
    'Disable' { Set-EdgeStartup $false }
    'Run' { exit (Start-EdgeTerminal) }
}
