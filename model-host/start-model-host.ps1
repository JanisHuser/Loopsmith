# Loopsmith model host for Windows. Edit the values below, then run:
#   powershell -ExecutionPolicy Bypass -File start-model-host.ps1
#
# Needs only Python 3.10+ (python.org or `winget install Python.Python.3.12`).
# llama.cpp itself is installed from the Loopsmith web UI (Models > Install llama.cpp).

$Token       = "CHANGE_ME"                          # same as MODEL_HOST_TOKEN in Loopsmith settings
$ModelsDir   = "D:\models"                          # where GGUF files are stored
$LlamaServer = ""                                   # leave empty: install llama.cpp from the web UI
$Autostart   = ""                                   # optional model id to start on boot, e.g. unsloth__gpt-oss-20b-GGUF/gpt-oss-20b-Q4_K_M.gguf

# Allow Loopsmith on the office PC to reach the host (8079) and llama-server (8080) on private networks only.
foreach ($p in 8079, 8080) {
  if (-not (Get-NetFirewallRule -DisplayName "Loopsmith $p" -ErrorAction SilentlyContinue)) {
    try { New-NetFirewallRule -DisplayName "Loopsmith $p" -Direction Inbound -Protocol TCP -LocalPort $p -Profile Private -Action Allow | Out-Null }
    catch { Write-Warning "Could not add firewall rule for port $p (run as Administrator once)." }
  }
}

$extra = @()
if ($LlamaServer) { $extra += @("--llama-server", $LlamaServer) }
if ($Autostart)   { $extra += @("--autostart", $Autostart) }
python "$PSScriptRoot\model_host.py" --token $Token --models-dir $ModelsDir --llama-dir "$PSScriptRoot\llama.cpp" @extra
