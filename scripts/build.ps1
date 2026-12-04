# Gera dist\Featherbox\Featherbox.exe, junta as licenças e roda o autoteste nele.
param([switch]$SkipSelfTest, [string]$Python = ".\.venv\Scripts\python.exe")
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot)
if (-not (Test-Path $Python)) { throw "Rode scripts\setup.ps1 primeiro." }
$python = (Resolve-Path $Python).Path

& $python scripts\baixar_vss.py
if ($LASTEXITCODE) { Write-Warning "vss não baixada: o executável usará só as funções nativas." }

# PATH mínimo durante a análise: o PyInstaller procura DLLs nele e levaria para o pacote as de
# outros programas instalados (outro OpenSSL, runtime do Java...).
$originalPath = $env:PATH
$basePython = & $python -c "import sys; print(sys.base_prefix)"
$env:PATH = @((Split-Path $python), $basePython, "$env:SystemRoot\System32", $env:SystemRoot) -join ";"
try {
    & $python -m PyInstaller packaging\featherbox.spec --noconfirm --clean --log-level WARN `
        --distpath dist --workpath build
    if ($LASTEXITCODE) { exit $LASTEXITCODE }
} finally {
    $env:PATH = $originalPath
}

# THIRD-PARTY-NOTICES e textos de licença acompanham o executável.
& $python scripts\gerar_avisos.py --pacote dist\Featherbox
if ($LASTEXITCODE) { exit $LASTEXITCODE }

if (-not $SkipSelfTest) {
    $output = Join-Path (Get-Location) "build\autoteste"
    if (Test-Path $output) { Remove-Item -Recurse -Force $output }
    $process = Start-Process -FilePath ".\dist\Featherbox\Featherbox.exe" `
        -ArgumentList "--autoteste", "`"$output`"" -PassThru
    if (-not $process.WaitForExit(600000)) {
        $process.Kill($true)
        throw "O autoteste do executável não terminou."
    }
    Get-Content (Join-Path $output "relatorio.json") -Encoding utf8
    if ($process.ExitCode) { throw "O autoteste do executável falhou." }
}
$size = (Get-ChildItem dist\Featherbox -Recurse -File | Measure-Object Length -Sum).Sum / 1MB
Write-Host ("Pronto: dist\Featherbox ({0:N0} MB)" -f $size)
