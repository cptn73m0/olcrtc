# VK Teams (myteam) olcrtc server watchdog.
# Runs from Task Scheduler: at logon and every 2 minutes.
# Starts the server if it is not running; restarts it if /stats says the link is
# down (or stuck connecting for over 120 s) or the stats endpoint does not answer.
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$exe = Join-Path $root 'olcrtc-vkteams.exe'
$cfg = Join-Path $root 'server-vp8-bare.yaml'
$log = Join-Path $root 'watchdog.log'
$errLog = Join-Path $root 'server-live.err.log'
$outLog = Join-Path $root 'server-live.out.log'

function Write-Wlog([string]$msg) {
    try {
        Add-Content -Path $log -Value ("{0} {1}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $msg) -Encoding UTF8
    } catch { }
}

function Start-VkServer([string]$why) {
    Write-Wlog "starting server ($why)"
    Start-Process -FilePath $exe -ArgumentList $cfg -WorkingDirectory $root -WindowStyle Hidden `
        -RedirectStandardOutput $outLog -RedirectStandardError $errLog
}

try {
    $procs = @(Get-CimInstance Win32_Process -Filter "Name='olcrtc-vkteams.exe'" |
        Where-Object { $_.CommandLine -like '*server-vp8-bare.yaml*' })

    if ($procs.Count -eq 0) {
        Start-VkServer 'not running'
        exit 0
    }

    $state = 'noanswer'
    try {
        $j = Invoke-RestMethod -Uri 'http://127.0.0.1:9464/stats' -TimeoutSec 3
        $state = [string]$j.link
    } catch { }

    if ($state -eq 'up') { exit 0 }

    $age = 9999
    $p = Get-Process -Id $procs[0].ProcessId -ErrorAction SilentlyContinue
    if ($p) {
        try { $age = ((Get-Date) - $p.StartTime).TotalSeconds } catch { }
    }
    # The first join takes a few seconds: give a fresh process 120 s.
    if ($state -eq 'connecting' -and $age -lt 120) { exit 0 }

    Write-Wlog ("unhealthy: state={0} age={1}s -> restart" -f $state, [int]$age)
    $procs | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Start-Sleep -Seconds 2
    Start-VkServer 'watchdog restart'
} catch {
    Write-Wlog ("watchdog error: {0}" -f $_.Exception.Message)
    exit 1
}
