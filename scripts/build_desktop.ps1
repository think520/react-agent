<#
.SYNOPSIS
    End-to-end Windows desktop packaging pipeline for Bobodan (W5-RC-01).
.DESCRIPTION
    Windows PowerShell 5.1 compatible orchestration script:
      1. Build React frontend (web/frontend/dist)
      2. Build PyInstaller onedir sidecar (dist/bobodan-server/bobodan-server.exe)
      3. Run headless packaging gate: bobodan-server.exe --self-test
      4. Bundle Electron preload (preload.bundle.cjs) & main (main.cjs)
      5. Package NSIS installer via electron-builder (build/electron-builder.yml)
      6. Generate dist-desktop\SHA256SUMS.txt
#>
[CmdletBinding()]
param(
    [switch]$SkipFrontend,
    [switch]$SkipPyInstaller,
    [switch]$SkipElectronBuilder
)

$ErrorActionPreference = "Stop"

$repoRoot = Split-Path -Parent $PSScriptRoot
$venvPython = Join-Path $repoRoot ".venv\Scripts\python.exe"
if (Test-Path -LiteralPath $venvPython) {
    $python = $venvPython
} else {
    $pyCmd = Get-Command python -ErrorAction SilentlyContinue
    if ($null -eq $pyCmd) {
        throw "Python was not found. Create .venv or install Python on PATH."
    }
    $python = $pyCmd.Source
}

function Invoke-Checked {
    param(
        [Parameter(Mandatory = $true)][string]$Label,
        [Parameter(Mandatory = $true)][scriptblock]$Action
    )
    Write-Host "==> $Label" -ForegroundColor Cyan
    & $Action
    if ($LASTEXITCODE -ne 0) {
        throw "$Label failed with exit code $LASTEXITCODE."
    }
}

Push-Location $repoRoot
try {
    # Step 1: Build React frontend
    if (-not $SkipFrontend) {
        Push-Location (Join-Path $repoRoot "web\frontend")
        try {
            Invoke-Checked "Frontend build (npm run build)" { npm run build }
        } finally {
            Pop-Location
        }
        $distIndex = Join-Path $repoRoot "web\frontend\dist\index.html"
        if (-not (Test-Path -LiteralPath $distIndex)) {
            throw "Frontend build succeeded but $distIndex is missing."
        }
    }

    # Step 2: Build PyInstaller onedir backend
    $sidecarExe = Join-Path $repoRoot "dist\bobodan-server\bobodan-server.exe"
    if (-not $SkipPyInstaller) {
        Invoke-Checked "PyInstaller onedir build (build/bobodan.spec)" {
            & $python -m PyInstaller --clean --noconfirm (Join-Path $repoRoot "build\bobodan.spec")
        }
        if (-not (Test-Path -LiteralPath $sidecarExe)) {
            throw "PyInstaller build did not produce $sidecarExe."
        }

        # Step 3: Mandatory --self-test headless sandbox packaging gate
        Write-Host "==> Running packaging gate: bobodan-server.exe --self-test" -ForegroundColor Cyan
        $selfTestOutput = & $sidecarExe --self-test
        if ($LASTEXITCODE -ne 0) {
            Write-Host $selfTestOutput
            throw "Sidecar --self-test exited with code $LASTEXITCODE."
        }
        $selfTestJson = ($selfTestOutput -join "`n") | ConvertFrom-Json
        if (-not $selfTestJson.ok) {
            Write-Host ($selfTestOutput -join "`n")
            throw "Sidecar --self-test reported ok=false."
        }
        Write-Host "    --self-test gate PASSED (frozen=$($selfTestJson.frozen))" -ForegroundColor Green
    }

    # Step 4: Build Electron preload.bundle.cjs and main.cjs
    Push-Location (Join-Path $repoRoot "desktop")
    try {
        Invoke-Checked "Desktop unit tests" { npm test }
        Invoke-Checked "Desktop preload & main build" { npm run build }
    } finally {
        Pop-Location
    }

    # Step 5: Package Windows NSIS installer via electron-builder
    if (-not $SkipElectronBuilder) {
        Push-Location (Join-Path $repoRoot "desktop")
        try {
            Invoke-Checked "Electron-Builder NSIS installer" {
                npx electron-builder --win nsis --config (Join-Path $repoRoot "build\electron-builder.yml")
            }
        } finally {
            Pop-Location
        }

        # Step 6: Generate SHA256SUMS.txt for installer artifacts
        $outDir = Join-Path $repoRoot "dist-desktop"
        if (Test-Path -LiteralPath $outDir) {
            $artifacts = Get-ChildItem -LiteralPath $outDir -File | Where-Object {
                $_.Extension -in @(".exe", ".blockmap", ".zip")
            } | Sort-Object Name
            $checksumLines = foreach ($item in $artifacts) {
                $hash = (Get-FileHash -LiteralPath $item.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
                "$hash  $($item.Name)"
            }
            $sumsPath = Join-Path $outDir "SHA256SUMS.txt"
            [System.IO.File]::WriteAllLines($sumsPath, $checksumLines, [System.Text.UTF8Encoding]::new($false))
            Write-Host "==> Wrote checksums to $sumsPath" -ForegroundColor Green
        }
    }
} finally {
    Pop-Location
}
