# Cria o venv do projeto e instala as dependências travadas (com verificação de hash).
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot)

$python = ".\.venv\Scripts\python.exe"
$hasUv = [bool](Get-Command uv -ErrorAction SilentlyContinue)
# Usa o repositório de certificados do Windows (o pip recente já faz isso sozinho).
$env:UV_SYSTEM_CERTS = "1"
if (-not (Test-Path $python)) {
    if ($hasUv) { uv venv .venv --python 3.12 } else { py -3.12 -m venv .venv }
    if ($LASTEXITCODE) { exit $LASTEXITCODE }
}
if ($hasUv) {
    uv pip install --python $python --require-hashes -r requirements-dev.txt
} else {
    & $python -m pip install --require-hashes -r requirements-dev.txt
}
if ($LASTEXITCODE) { exit $LASTEXITCODE }
Write-Host "Pronto. Rode com: .\.venv\Scripts\python.exe -m featherbox"
