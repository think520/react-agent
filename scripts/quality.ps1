$ErrorActionPreference = "Stop"

$repoRoot = Split-Path -Parent $PSScriptRoot
$venvPython = Join-Path $repoRoot ".venv\Scripts\python.exe"

if (Test-Path -LiteralPath $venvPython) {
    $python = $venvPython
} else {
    $pythonCommand = Get-Command python -ErrorAction SilentlyContinue
    if ($null -eq $pythonCommand) {
        throw "Python was not found. Create .venv or install Python on PATH."
    }
    $python = $pythonCommand.Source
}

function Invoke-Checked {
    param([Parameter(Mandatory = $true)][scriptblock]$Cmd)
    & $Cmd
    if ($LASTEXITCODE -ne 0) {
        exit $LASTEXITCODE
    }
}

Push-Location $repoRoot
try {
    Invoke-Checked { & $python -m ruff check . }
    Invoke-Checked { & $python scripts/check_architecture.py }
    Invoke-Checked { & $python scripts/check_context_budget.py }
    Invoke-Checked { & $python scripts/check_test_doubles.py }
    Invoke-Checked { & $python -m pytest -q }

    Push-Location (Join-Path $repoRoot "web\frontend")
    try {
        Invoke-Checked { npm run lint }
        Invoke-Checked { npx tsc --noEmit }
        Invoke-Checked { npm test -- --run }
        Invoke-Checked { npm run build }
    } finally {
        Pop-Location
    }
} finally {
    Pop-Location
}
