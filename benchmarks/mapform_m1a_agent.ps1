param(
    [Parameter(Mandatory)][string]$Workspace,
    [Parameter(Mandatory)][string]$Output,
    [Parameter(Mandatory)][string]$Python
)

$ErrorActionPreference = 'Stop'
$workspacePath = (Resolve-Path -LiteralPath $Workspace).Path
$pythonPath = (Resolve-Path -LiteralPath $Python).Path
$outputPath = New-Item -ItemType Directory -Path $Output
$outputPath = $outputPath.FullName
$m0 = Get-Content -Raw -LiteralPath (Join-Path $PSScriptRoot 'results/m0/2026-12-02-ae83397/agent.json') | ConvertFrom-Json
$model = $m0.model
$effort = $m0.reasoning_effort
$shim = New-Item -ItemType Directory -Path (Join-Path $outputPath 'bin')
'@"%IMB_M1A_PYTHON%" "%IMB_M1A_WORKSPACE%\scripts\cli.py" %*' |
    Set-Content -Encoding ascii -LiteralPath (Join-Path $shim.FullName 'interactive-map-builder.cmd')
$env:IMB_M1A_PYTHON = $pythonPath
$env:IMB_M1A_WORKSPACE = $workspacePath
$env:PATH = $shim.FullName + ';' + (Split-Path -Parent $pythonPath) + ';' + $env:PATH
$env:PYTHONIOENCODING = 'utf-8'
$env:IMB_DISABLE_AUTO_UPDATE = '1'

Push-Location -LiteralPath $workspacePath
try {
    $meta = [ordered]@{
        source_commit = (& git rev-parse HEAD)
        client = (& codex --version)
        model = $model
        reasoning_effort = $effort
        prompts = @($m0.prompts)
        trials = @()
    }
    $harness = Join-Path $PSScriptRoot 'mapform_m1a_agent.py'
    $sessionId = $null
    foreach ($phase in @('initial','followup')) {
        $log = Join-Path $outputPath "$phase.jsonl"
        $errLog = Join-Path $outputPath "$phase.stderr"
        $watch = [Diagnostics.Stopwatch]::StartNew()
        if ($phase -eq 'initial') {
            codex exec --json --sandbox workspace-write --model $model -c "model_reasoning_effort=$effort" $m0.prompts[0] 1> $log 2> $errLog
        } else {
            codex exec resume --json --model $model -c 'sandbox_mode="workspace-write"' -c "model_reasoning_effort=$effort" $sessionId $m0.prompts[1] 1> $log 2> $errLog
        }
        $status = $LASTEXITCODE
        $watch.Stop()
        $trial = [ordered]@{phase = $phase; seconds = $watch.Elapsed.TotalSeconds; exit = $status}
        & $pythonPath $harness check --workspace $workspacePath --output $outputPath --phase $phase
        $trial.independent_check_exit = $LASTEXITCODE
        $meta.trials += $trial
        $meta | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath (Join-Path $outputPath 'metadata.json') -Encoding utf8
        if ($status -ne 0) { break }
        $records = Get-Content -LiteralPath $log -Encoding utf8 | ForEach-Object { $_ | ConvertFrom-Json }
        $sessionId = ($records | Where-Object type -eq 'thread.started' | Select-Object -First 1).thread_id
        if (-not $sessionId) { break }
    }
    & $pythonPath $harness summarize --workspace $workspacePath --output $outputPath
    exit $LASTEXITCODE
} finally {
    Pop-Location
}
