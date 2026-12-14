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
    # ---------- 1. Script de sync ----------
    if (Test-PyModulo "pytest") { Invoke-Teste "pytest (script de sync)" { & $Python -m pytest -q -p no:cacheprovider tests } }
    else { Add-Resultado "pytest (script de sync)" "PULADO" "pytest nao instalado (use -Instalar)" }

    if (Test-PyModulo "ruff") { Invoke-Teste "ruff (lint)" { & $Python -m ruff check --no-cache scripts tests } }
    else { Add-Resultado "ruff (lint)" "PULADO" "ruff nao instalado (use -Instalar)" }

    # ---------- 2. Terraform ----------
    if (Get-Command terraform -ErrorAction SilentlyContinue) {
        Invoke-Teste "terraform fmt" { terraform fmt -check -recursive infra }

        # validate numa copia, para nao criar .terraform dentro do projeto
        $copia = Join-Path $temp "tf"
        New-Item -ItemType Directory $copia | Out-Null
        Copy-Item config.yaml $copia
        Copy-Item infra $copia -Recurse
        foreach ($stack in "producer", "exemplos", "governance", "github_oidc", "pipeline") {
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

    # ---------- 3. Checkov ----------
    if (Test-PyModulo "checkov") {
        Invoke-Teste "checkov (seguranca do Terraform)" {
            & $Python -c "import sys; from checkov.main import Checkov; sys.exit(Checkov(argv=sys.argv[1:]).run())" -d infra --framework terraform --skip-download --quiet --compact
        }
    } else {
        Add-Resultado "checkov (seguranca do Terraform)" "PULADO" "checkov nao instalado (use -Instalar)"
    }

    # ---------- 4. Politicas de metadados (OPA/conftest) ----------
    $usaDocker = $false
    if (-not $Conftest -and (Get-Command docker -ErrorAction SilentlyContinue)) {
        docker info --format "{{.ServerVersion}}" *> $null
        $usaDocker = $LASTEXITCODE -eq 0
    }

    if (-not $Conftest -and -not $usaDocker) {
        Add-Resultado "politicas OPA" "PULADO" "sem conftest e sem Docker rodando (use -Instalar)"
    } else {
        # area de trabalho propria: funciona igual com o executavel e com o Docker
        $area = Join-Path $temp "opa"
        New-Item -ItemType Directory "$area\casos" | Out-Null
        Copy-Item policy $area -Recurse
        Copy-Item infra\producer\*.tf $area
        Copy-Item infra\exemplos\tabela_*.tf $area

        function Invoke-Conftest([string[]] $argumentos) {
            Push-Location $area
            try {
                if ($usaDocker) { & docker run --rm -v "${area}:/project" "openpolicyagent/conftest:v$versaoConftest" @argumentos }
                else { & $Conftest @argumentos }
            } finally { Pop-Location }
        }

        Invoke-Teste "OPA: testes das politicas" { Invoke-Conftest @("verify", "--policy", "policy", "--no-color") }

        $tabelas = @(Get-ChildItem "$area\*.tf" | ForEach-Object { $_.Name })
        Invoke-Teste "OPA: tabelas do projeto" { Invoke-Conftest (@("test", "--parser", "hcl2", "--policy", "policy", "--no-color") + $tabelas) }

        # Casos negativos: cada tabela invalida PRECISA ser bloqueada, com a mensagem certa
        $base = [IO.File]::ReadAllText((Join-Path $raiz "infra\exemplos\tabela_vendas.tf"))
        $casos = @(
            @{ nome = "sem owner"; arquivo = "sem_owner.tf"; mensagem = "ausente: owner"
               conteudo = $base -replace '(?m)^[ \t]*owner[ \t]*=.*\r?\n', '' },
            @{ nome = "coluna sem comment"; arquivo = "sem_comment.tf"; mensagem = "coluna sem comment: id_cliente"
               conteudo = $base -replace ',\s*comment\s*=\s*"Identificador do cliente"', '' },
            @{ nome = "classification invalida"; arquivo = "classificacao.tf"; mensagem = "secreta"
               conteudo = $base -replace '"confidential"', '"secreta"' },
            @{ nome = "recurso Glue fora do modulo"; arquivo = "direto.tf"; mensagem = "aws_glue_catalog_table direto"
               conteudo = "resource `"aws_glue_catalog_table`" `"x`" {`n  name          = `"x`"`n  database_name = `"d`"`n}`n" }
        )
        foreach ($caso in $casos) {
            $nome = "OPA bloqueia: $($caso.nome)"
            Write-Host "`n=== $nome ===" -ForegroundColor Cyan
            if ($caso.conteudo -ceq $base) {
                Add-Resultado $nome "FALHOU" "tabela_vendas.tf mudou: o caso de teste nao alterou nada"
                continue
            }
            [IO.File]::WriteAllText("$area\casos\$($caso.arquivo)", $caso.conteudo)
            $saida = Invoke-Conftest @("test", "--parser", "hcl2", "--policy", "policy", "--no-color", "casos/$($caso.arquivo)") | Out-String
            $codigo = $LASTEXITCODE
            Write-Host $saida
            if ($codigo -ne 0 -and $saida.Contains($caso.mensagem)) { Add-Resultado $nome "PASSOU" }
            else { Add-Resultado $nome "FALHOU" "esperava bloqueio com '$($caso.mensagem)'" }
        }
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
