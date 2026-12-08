param(
    [string]$Box,
    [string]$IdentityFile,
    [int]$LocalPort = 12808
)
$ErrorActionPreference = 'Stop'
$logFile = Join-Path $PSScriptRoot 'webui-tunnel.log'

# Windows PowerShell 5.1 exposes Arguments as one command line.
function Quote-NativeArgument([string]$Value) {
    '"' + (($Value -replace '(\\*)"', '$1$1\"') -replace '(\\+)$', '$1$1') + '"'
}

$ssh = New-Object System.Diagnostics.ProcessStartInfo
$ssh.FileName = Join-Path $env:WINDIR 'System32\OpenSSH\ssh.exe'
$ssh.UseShellExecute = $false
$ssh.CreateNoWindow = $true
$ssh.RedirectStandardInput = $true
$ssh.RedirectStandardError = $true
$ssh.Arguments = (@(
    '-N', '-T', '-o', 'BatchMode=yes', '-o', 'ExitOnForwardFailure=yes', '-o', 'ConnectTimeout=10',
    '-o', 'ServerAliveInterval=15', '-o', 'ServerAliveCountMax=3', '-i', $IdentityFile,
    '-L', "127.0.0.1:${LocalPort}:127.0.0.1:26808", $Box
) | ForEach-Object { Quote-NativeArgument $_ }) -join ' '

while ($true) {
    if ((Test-Path $logFile) -and (Get-Item $logFile).Length -gt 1048576) {
        Move-Item -LiteralPath $logFile -Destination "$logFile.old" -Force
    }
    "$(Get-Date -Format o) Connecting to $Box" | Out-File $logFile -Append
    try {
        $child = [System.Diagnostics.Process]::Start($ssh)
        try {
            $child.StandardInput.Close()
            while ($null -ne ($line = $child.StandardError.ReadLine())) {
                $line | Out-File -LiteralPath $logFile -Append
            }
            $child.WaitForExit()
        } finally {
            $child.Dispose()
        }
    } catch {
        "$(Get-Date -Format o) SSH disconnected; retrying in 5 seconds." | Out-File $logFile -Append
    }
    Start-Sleep -Seconds 5
}
