# Regenera os extras e os locks com hashes. Requer uv (https://docs.astral.sh/uv/).
# -ExcludeNewer funciona como quarentena de cadeia de suprimentos: avance a data de propósito.
param([string]$ExcludeNewer = "2026-11-12T00:00:00Z")
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot)

$python = ".\.venv\Scripts\python.exe"
# Usa o repositório de certificados do Windows (antivírus e proxies que inspecionam HTTPS).
$env:UV_SYSTEM_CERTS = "1"
& $python scripts\sync_extras.py
if ($LASTEXITCODE) { exit $LASTEXITCODE }

$tools = Get-ChildItem featherbox\tools -Directory |
    Where-Object { Test-Path (Join-Path $_.FullName "requirements.txt") } |
    ForEach-Object { "--extra", $_.Name }
$common = "--generate-hashes", "--python-version", "3.12", "--python-platform", "windows",
    "--exclude-newer", $ExcludeNewer, "--custom-compile-command", "scripts/lock.ps1",
    # Exceção à quarentena: o YouTube muda sempre e só versões recentes do yt-dlp funcionam.
    "--exclude-newer-package", "yt-dlp=2026-12-14T00:00:00Z",
    "--exclude-newer-package", "yt-dlp-ejs=2026-12-14T00:00:00Z",
    # Exceção pontual à quarentena: correções de segurança. Remova quando -ExcludeNewer passar delas.
    "--exclude-newer-package", "filelock=2026-11-23T00:00:00Z",
    "--exclude-newer-package", "pypdf=2026-11-27T00:00:00Z",
    # Dependência indireta: sem isto o uv manteria a versão que já está no arquivo travado.
    "--upgrade-package", "filelock==4.3.0"

uv pip compile pyproject.toml @tools @common -o requirements.txt --quiet
if ($LASTEXITCODE) { exit $LASTEXITCODE }
uv pip compile pyproject.toml --all-extras @common -o requirements-dev.txt --quiet
if ($LASTEXITCODE) { exit $LASTEXITCODE }
Write-Host "Locks gerados. Agora rode scripts\setup.ps1 e scripts\gerar_avisos.py."
