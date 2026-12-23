# Testes locais: nao acessam a AWS. Ver docs/TESTES.md.
#   .\testes\testes_locais.ps1 -Instalar    (1a vez: cria .venv e baixa o conftest em .tools)
#   .\testes\testes_locais.ps1
# Saida: 0 = tudo passou | 1 = algum teste falhou | 2 = nada falhou, mas algum teste foi pulado
param(
    [switch] $Instalar,
    [string] $Python,      # padrao: .venv do projeto, senao o python do PATH
    [string] $Conftest,    # padrao: .tools, senao PATH, senao Docker
    [string] $PluginDir    # providers do Terraform ja baixados (opcional)
)
$ErrorActionPreference = "Stop"
$raiz = Split-Path -Parent $PSScriptRoot
$versaoConftest = "0.56.0"
$venvPython = Join-Path $raiz ".venv\Scripts\python.exe"
$conftestLocal = Join-Path $raiz ".tools\conftest.exe"

if ($Instalar) {
    if (-not (Test-Path $venvPython)) { & python -m venv (Join-Path $raiz ".venv") }
    & $venvPython -m pip install -q -r (Join-Path $raiz "requirements-dev.txt") checkov
    if ($LASTEXITCODE -ne 0) { throw "falha no pip install" }
    if (-not (Test-Path $conftestLocal)) {
        $tools = Join-Path $raiz ".tools"
        New-Item -ItemType Directory -Force $tools | Out-Null
        $zip = "conftest_${versaoConftest}_Windows_x86_64.zip"
        $base = "https://github.com/open-policy-agent/conftest/releases/download/v$versaoConftest"
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        Invoke-WebRequest "$base/$zip" -OutFile (Join-Path $tools $zip) -UseBasicParsing
        Invoke-WebRequest "$base/checksums.txt" -OutFile (Join-Path $tools "checksums.txt") -UseBasicParsing
        $linha = Get-Content (Join-Path $tools "checksums.txt") | Where-Object { $_.EndsWith(" $zip") }
        $esperado = ($linha -split "\s+")[0]
        $obtido = (Get-FileHash (Join-Path $tools $zip) -Algorithm SHA256).Hash
        if ($obtido -ne $esperado) { throw "checksum do conftest nao confere" }
        Expand-Archive (Join-Path $tools $zip) -DestinationPath $tools -Force
    }
}

if (-not $Python) { $Python = if (Test-Path $venvPython) { $venvPython } else { "python" } }

if (-not $Conftest) {
    if (Test-Path $conftestLocal) { $Conftest = $conftestLocal }
    elseif (Get-Command conftest -ErrorAction SilentlyContinue) { $Conftest = "conftest" }
}

# Daqui em diante o resultado vem do codigo de saida de cada ferramenta
$ErrorActionPreference = "Continue"
$resultados = New-Object System.Collections.ArrayList
$temp = Join-Path ([IO.Path]::GetTempPath()) ("testes-datazone-" + [guid]::NewGuid().ToString("N").Substring(0, 8))
New-Item -ItemType Directory $temp | Out-Null

function Add-Resultado($nome, $status, $detalhe = "") {
    [void] $resultados.Add([pscustomobject]@{ Teste = $nome; Status = $status; Detalhe = $detalhe })
}

function Invoke-Teste($nome, [scriptblock] $comando) {
    Write-Host "`n=== $nome ===" -ForegroundColor Cyan
    $global:LASTEXITCODE = 0
    try {
        & $comando | Out-Host
        if ($LASTEXITCODE -eq 0) { Add-Resultado $nome "PASSOU" }
        else { Add-Resultado $nome "FALHOU" "codigo de saida $LASTEXITCODE" }
    } catch {
        Add-Resultado $nome "FALHOU" $_.Exception.Message
    }
}

function Test-PyModulo($modulo) {
    & $Python -c "import importlib.util,sys; sys.exit(0 if importlib.util.find_spec('$modulo') else 1)"
    return $LASTEXITCODE -eq 0
}

