# Conferencia de ponta a ponta num ambiente AWS ja criado (docs/COMO_EXECUTAR.md). So le: nao altera nada.
# Precisa de AWS CLI autenticada. Ver docs/TESTES.md.
#
#   .\testes\testes_aws.ps1 -DomainId dzd-xxx
#   ... -Tabela dynamodb_clientes     confere tambem que a tabela esta publicada no catalogo
#
# Confere o pipeline unico e, para cada arquivo de cadastrados/: projeto CodeBuild, acoes no pipeline e data source.
# Saida: 0 = tudo passou | 1 = algum teste falhou
param(
    [Parameter(Mandatory)] [string] $DomainId,
    [string] $Region = "us-east-1",
    [string] $Tabela
)
$raiz = Split-Path -Parent $PSScriptRoot
$config = Get-Content (Join-Path $raiz "config.yaml") -Raw
if ($config -notmatch '(?m)^project:[ \t]*([A-Za-z0-9_-]+)') { throw "project nao encontrado no config.yaml" }
$projeto = $Matches[1]

$resultados = New-Object System.Collections.ArrayList

function Add-Resultado($nome, [bool] $ok, $detalhe = "") {
    $status = if ($ok) { "PASSOU" } else { "FALHOU" }
    [void] $resultados.Add([pscustomobject]@{ Teste = $nome; Status = $status; Detalhe = $detalhe })
    $cor = if ($ok) { "Green" } else { "Red" }
    Write-Host "[$status] $nome  $detalhe" -ForegroundColor $cor
}

# Roda um comando que devolve JSON; $null se falhar
function Get-Json([scriptblock] $comando) {
    $saida = & $comando 2>$null | Out-String
    if ($LASTEXITCODE -ne 0 -or -not $saida.Trim()) { return $null }
    return $saida | ConvertFrom-Json
}

# Valor de um campo simples de um arquivo cadastrados/*.yaml
function Get-Campo($texto, $campo) {
    if ($texto -match "(?m)^${campo}:[ \t]*([^\s#]+)") { return $Matches[1] }
    return $null
}

# ---------- Credenciais ----------
$quem = Get-Json { aws sts get-caller-identity --output json }
Add-Resultado "credencial AWS" ($null -ne $quem) $(if ($quem) { "conta $($quem.Account)" })
if (-not $quem) { exit 1 }

# ---------- Um bloco por database cadastrado ----------
$arquivos = @(Get-ChildItem (Join-Path $raiz "cadastrados") -Filter *.yaml)
Add-Resultado "cadastrados/ tem ao menos um database" ($arquivos.Count -gt 0) "$($arquivos.Count) arquivo(s)"

# Um unico pipeline para todos os repositorios
$pipeline = "$projeto-publicar"
$p = Get-Json { aws codepipeline get-pipeline --region $Region --name $pipeline --output json }
Add-Resultado "pipeline $pipeline existe" ($null -ne $p)
$estado = Get-Json { aws codepipeline get-pipeline-state --region $Region --name $pipeline --output json }

foreach ($arquivo in $arquivos) {
    $origem = $arquivo.BaseName
    $texto = Get-Content $arquivo.FullName -Raw

    $nomeBuild = "$projeto-origem-$origem"
    $b = Get-Json { aws codebuild batch-get-projects --region $Region --names $nomeBuild --output json }
    Add-Resultado "[$origem] projeto CodeBuild existe" ($b -and @($b.projects).Count -eq 1)

    $acoes = @()
    if ($estado) { $acoes = @($estado.stageStates | ForEach-Object { $_.actionStates } | Where-Object { $_.actionName -in "origem-$origem", "publicar-$origem" }) }
    $status = @($acoes | ForEach-Object { $_.latestExecution.status })
    $ok = $acoes.Count -eq 2 -and -not ($status | Where-Object { $_ -in "Failed", "Stopped" })
    Add-Resultado "[$origem] fonte e publicacao no pipeline, sem falha" $ok "acoes: $($status -join ', ')"

    $dsId = Get-Campo $texto "datazone_data_source_id"
    if (-not $dsId) {
        # sem ID no arquivo: procura o data source Glue que inclui o database (como a publicacao faz)
        $db = Get-Campo $texto "glue_database"
        $ds = $null
        foreach ($p in (Get-Json { aws datazone list-projects --region $Region --domain-identifier $DomainId --output json }).items) {
            foreach ($s in (Get-Json { aws datazone list-data-sources --region $Region --domain-identifier $DomainId --project-identifier $($p.id) --output json }).items) {
                $d = Get-Json { aws datazone get-data-source --region $Region --domain-identifier $DomainId --identifier $($s.dataSourceId) --output json }
                if ($d.configuration.glueRunConfiguration.relationalFilterConfigurations.databaseName -contains $db) { $ds = $d }
            }
        }
    } else {
        $ds = Get-Json { aws datazone get-data-source --region $Region --domain-identifier $DomainId --identifier $dsId --output json }
    }
    Add-Resultado "[$origem] data source DataZone pronto" ($ds -and $ds.status -in "READY", "RUNNING") "status=$($ds.status)"
}

# ---------- DataZone: tabela publicada ----------
if ($Tabela) {
    $busca = Get-Json { aws datazone search-listings --region $Region --domain-identifier $DomainId --search-text $Tabela --output json }
    $publicados = @($busca.items | Where-Object { $_.assetListing.name -eq $Tabela })
    Add-Resultado "DataZone: '$Tabela' publicada no catalogo" ($publicados.Count -gt 0)
}

Write-Host "`n=== RESUMO ===" -ForegroundColor Cyan
$resultados | Format-Table -AutoSize -Wrap | Out-Host
$falhas = @($resultados | Where-Object Status -eq "FALHOU").Count
Write-Host "$($resultados.Count - $falhas) passaram, $falhas falharam"
if ($falhas) { exit 1 }
exit 0
