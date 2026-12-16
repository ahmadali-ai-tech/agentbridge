# Installs or updates AgentBridge into ~/.gemini/config/plugins/agent-continuity
$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
$TargetDir = if ($env:CONTINUITY_INSTALL_DIR) { $env:CONTINUITY_INSTALL_DIR } else { Join-Path $env:USERPROFILE ".gemini\config\plugins\agent-continuity" }
$DataDir = if ($env:CONTINUITY_DATA_DIR) { $env:CONTINUITY_DATA_DIR } else { Join-Path $env:USERPROFILE ".gemini\antigravity\plugin_data\agent-continuity" }

New-Item -ItemType Directory -Force -Path $TargetDir | Out-Null

$IncludeItems = @(
    "plugin.json",
    "hooks.json",
    "mcp_config.json",
    "README.md",
    "assets",
    "rules",
    "skills",
    "src"
)

foreach ($item in $IncludeItems) {
    $srcPath = Join-Path $RepoRoot $item
    $dstPath = Join-Path $TargetDir $item
    if (Test-Path $srcPath) {
        if (Test-Path $srcPath -PathType Container) {
            if ($item -eq "src" -and (Test-Path $dstPath)) {
                Remove-Item -Recurse -Force $dstPath
            }
            New-Item -ItemType Directory -Force -Path $dstPath | Out-Null
            Copy-Item -Path (Join-Path $srcPath "*") -Destination $dstPath -Recurse -Force
        } else {
            Copy-Item -Force $srcPath $dstPath
        }
    }
}

# Remove __pycache__ directories and any stray local .continuity from installed plugin copy
# (never touching persistent PLUGIN_DATA under ~/.gemini/antigravity/plugin_data/agent-continuity)
Get-ChildItem -Path $TargetDir -Directory -Recurse -Filter "__pycache__" -ErrorAction SilentlyContinue |
    Remove-Item -Recurse -Force
$StrayLocal = Join-Path $TargetDir ".continuity"
if (Test-Path $StrayLocal) {
    Remove-Item -Recurse -Force $StrayLocal
}

# Locate Python >= 3.10 executable and pin it into installed mcp_config.json and hooks.json
$PythonExe = $null
foreach ($candidate in @("python", "python3", "py")) {
    $cmd = Get-Command $candidate -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($cmd -and $cmd.Source -and (Test-Path $cmd.Source)) {
        $verOk = & $cmd.Source -c "import sys; print(int(sys.version_info >= (3, 10)))" 2>$null
        if ($LASTEXITCODE -eq 0 -and ($verOk -as [string]).Trim() -eq "1") {
            $PythonExe = $cmd.Source
            if ($candidate -eq "py") {
                $resolved = (& $cmd.Source -3 -c "import sys; print(sys.executable)" 2>$null | Select-Object -First 1)
                if ($resolved -and (Test-Path $resolved.Trim())) { $PythonExe = $resolved.Trim() }
            }
            break
        }
    }
}
if (-not $PythonExe) {
    throw "Python 3.10+ is required on PATH to install AgentBridge."
}

$InstalledMcp = Join-Path $TargetDir "mcp_config.json"
if (Test-Path $InstalledMcp) {
    $McpObj = Get-Content -Raw -Encoding UTF8 $InstalledMcp | ConvertFrom-Json
    if ($McpObj.mcpServers -and $McpObj.mcpServers.continuity) {
        $McpObj.mcpServers.continuity.command = $PythonExe
        $McpJson = $McpObj | ConvertTo-Json -Depth 10
        [System.IO.File]::WriteAllText($InstalledMcp, $McpJson + "`n", (New-Object System.Text.UTF8Encoding($false)))
    }
}

$InstalledHooks = Join-Path $TargetDir "hooks.json"
if (Test-Path $InstalledHooks) {
    $QuotedPy = if ($PythonExe -match "\s") { "`"$PythonExe`"" } else { $PythonExe }
    $JsonEscapedPy = $QuotedPy.Replace('\', '\\').Replace('"', '\"')
    $HookRaw = Get-Content -Raw -Encoding UTF8 $InstalledHooks
    $HookUpdated = $HookRaw -replace '"command":\s*"python\s+src/hook_runner\.py\s+', "`"command`": `"$JsonEscapedPy src/hook_runner.py "
    [System.IO.File]::WriteAllText($InstalledHooks, $HookUpdated, (New-Object System.Text.UTF8Encoding($false)))
}

# Validate JSON configs and verify MCP stdio initialize + global sidebar entrypoint metadata
foreach ($cfg in @("plugin.json", "mcp_config.json", "hooks.json")) {
    $p = Join-Path $TargetDir $cfg
    $null = Get-Content -Raw -Encoding UTF8 $p | ConvertFrom-Json
}

$SmokePy = @"
import json, subprocess, sys
proc = subprocess.Popen(
    [sys.executable, sys.argv[1], "--data-dir", sys.argv[2], "--no-watcher"],
    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE
)
reqs = "\n".join([
    json.dumps({"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-03-26","capabilities":{}}}),
    json.dumps({"jsonrpc":"2.0","id":2,"method":"tools/list","params":{}}),
]) + "\n"
out, err = proc.communicate(reqs.encode("utf-8"), timeout=10)
if proc.returncode != 0:
    raise SystemExit(f"MCP smoke failed rc={proc.returncode}: {err.decode('utf-8', 'replace')}")
lines = [json.loads(line) for line in out.decode("utf-8").splitlines() if line.strip()]
tools = lines[1]["result"]["tools"]
dash = next(t for t in tools if t["name"] == "continuity_open_dashboard")
eps = dash["_meta"]["com.google.antigravity/ui"]["entrypoints"]
assert any(e.get("type") == "global" for e in eps), "Missing global sidebar entrypoint"
print("MCP stdio & sidebar entrypoint smoke OK")
"@
$SmokePy | & $PythonExe - (Join-Path $TargetDir "src\mcp_server.py") $DataDir
if ($LASTEXITCODE -ne 0) {
    throw "Installed AgentBridge MCP smoke test failed."
}

# Refresh live Antigravity MCP server if running inside Antigravity
if ($env:ANTIGRAVITY_LS_ADDRESS -and $env:ANTIGRAVITY_CSRF_TOKEN) {
    try {
        $RefreshUri = "http://$($env:ANTIGRAVITY_LS_ADDRESS)/exa.language_server_pb.LanguageServerService/RefreshMcpServers"
        $Body = '{"serverName":"agent-continuity_continuity"}'
        $null = Invoke-RestMethod -Uri $RefreshUri -Method Post -Headers @{ "x-codeium-csrf-token" = $env:ANTIGRAVITY_CSRF_TOKEN } -ContentType "application/json" -Body $Body -TimeoutSec 5
        Write-Host "Refreshed Antigravity MCP server: agent-continuity_continuity"
    } catch {
        Write-Warning "Could not refresh running MCP server via LS RPC: $_"
    }
}

Write-Host "Installed AgentBridge plugin to: $TargetDir (persistent data preserved at: $DataDir)"
