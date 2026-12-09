# Lance l'interface « Marchés en direct » (crée l'environnement au premier lancement).
param(
    [int]$Port = 8000,
    [double]$Poll = 30
)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$py = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) {
    Write-Host "Création de l'environnement Python..."
    python -m venv .venv
    & $py -m pip install --quiet --upgrade pip
    & $py -m pip install --quiet -r requirements.txt
}

& $py -m stockpred serve --port $Port --poll $Poll --open
