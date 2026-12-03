# Starts Loopsmith in Docker on this PC and makes it reachable from other PCs on the local network.
#   Right-click > Run with PowerShell, or:  powershell -ExecutionPolicy Bypass -File start-loopsmith.ps1
# Needs Docker Desktop (WSL2 backend) running.

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

docker info *> $null
if ($LASTEXITCODE -ne 0) { Write-Host "Docker is not running. Start Docker Desktop and run this script again." -ForegroundColor Red; exit 1 }

# Allow other PCs on the private network (e.g. your laptop) to open the web UI on port 8090.
if (-not (Get-NetFirewallRule -DisplayName "Loopsmith 8090" -ErrorAction SilentlyContinue)) {
  try { New-NetFirewallRule -DisplayName "Loopsmith 8090" -Direction Inbound -Protocol TCP -LocalPort 8090 -Profile Private -Action Allow | Out-Null
        Write-Host "Firewall: port 8090 opened for private networks." }
  catch { Write-Warning "Could not add the firewall rule (run this script once as Administrator to allow access from other PCs)." }
}

docker compose pull loopsmith   # newest image from ghcr.io
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
docker compose up -d
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

$ip = (Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.PrefixOrigin -in "Dhcp","Manual" -and $_.IPAddress -notlike "169.*" } | Select-Object -First 1).IPAddress
Write-Host ""
Write-Host "Loopsmith is running:" -ForegroundColor Green
Write-Host "  on this PC:      http://localhost:8090"
if ($ip) { Write-Host "  from other PCs:  http://${ip}:8090" }
Start-Process "http://localhost:8090"