Push-Location $raiz
try {
    # ---------- 1. Scripts de publicacao e databases cadastrados ----------
    if (Test-PyModulo "pytest") { Invoke-Teste "pytest (scripts)" { & $Python -m pytest -q -p no:cacheprovider tests } }
    else { Add-Resultado "pytest (scripts)" "PULADO" "pytest nao instalado (use -Instalar)" }

    Invoke-Teste "databases cadastrados (cadastrados/)" { & $Python scripts\validar_cadastrados.py }

    if (Test-PyModulo "ruff") { Invoke-Teste "ruff (lint)" { & $Python -m ruff check --no-cache scripts tests } }
    else { Add-Resultado "ruff (lint)" "PULADO" "ruff nao instalado (use -Instalar)" }

    # ---------- 2. Requisitos dos cadastrados (OPA/conftest) ----------
    if ($Conftest) {
        Invoke-Teste "OPA: testes das politicas" { & $Conftest verify --policy policy --no-color }
        $arquivos = @(Get-ChildItem cadastrados\*.yaml | ForEach-Object { "cadastrados/$($_.Name)" })
        Invoke-Teste "OPA: arquivos de cadastrados/" { & $Conftest test --parser yaml --policy policy --no-color @arquivos }
    } else {
        Add-Resultado "OPA (conftest)" "PULADO" "conftest nao encontrado (use -Instalar)"
    }

    # ---------- 3. Terraform ----------
    if (Get-Command terraform -ErrorAction SilentlyContinue) {
        Invoke-Teste "terraform fmt" { terraform fmt -check -recursive infra }

        # validate numa copia, para nao criar .terraform dentro do projeto
        $copia = Join-Path $temp "tf"
        New-Item -ItemType Directory $copia | Out-Null
        Copy-Item config.yaml $copia
        Copy-Item cadastrados $copia -Recurse
        Copy-Item infra $copia -Recurse
        foreach ($stack in "governance", "github_oidc", "pipeline") {
            Invoke-Teste "terraform validate ($stack)" {
                $dir = Join-Path $copia "infra\$stack"
                if (Test-Path "$dir\.terraform") { Remove-Item "$dir\.terraform" -Recurse -Force }
                if (Test-Path "$dir\.terraform.lock.hcl") { Remove-Item "$dir\.terraform.lock.hcl" -Force }
                $initArgs = @("-chdir=$dir", "init", "-backend=false", "-input=false", "-no-color")
                if ($PluginDir) { $initArgs += "-plugin-dir=$PluginDir" }
                & terraform @initArgs | Out-Null
                if ($LASTEXITCODE -eq 0) { & terraform "-chdir=$dir" validate -no-color }
            }
        }
    } else {
        Add-Resultado "terraform fmt / validate" "PULADO" "terraform nao instalado"
    }

    # ---------- 4. Checkov ----------
    if (Test-PyModulo "checkov") {
        Invoke-Teste "checkov (seguranca do Terraform)" {
            & $Python -c "import sys; from checkov.main import Checkov; sys.exit(Checkov(argv=sys.argv[1:]).run())" -d infra --framework terraform --skip-download --quiet --compact
        }
    } else {
        Add-Resultado "checkov (seguranca do Terraform)" "PULADO" "checkov nao instalado (use -Instalar)"
    }
} finally {
    Pop-Location
    Remove-Item $temp -Recurse -Force -ErrorAction SilentlyContinue
}

Write-Host "`n=== RESUMO ===" -ForegroundColor Cyan
$resultados | Format-Table -AutoSize -Wrap | Out-Host
$falhas = @($resultados | Where-Object Status -eq "FALHOU").Count
$pulados = @($resultados | Where-Object Status -eq "PULADO").Count
Write-Host "$($resultados.Count - $falhas - $pulados) passaram, $falhas falharam, $pulados pulados"
if ($falhas) { exit 1 }
if ($pulados) { exit 2 }
exit 0
