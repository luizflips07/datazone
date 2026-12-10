# Testes de ponta a ponta num ambiente AWS + GitHub ja configurado (docs/COMO_EXECUTAR.md).
# Precisa de AWS CLI e GitHub CLI autenticadas. Ver docs/TESTES.md.
#
#   .\testes\testes_aws.ps1 -Repo dono/repositorio -DomainId dzd-xxx -DataSourceId xxx
#   ... -SemPipeline   so as consultas na AWS, sem disparar o GitHub Actions
#
# O modo "completo" executa terraform apply no ambiente informado.
# Saida: 0 = tudo passou | 1 = algum teste falhou
param(
    [string] $Repo,
    [Parameter(Mandatory)] [string] $DomainId,
    [string] $DataSourceId,
    [string] $Region = "sa-east-1",
    [string] $Database,    # padrao: glue.database do config.yaml
    [string] $Tabela = "vendas",
    [ValidateSet("plan", "sync", "completo")] [string[]] $Modos = @("plan", "sync", "completo"),
    [switch] $SemPipeline,
    [int] $TimeoutMinutos = 20
)
if (-not $SemPipeline -and -not $Repo) { throw "informe -Repo dono/repositorio (ou use -SemPipeline)" }
if (-not $Database) {
    $config = Get-Content (Join-Path (Split-Path -Parent $PSScriptRoot) "config.yaml") -Raw
    if ($config -notmatch '(?m)^[ \t]+database:[ \t]*"?([A-Za-z0-9_]+)') { throw "glue.database nao encontrado no config.yaml" }
    $Database = $Matches[1]
}

$resultados = New-Object System.Collections.ArrayList

function Add-Resultado($nome, [bool] $ok, $detalhe = "") {
    $status = if ($ok) { "PASSOU" } else { "FALHOU" }
    [void] $resultados.Add([pscustomobject]@{ Teste = $nome; Status = $status; Detalhe = $detalhe })
    $cor = if ($ok) { "Green" } else { "Red" }
    Write-Host "[$status] $nome  $detalhe" -ForegroundColor $cor
}

# Roda um comando que devolve JSON; $null se falhar
function Get-Json([scriptblock] $comando) {
    $saida = & $comando | Out-String
    if ($LASTEXITCODE -ne 0 -or -not $saida.Trim()) { return $null }
    return $saida | ConvertFrom-Json
}

# ---------- Credenciais ----------
$quem = Get-Json { aws sts get-caller-identity --output json }
Add-Resultado "credencial AWS" ($null -ne $quem) $(if ($quem) { "conta $($quem.Account)" })
if (-not $quem) { exit 1 }

# ---------- Execucoes do pipeline ----------
# Dispara um modo e espera terminar. Erros temporarios da API do GitHub sao repetidos na consulta,
# mas o disparo nunca e repetido (evita duas execucoes).
function Test-Modo($modo) {
    $nome = "pipeline modo $modo"
    $titulo = "deploy ($modo)"
    $antes = Get-Json { gh run list -R $Repo --workflow=deploy.yml --limit 1 --json "databaseId" }
    $ultimo = if ($antes) { [long] @($antes)[0].databaseId } else { 0 }

    gh workflow run deploy.yml -R $Repo --ref main -f "modo=$modo" | Out-Host
    if ($LASTEXITCODE -ne 0) { Add-Resultado $nome $false "nao foi possivel disparar"; return }

    $prazo = (Get-Date).AddMinutes($TimeoutMinutos)
    $id = $null
    while (-not $id -and (Get-Date) -lt $prazo) {
        Start-Sleep -Seconds 10
        $lista = Get-Json { gh run list -R $Repo --workflow=deploy.yml --limit 10 --json "databaseId,displayTitle" }
        $nova = @($lista | ForEach-Object { $_ } | Where-Object { $_.displayTitle -eq $titulo -and [long] $_.databaseId -gt $ultimo })
        if ($nova.Count) { $id = $nova[0].databaseId }
    }
    if (-not $id) { Add-Resultado $nome $false "a execucao nao apareceu"; return }
    Write-Host "execucao: https://github.com/$Repo/actions/runs/$id (aprove o environment, se for pedido)"

    $run = $null
    while ((Get-Date) -lt $prazo) {
        $run = Get-Json { gh run view $id -R $Repo --json "status,conclusion,jobs" }
        if ($run -and $run.status -eq "completed") { break }
        Start-Sleep -Seconds 20
    }
    if (-not $run -or $run.status -ne "completed") { Add-Resultado $nome $false "tempo esgotado (run $id)"; return }

    $apply = ($run.jobs | Where-Object name -eq "apply").conclusion
    $sync = ($run.jobs | Where-Object name -eq "sync-datazone").conclusion
    $esperado = @{
        plan     = @{ apply = "success"; sync = "skipped" }
        sync     = @{ apply = "skipped"; sync = "success" }
        completo = @{ apply = "success"; sync = "success" }
    }[$modo]
    $ok = $run.conclusion -eq "success" -and $apply -eq $esperado.apply -and $sync -eq $esperado.sync
    Add-Resultado $nome $ok "run $id : apply=$apply, sync=$sync"
}

if (-not $SemPipeline) {
    foreach ($modo in $Modos) { Test-Modo $modo }
}

# ---------- Glue: a tabela existe e tem os metadados ----------
$glue = Get-Json { aws glue get-table --region $Region --database-name $Database --name $Tabela --output json }
Add-Resultado "Glue: tabela $Database.$Tabela existe" ($null -ne $glue)
if ($glue) {
    $faltando = @("data_owner", "data_domain", "data_classification" | Where-Object { -not $glue.Table.Parameters.$_ })
    if (-not $glue.Table.Description) { $faltando += "description" }
    Add-Resultado "Glue: metadados obrigatorios" ($faltando.Count -eq 0) $(if ($faltando.Count) { "faltando: $($faltando -join ', ')" })
}

# ---------- DataZone: data source pronto e tabela publicada ----------
if ($DataSourceId) {
    $ds = Get-Json { aws datazone get-data-source --region $Region --domain-identifier $DomainId --identifier $DataSourceId --output json }
    Add-Resultado "DataZone: data source READY" ($ds -and $ds.status -in "READY", "RUNNING") "status=$($ds.status)"
    Add-Resultado "DataZone: publicacao automatica ligada" ($ds -and $ds.publishOnImport -eq $true)
}

$busca = Get-Json { aws datazone search-listings --region $Region --domain-identifier $DomainId --search-text $Tabela --output json }
$publicados = @($busca.items | Where-Object { $_.assetListing.name -eq $Tabela })
Add-Resultado "DataZone: '$Tabela' publicada no catalogo" ($publicados.Count -gt 0)

Write-Host "`n=== RESUMO ===" -ForegroundColor Cyan
$resultados | Format-Table -AutoSize -Wrap | Out-Host
$falhas = @($resultados | Where-Object Status -eq "FALHOU").Count
Write-Host "$($resultados.Count - $falhas) passaram, $falhas falharam"
if ($falhas) { exit 1 }
exit 0
