# Testes

Todos os testes do projeto estão em dois scripts PowerShell.

| Script | O que testa | Acessa a AWS? |
|---|---|---|
| `testes/testes_locais.ps1` | código, `cadastrados/`, políticas OPA, Terraform e segurança | não |
| `testes/testes_aws.ps1` | pipelines, projetos CodeBuild e DataZone de cada database cadastrado | sim, **só leitura** |

## 1. Testes locais

### Executar

Na raiz do projeto. Na primeira vez, com `-Instalar`:

```powershell
.\testes\testes_locais.ps1 -Instalar
```

Nas próximas:

```powershell
.\testes\testes_locais.ps1
```

`-Instalar` cria o ambiente Python em `.venv`, instala as dependências e o Checkov, e baixa o conftest 0.56.0
do GitHub para `.tools` (com conferência de checksum). Nada é instalado no sistema.

Requisitos: Python 3.12 ou mais novo e Terraform 1.11 ou mais novo. O `terraform init` baixa o provider da AWS.

| Parâmetro | Para quê |
|---|---|
| `-Python <caminho>` | usar outro Python |
| `-Conftest <caminho>` | usar um conftest já instalado (sem ele e sem `.tools`, o teste OPA é pulado) |
| `-PluginDir <pasta>` | usar providers do Terraform já baixados |

### O que é testado

| # | Teste | Verifica |
|---|---|---|
| 1 | pytest | os scripts de publicação, de data source run e de `cadastrados/` (com a AWS simulada) |
| 2 | databases cadastrados | os arquivos de `cadastrados/` têm os campos obrigatórios e valores válidos |
| 3 | ruff | erros no código Python |
| 4 | OPA: testes das políticas | os testes de `policy/cadastrados_test.rego` |
| 5 | OPA: arquivos de `cadastrados/` | os arquivos atuais cumprem os requisitos |
| 6 | terraform fmt | formatação |
| 7–9 | terraform validate | sintaxe das stacks `governance`, `github_oidc` e `pipeline` |
| 10 | Checkov | segurança do Terraform |

Saída: `0` tudo passou, `1` algum teste falhou, `2` nada falhou mas algum foi pulado.

### Cenários do `validar_cadastrados.py` (`tests/test_validar_cadastrados.py`)

| Cenário | Esperado |
|---|---|
| Só os campos obrigatórios | válido |
| Todos os campos | válido |
| Falta repositório, database, projeto ou data source | erro |
| `repositorio` fora do formato `dono/repositorio`, região ou `classification` inválidas | erro |
| Campo desconhecido ou valor de exemplo (`xxxx`) | erro |
| Nome de arquivo fora de `[a-z0-9-]` ou com mais de 30 caracteres | erro |
| Dois arquivos com o mesmo repositório, branch e database | erro |
| Arquivo `.example` | ignorado |
| YAML inválido ou que não é um mapa | erro |
| A pasta `cadastrados/` do projeto | válida |

### Cenários do `provisionar_catalogo.py` (`tests/test_provisionar_catalogo.py`, com AWS simulada)

| Cenário | Esperado |
|---|---|
| Primeira execução | cria roles, bucket, domínio, projeto, ambiente, data source e grava os 3 parâmetros no SSM |
| Segunda execução | não cria nada e devolve os mesmos IDs |
| Blueprint já habilitado à mão | mantém a configuração e não cria a role de acesso nova |
| `glue_regiao` diferente de `region` | erro |
| Status de falha ou tempo esgotado | erro claro |

### Cenários do `datazone_sync.resolve` (`tests/test_datazone_sync.py`)

| Cenário | Esperado |
|---|---|
| Database incluído no filtro de um data source Glue | devolve (projeto, data source) |
| Projeto sem permissão | é ignorado |
| Data source não Glue ou com falha de criação | ignorado; sem outro, erro "nenhum data source" |
| Mais de um data source com o database | erro pedindo `datazone_project`; o nome ou o ID do projeto desempata |
| Nome de projeto inexistente | erro |

### Cenários do `oidc_provider.py` (`tests/test_oidc_provider.py`)

| Cenário | Esperado |
|---|---|
| Nenhum provedor na conta | `exists=false` (o Terraform cria) |
| Só provedores de outras URLs | `exists=false` |
| Provedor de outro projeto | `exists=true`, `managed=false` (usa o existente) |
| Provedor sem tags | `managed=false` |
| Provedor com as tags deste projeto | `managed=true` (continua gerenciado) |

### Cenários do script de data source run (`tests/test_datazone_sync.py`)

| Cenário | Esperado |
|---|---|
| Run em andamento e depois `SUCCESS` | sucesso |
| Reexecução sem mudanças (`unchanged`) | sucesso |
| Já existe outro run | espera e inicia o próprio |
| `FAILED` | erro |
| `PARTIALLY_SUCCEEDED` | erro |
| `SUCCESS` com asset em falha | erro |
| `SUCCESS` só com assets ignorados | erro |
| `SUCCESS` sem nenhum asset | erro |
| Tempo esgotado | erro |
| `config.yaml` tem região e tempos válidos | sucesso |

Os testes de `tests/test_publicar_metadados.py` cobrem a leitura dos arquivos de tabela, os metadados, as colunas e a
publicação nos assets.

## 2. Testes na AWS

Precisam do ambiente criado conforme o [passo a passo](COMO_EXECUTAR.md) e da AWS CLI autenticada. O script **só lê**:
não dispara pipeline nem altera recurso.

```powershell
.\testes\testes_aws.ps1 -DomainId <dzd-...>
```

Para conferir também uma tabela publicada:

```powershell
.\testes\testes_aws.ps1 -DomainId <dzd-...> -Tabela <nome da tabela>
```

Outros parâmetros: `-Region` (padrão `us-east-1`). Para cada arquivo de `cadastrados/`:

| Teste | Passa quando |
|---|---|
| Credencial AWS | `sts get-caller-identity` responde |
| `cadastrados/` | há ao menos um arquivo |
| Pipeline `<project>-publicar` | existe |
| Projeto CodeBuild `<project>-origem-<origem>` (um por arquivo) | existe |
| Projeto CodeBuild | existe |
| Última execução | nenhum estágio terminou em `Failed` ou `Stopped` |
| Data source do DataZone | status `READY` ou `RUNNING` |
| Tabela no catálogo (com `-Tabela`) | aparece publicada |

Resultado de 23/12/2026 no ambiente de teste, com o pipeline `origem-dynamodb`: 7 de 7 passaram.

## 3. Verificações feitas na mudança para `cadastrados/`

| Verificação | Resultado |
|---|---|
| pytest, ruff, `validar_cadastrados.py`, `terraform fmt`/`validate`, Checkov | passaram |
| `terraform plan` de `infra/pipeline` contra o state real | 0 a criar, 1 a alterar (política da role do CodePipeline) e 9 a destruir (pipeline `estrutura`, 3 projetos CodeBuild e 2 roles com as políticas). O pipeline `origem-dynamodb` não muda |

## 4. O que não é testado

- O `deploy` rodando no GitHub Actions com a role `gha-<project>-infra` (as permissões dela só se confirmam na primeira execução).
- O disparo automático do pipeline por push em `tables/*.yaml` de um repositório novo.
- Acesso entre duas contas AWS diferentes.
- Falha real de um data source run no DataZone (testada só com a AWS simulada).
