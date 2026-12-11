# Testes

Todos os testes do projeto estão em dois scripts PowerShell.

| Script | O que testa | Acessa a AWS? | Resultado em 10/12/2026 |
|---|---|---|---|
| `testes/testes_locais.ps1` | código, Terraform e políticas | não | 13 de 13 passaram |
| `testes/testes_aws.ps1` | fluxo completo, do GitHub ao catálogo DataZone | sim | 9 de 9 passaram |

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
| `-Conftest <caminho>` | usar um conftest já instalado (sem ele e sem `.tools`, o script tenta o Docker) |
| `-PluginDir <pasta>` | usar providers do Terraform já baixados |

### O que é testado

| # | Teste | Verifica |
|---|---|---|
| 1 | pytest | o script de sync (com a AWS simulada) e o clone por issue (detalhes abaixo) |
| 2 | ruff | erros no código Python |
| 3 | terraform fmt | formatação |
| 4–7 | terraform validate | sintaxe das stacks `producer`, `governance`, `github_oidc` e `pipeline` |
| 7 | Checkov | segurança do Terraform: 88 verificações passam e 3 são ignoradas de propósito (política da chave KMS) |
| 8 | OPA: testes das políticas | 6 testes em `policy/tabelas_test.rego` |
| 9 | OPA: tabelas do projeto | as tabelas atuais cumprem as regras |
| 10 | OPA bloqueia: sem owner | tabela sem dono é recusada |
| 11 | OPA bloqueia: coluna sem comment | coluna sem descrição é recusada |
| 12 | OPA bloqueia: classification inválida | valor fora da lista é recusado |
| 13 | OPA bloqueia: recurso fora do módulo | `aws_glue_catalog_table` criado direto é recusado |

Os testes 10 a 13 geram tabelas inválidas numa pasta temporária. Eles **passam quando o conftest bloqueia** a tabela,
então é normal ver linhas `FAIL` na saída deles.

### Cenários do script de sync (`tests/test_datazone_sync.py`)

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

### Cenários do clone por issue (`tests/test_clone_request.py`)

| Cenário | Esperado |
|---|---|
| Todos os campos preenchidos | `config.yaml` atualizado e resposta com os próximos passos |
| Campo vazio ou fora da regra | erro, com todos os problemas de uma vez |
| Issue escrita sem o formulário | erro |
| Mesmo `project` do repositório de origem | erro, sem alterar nada |
| `project` gravado sem aspas | o `deploy.yml` consegue ler o nome |
| Formulário e `deploy.yml` | todo secret e variável usado pelo pipeline é pedido e vai para o environment certo |
| Valores dos secrets | não aparecem no log, na resposta nem no texto da issue |
| Configuração do repositório novo | cria environments e secrets, sem valores na linha de comando; falha indica o item |
| Formulário | pede todos os campos como obrigatórios |

No GitHub, em 10/12/2026:

| Teste | Resultado |
|---|---|
| Issue com valores inválidos | recusada, com o motivo no comentário |
| Issue válida sem o `CLONE_TOKEN` | parou avisando que falta o secret |
| Issue válida com o `CLONE_TOKEN` | repositório privado criado, Actions desligado, só o `config.yaml` diferente |
| Issue com as variáveis do Actions (dados fictícios) | variável, 8 secrets e 2 environments criados, restritos à `main`; valores apagados da issue e ausentes do log |

## 2. Testes na AWS

Precisam do ambiente configurado conforme o [passo a passo](COMO_EXECUTAR.md), e da AWS CLI e GitHub CLI autenticadas.

> O script dispara o pipeline de verdade. O modo `completo` executa `terraform apply` no ambiente informado.

### Executar

```powershell
.\testes\testes_aws.ps1 -Repo <dono/repositorio> -DomainId <dzd-...> -DataSourceId <id>
```

Só as consultas, sem disparar o pipeline:

```powershell
.\testes\testes_aws.ps1 -DomainId <dzd-...> -DataSourceId <id> -SemPipeline
```

Um modo só:

```powershell
.\testes\testes_aws.ps1 -Repo <dono/repositorio> -DomainId <dzd-...> -DataSourceId <id> -Modos sync
```

Outros parâmetros: `-Region`, `-Database`, `-Tabela` e `-TimeoutMinutos`. Se o environment pedir aprovação,
aprove no GitHub enquanto o script espera. A execução com os três modos leva alguns minutos.

### O que é testado

| # | Teste | Passa quando |
|---|---|---|
| 1 | Credencial AWS | `sts get-caller-identity` responde |
| 2 | Pipeline modo `plan` | `apply` com sucesso e sync pulado |
| 3 | Pipeline modo `sync` | `apply` pulado e sync com sucesso |
| 4 | Pipeline modo `completo` | `apply` e sync com sucesso |
| 5 | Tabela no Glue | a tabela `vendas` existe no database do `config.yaml` |
| 6 | Metadados no Glue | descrição, dono, domínio e classificação preenchidos |
| 7 | Data source | status `READY` |
| 8 | Publicação automática | ligada no data source |
| 9 | Catálogo DataZone | a tabela `vendas` aparece publicada |

## 3. Histórico do primeiro teste real (10/12/2026)

Ambiente montado do zero em `sa-east-1`, com **uma única conta AWS** fazendo o papel de produtora e de governança.

| Etapa | Resultado |
|---|---|
| Role de sync, OIDC, roles do pipeline e chave KMS (Terraform) | criados |
| Domínio, projeto, ambiente de data lake e data source (AWS CLI) | criados |
| Primeiro push | validar e apply passaram; **sync falhou** (data source não estava pronto) |
| Data source recriado, modo `sync` | tabela publicada (`added=1`) |
| Modo `completo` | nada a alterar; sync com `unchanged=1` (idempotente) |
| Modo `plan` | passou, sem executar o sync |

### Problemas encontrados e corrigidos

| Problema | Correção |
|---|---|
| Sintaxe inválida em `tabelas_test.rego` impedia o conftest de carregar as políticas | regra de teste reescrita |
| O DataZone não cria o data source antes de o database existir (`FAILED_CREATION`) | ordem ajustada no passo a passo; o código não mudou |

## CodeBuild na AWS (11/12/2026)

Estágios executados direto no CodeBuild, antes de autorizar a conexão com o GitHub:

| Estágio | Resultado |
|---|---|
| Validar | testes, políticas e Checkov passaram |
| Apply | nenhuma alteração |
| SyncDataZone | tabela publicada (`unchanged=1`) |
| Origem: PublicarDataZone | metadados gravados no asset `vendas`, revisão nova publicada |
| Origem: execução repetida | `sem mudança`, nenhuma revisão criada |

## 4. O que não é testado

- Deploy a partir de um repositório criado por issue.
- Os pipelines disparados por push no CodePipeline (os estágios foram testados direto no CodeBuild).
- Acesso entre duas contas AWS diferentes.
- Aprovação manual antes do `apply`.
- Os bloqueios por `lifecycle precondition` do Terraform (as mesmas regras são testadas pelo OPA).
- Falha real de um data source run no DataZone (testada só com a AWS simulada).
