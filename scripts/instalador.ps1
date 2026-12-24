# Gera o Featherbox-Setup.exe a partir da pasta pronta (scripts\build.ps1).
#
#   scripts\instalador.ps1 -Pacote dist\Featherbox -Saida dist
#
# A última linha da saída é um JSON com o tamanho, o tamanho instalado e o SHA-256.
# -Teste <id> gera um instalador à parte, que só aceita uma pasta escolhida com /D= e usa outro
# registro e outros atalhos; -Versao e -TamanhoKB só valem com ele.
param(
    [Parameter(Mandatory)][string]$Pacote,
    [Parameter(Mandatory)][string]$Saida,
    [ValidatePattern("^[A-Za-z0-9-]*$")][string]$Teste = "",
    [string]$Versao = "",
    [long]$TamanhoKB = 0,
    [string]$Nsis = "build\nsis"
)
$ErrorActionPreference = "Stop"

# Sem Get-FileHash: aberto de dentro do PowerShell 7, o 5.1 herda os módulos dele e não a encontra.
function Get-Sha256([string]$path) {
    $stream = [System.IO.File]::OpenRead($path)
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try { -join ($sha.ComputeHash($stream) | ForEach-Object { $_.ToString("x2") }) }
    finally { $sha.Dispose(); $stream.Dispose() }
}
$ProgressPreference = "SilentlyContinue"
Set-Location (Split-Path $PSScriptRoot)

$url = "https://github.com/tauri-apps/binary-releases/releases/download/nsis-3.13/nsis-3.13.zip"
$sha256 = "ba63dffc4410ee89193e1cb5a41989991bd77c61068da17e3156d136b7b0b3d8"

if (($Versao -or $TamanhoKB) -and -not $Teste) { throw "-Versao e -TamanhoKB exigem -Teste." }
if (-not (Test-Path -LiteralPath "$Pacote\Featherbox.exe" -PathType Leaf)) {
    throw "Falta Featherbox.exe em $Pacote. Rode scripts\build.ps1 primeiro."
}
$package = (Resolve-Path -LiteralPath $Pacote).ProviderPath
$files = @(Get-ChildItem -LiteralPath $package -Recurse -File -Force)
if ($files | Where-Object Name -eq ".env") { throw "Há um .env no pacote: ele tem chaves e não pode ir." }

function Get-Version([string]$file, [string]$pattern) {
    $found = [regex]::Match([IO.File]::ReadAllText((Resolve-Path $file).ProviderPath), $pattern)
    if (-not $found.Success) { throw "Versão não encontrada em $file." }
    $found.Groups[1].Value
}
$version = Get-Version "featherbox\__init__.py" '(?m)^__version__ = "([^"]+)"'
if ($version -ne (Get-Version "pyproject.toml" '(?m)^version = "([^"]+)"')) {
    throw "featherbox\__init__.py e pyproject.toml dizem versões diferentes."
}
if ($Versao) { $version = $Versao }
if ($version -notmatch '^\d{1,4}\.\d{1,4}\.\d{1,4}$') { throw "Versão fora do formato 1.2.3: $version" }

# O NSIS só é extraído depois de conferido, e sempre de novo: a pasta extraida pode ter mudado.
New-Item -ItemType Directory -Force $Nsis | Out-Null
$tools = (Resolve-Path -LiteralPath $Nsis).ProviderPath
$zip = Join-Path $tools "nsis-3.13.zip"
if (-not (Test-Path -LiteralPath $zip)) {
    & "$env:SystemRoot\System32\curl.exe" --silent --show-error --fail --location --max-redirs 5 `
        --proto "=https" --proto-redir "=https" --max-filesize 20000000 --output "$zip.parcial" $url
    if ($LASTEXITCODE) { throw "O NSIS não foi baixado." }
    Move-Item -LiteralPath "$zip.parcial" $zip
}
if ((Get-Sha256 $zip) -ne $sha256) {
    throw "O NSIS em $zip não é o esperado (SHA-256 diferente). Nada foi extraido."
}
$extracted = Join-Path $tools "nsis-3.13"
if (Test-Path -LiteralPath $extracted) { Remove-Item -LiteralPath $extracted -Recurse -Force }
Add-Type -AssemblyName System.IO.Compression.FileSystem
[IO.Compression.ZipFile]::ExtractToDirectory($zip, $extracted)
$makensis = @(Get-ChildItem -LiteralPath $extracted -Recurse -Filter makensis.exe |
    Where-Object { $_.Directory.Name -ne "Bin" })[0].FullName

# Espaço que os arquivos ocupam no disco, em blocos de 4 KB.
$bytes = ($files | Measure-Object Length -Sum).Sum
$kilobytes = 0
foreach ($file in $files) { $kilobytes += [long][math]::Ceiling($file.Length / 4096) * 4 }
if ($TamanhoKB) { $kilobytes = $TamanhoKB }

New-Item -ItemType Directory -Force $Saida | Out-Null
$setup = Join-Path (Resolve-Path -LiteralPath $Saida).ProviderPath "Featherbox-Setup.exe"
if (Test-Path -LiteralPath $setup) { Remove-Item -LiteralPath $setup -Force }
$options = @("/V2", "/WX", "/INPUTCHARSET", "UTF8", "/DVERSAO=$version", "/DPACOTE=$package",
    "/DSAIDA=$setup", "/DTAMANHO_KB=$kilobytes")
if ($Teste) { $options += "/DTESTE=$Teste" }

$self = [Diagnostics.Process]::GetCurrentProcess()
$priority = $self.PriorityClass
$self.PriorityClass = "Idle"  # o makensis herda
try { & $makensis @options "packaging\instalador.nsi" | Out-Host }
finally { $self.PriorityClass = $priority }
if ($LASTEXITCODE) { throw "O makensis falhou." }

[pscustomobject]@{
    version        = $version
    size           = (Get-Item -LiteralPath $setup).Length
    installed_size = $bytes
    sha256         = Get-Sha256 $setup
} | ConvertTo-Json -Compress
