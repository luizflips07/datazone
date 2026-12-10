# Variáveis do projeto

Todas as variáveis, organizadas por ferramenta e **na ordem em que são criadas** num ambiente novo.
Para os comandos completos de instalação, veja [COMO_EXECUTAR.md](COMO_EXECUTAR.md).

**Validado** na coluna de valores significa que o código recusa um valor errado. Quando não há validação,
o erro só aparece mais tarde, na execução.

## Ordem de criação

| # | Onde | O que se define | De onde vem o valor |
|---|---|---|---|
| 1 | [`config.yaml`](#1-configyaml) | nomes, região, database, tags | você escolhe |
| 2 | [Criação do DataZone](#2-criação-do-datazone-powershell) | IDs do domínio, projeto e data source | a AWS gera |
| 3 | [`infra/governance`](#3-terraform-infragovernance) | role de sync | você informa a conta; o Terraform devolve o ARN |
| 4 | [`infra/github_oidc`](#4-terraform-infragithub_oidc) | roles do pipeline e chave KMS | você informa o repositório; o Terraform devolve os ARNs |
| 5 | [GitHub](#5-github-variável-e-secrets) | variável e secrets | passos anteriores |
| 6 | [Workflows](#6-github-actions-workflows) | entrada manual e variáveis de ambiente | o GitHub monta na execução |
| 7 | [`infra/producer` e módulo](#7-terraform-infraproducer) | tabelas | você escreve nos arquivos `.tf` |
| 8 | [Script de sync](#8-script-de-sync-scriptsdatazone_syncpy) | variáveis de ambiente | o workflow entrega |
| 9 | [Scripts de teste](#9-scripts-de-teste-testes) | parâmetros | você passa na linha de comando |

> O DataZone só cria o **data source** depois que o database existe no Glue, ou seja, depois do primeiro deploy.
> Até lá, use um valor provisório no secret `DATAZONE_DATA_SOURCE_ID`.

---

## 1. `config.yaml`

Arquivo na raiz, versionado no Git. **Não coloque aqui** contas, ARNs, IDs ou nomes reais de bucket.

| Variável | O que faz | Valores aceitos | Não aceitos | Usada por |
|---|---|---|---|---|
| `project` | Prefixo das roles, do alias KMS e do caminho do state | Letras, números, `-` e `_`, **sem aspas**. Até 50 caracteres (limite do nome de role) | Espaços, acentos, pontos, valor entre aspas (o `deploy.yml` não lê) | `deploy.yml`, `github_oidc`, `governance`, `producer` |
| `environment` | Tag `environment` nos recursos do Glue | Texto livre, ex.: `dev`, `prod` | | `producer` |
| `region` | Região de todos os recursos | Código de região AWS, ex.: `sa-east-1`. Deve ser **igual** à variável `AWS_REGION` do GitHub | Nome por extenso (`São Paulo`) | Terraform e script de sync |
| `glue.database` | Nome do database criado no Glue | Minúsculas, números e `_` | `-`, espaços, acentos | `producer`, `github_oidc`, `testes_aws.ps1` |
| `glue.data_bucket` | Bucket dos dados, usado só se `data_bucket` vier vazio | Nome de bucket, sem `s3://` | O exemplo `meu-datalake-paraguai-001` é **recusado** no apply (validado) | `producer` |
| `sync.timeout_seconds` | Tempo máximo esperando o DataZone | Número inteiro positivo, até `2100` (o job é cortado em 40 minutos) | Texto | script de sync |
| `sync.poll_seconds` | Intervalo entre as consultas de andamento | Número positivo, menor que o timeout | Texto, negativo | script de sync |
| `tags.*` | Tags aplicadas aos recursos AWS | Pares `chave: "valor"` | As chaves `project`, `managed-by` e `layer` são sobrescritas pelo Terraform | todos os stacks |

---

## 2. Criação do DataZone (PowerShell)

Variáveis temporárias dos comandos de [CRIAR_DOMINIO_PROJETO.md](CRIAR_DOMINIO_PROJETO.md). Valem só no terminal aberto.
Quem cria pelo console da AWS não precisa delas.

| Ordem | Variável | O que guarda | Como é criada |
|---|---|---|---|
| 1 | `$REGIAO` | Região | você define (`sa-east-1`) |
| 2 | `$BUCKET_DADOS` | Bucket dos dados | você define |
| 3 | `$CONTA` | ID da conta AWS | `aws sts get-caller-identity` |
| 4 | `$PASTA` | Pasta temporária dos arquivos JSON | `$env:TEMP\datazone-setup` |
| 5 | `$DOMINIO` | **ID do domínio** → secret `DATAZONE_DOMAIN_ID` | `aws datazone create-domain` |
| 6 | `$ROLE_ACESSO` | Nome da role de acesso ao Glue | montado: `AmazonDataZoneGlueManageAccessRole-<região>-<domínio>` |
| 7 | `$BLUEPRINT` | ID do blueprint `DefaultDataLake` | `aws datazone list-environment-blueprints` |
| 8 | `$PROJETO` | ID do projeto | `aws datazone create-project` |
| 9 | `$PERFIL` | ID do perfil de ambiente | `aws datazone create-environment-profile` |
| 10 | `$AMBIENTE` | ID do ambiente | `aws datazone create-environment` |
| 11 | `$DATABASE` | Nome do database | você define; **igual** a `glue.database` |
| 12 | `$DATA_SOURCE` | **ID do data source** → secret `DATAZONE_DATA_SOURCE_ID` | `aws datazone create-data-source` |

---

## 3. Terraform `infra/governance`

Arquivo: `infra/governance/main.tf`. Aplicado à mão, uma vez, na conta de **governança**.

### Entrada

| Variável | Obrigatória | O que faz | Valores aceitos | Não aceitos |
|---|---|---|---|---|
| `producer_account_id` | Sim | Conta cuja role de sync poderá assumir a role criada aqui | Exatamente 12 dígitos (validado) | Com hífens ou espaços, ARN |

```powershell
terraform apply -var="producer_account_id=<12 dígitos>"
```

### Calculadas (`locals`)

| Nome | Conteúdo |
|---|---|
| `cfg` | `config.yaml` lido |
| `partition` | partição AWS (`aws`) |
| `producer_sync_role` | ARN `.../role/gha-<project>-sync` da conta produtora |

### Saída

| Output | O que é | Para onde vai |
|---|---|---|
| `sync_role_arn` | Role `<project>-datazone-sync` | secret `DATAZONE_SYNC_ROLE_ARN` e variável `datazone_sync_role_arn` do passo 4 |

---

## 4. Terraform `infra/github_oidc`

Arquivo: `infra/github_oidc/main.tf`. Aplicado à mão, uma vez, na conta **produtora**.

### Entradas

| Variável | Obrigatória | Padrão | O que faz | Valores aceitos | Não aceitos |
|---|---|---|---|---|---|
| `github_repository` | Sim | | Repositório autorizado a usar as roles | `dono/repositorio` (validado) | Curinga `*`, URL completa |
| `github_subject_prefix` | Não | `""` | Para repositório com *subject imutável* | vazio ou `repo:<dono>@<id>/<repo>@<id>` (validado) | Curinga `*`, IDs não numéricos |
| `state_bucket` | Sim | | Bucket do state, já existente | Nome do bucket; o mesmo do secret `TFSTATE_BUCKET` | `s3://...`, ARN |
| `datazone_sync_role_arn` | Sim | | Role que o pipeline pode assumir na governança | ARN: output `sync_role_arn` do **passo 3** | O `sync_role_arn` do passo 4 |
| `create_oidc_provider` | Não | `true` | Cria o provedor OIDC do GitHub | `true`; `false` se a conta já tem um | |
| `encrypt_glue_catalog` | Não | `false` | Criptografa o Data Catalog com a chave KMS | `true` ou `false`. Atenção: `true` vale para a **conta inteira** na região | |

### Calculadas (`locals`)

| Nome | Conteúdo |
|---|---|
| `cfg`, `project`, `region`, `glue_db` | lidos do `config.yaml` |
| `account`, `partition` | descobertos pela credencial em uso |
| `arn`, `here` | pedaços usados para montar os ARNs |
| `state_key` | `<project>/producer.tfstate` |
| `subject` | `github_subject_prefix`, ou `repo:<github_repository>` |
| `provider_arn` | ARN do provedor OIDC (criado ou existente) |
| `environments` | `producer` → `producer-prod`; `sync` → `datazone-sync` |

### Saídas

| Output | O que é | Secret no GitHub |
|---|---|---|
| `producer_role_arn` | Role `gha-<project>-producer` | `PRODUCER_DEPLOY_ROLE_ARN` |
| `sync_role_arn` | Role `gha-<project>-sync` | `PRODUCER_SYNC_ROLE_ARN` |
| `kms_key_arn` | Chave KMS `alias/<project>` | `TFSTATE_KMS_KEY_ARN` |

> **Cuidado:** os passos 3 e 4 têm um output chamado `sync_role_arn`, e são **roles diferentes**.
> O do passo 3 vai em `DATAZONE_SYNC_ROLE_ARN`; o do passo 4, em `PRODUCER_SYNC_ROLE_ARN`.

### Backend dos stacks manuais

Passado com `-backend-config` no `terraform init`:

| Chave | `governance` | `github_oidc` |
|---|---|---|
| `bucket` | bucket de state da governança | bucket de state da produtora |
| `key` | `datazone-sync/governance.tfstate` | `github-oidc/datazone.tfstate` |
| `region` | região | região |
| `encrypt`, `use_lockfile` | `true` | `true` |

---

## 5. GitHub: variável e secrets

Criados com a GitHub CLI ou em **Settings → Secrets and variables → Actions** e **Settings → Environments**.
Os environments `producer-prod` e `datazone-sync` precisam existir antes.

| Ordem | Nome | Tipo | Onde fica | O que é | Valor aceito | De onde vem |
|---|---|---|---|---|---|---|
| 1 | `AWS_REGION` | variável | repositório | Região do pipeline | ex.: `sa-east-1`, igual a `region` | `config.yaml` |
| 2 | `TFSTATE_BUCKET` | secret | repositório | Bucket do state | nome, sem `s3://` | você criou |
| 3 | `DATA_BUCKET` | secret | repositório | Bucket dos dados | nome, sem `s3://` | você criou |
| 4 | `PRODUCER_DEPLOY_ROLE_ARN` | secret | `producer-prod` | Role do apply | `arn:aws:iam::<conta>:role/gha-<project>-producer` | passo 4 |
| 5 | `TFSTATE_KMS_KEY_ARN` | secret | `producer-prod` | Chave que criptografa o state | `arn:aws:kms:<região>:<conta>:key/<id>` | passo 4 |
| 6 | `PRODUCER_SYNC_ROLE_ARN` | secret | `datazone-sync` | Role do sync na produtora | `arn:aws:iam::<conta>:role/gha-<project>-sync` | passo 4 |
| 7 | `DATAZONE_SYNC_ROLE_ARN` | secret | `datazone-sync` | Role do sync na governança | `arn:aws:iam::<conta>:role/<project>-datazone-sync` | passo 3 |
| 8 | `DATAZONE_DOMAIN_ID` | secret | `datazone-sync` | Domínio do DataZone | ID que começa com `dzd` (não o nome) | passo 2 |
| 9 | `DATAZONE_DATA_SOURCE_ID` | secret | `datazone-sync` | Data source do Glue | ID (não o nome) | passo 2, após o primeiro deploy |

```powershell
gh variable set AWS_REGION --body "sa-east-1"
```

```powershell
gh secret set DATA_BUCKET --body "<nome do bucket>"
```

```powershell
gh secret set DATAZONE_DOMAIN_ID --env datazone-sync --body "<id do domínio>"
```

Um secret cadastrado no environment errado chega **vazio** ao job.

### Secret do clone por issue

| Nome | Tipo | Onde fica | O que é | Valor aceito |
|---|---|---|---|---|
| `CLONE_TOKEN` | secret | repositório de origem | Token que cria e configura o repositório novo | Token pessoal do GitHub: *fine-grained* com Administration, Contents, Workflows, Secrets, Variables e Environments (leitura e escrita), ou *classic* com `repo` e `workflow` |

No repositório criado por issue, todas as variáveis e secrets da tabela acima são cadastrados automaticamente.

Os campos do formulário da issue e as regras de cada um estão em [CLONE_POR_ISSUE.md](CLONE_POR_ISSUE.md).

---

## 6. GitHub Actions (workflows)

### `.github/workflows/deploy.yml`

| Variável | Job | O que faz | Valores | Origem |
|---|---|---|---|---|
| `inputs.modo` | todos | Escolhe as etapas da execução manual | `completo` (padrão), `plan`, `sync`. Outros são recusados. Vazio no push, que roda tudo | tela **Run workflow** ou `-f modo=` |
| `TF_VAR_data_bucket` | `apply` | Entrega o bucket à variável `data_bucket` do Terraform | nome de bucket | `secrets.DATA_BUCKET` |
| `KMS_KEY_ARN` | `apply` | Chave usada no `terraform init` | ARN | `secrets.TFSTATE_KMS_KEY_ARN` |
| `PROJECT` | `apply` | Monta o caminho do state | texto | lido de `project` no `config.yaml` |
| `DATAZONE_DOMAIN_ID` | `sync-datazone` | Entrada do script | ID | secret de mesmo nome |
| `DATAZONE_DATA_SOURCE_ID` | `sync-datazone` | Entrada do script | ID | secret de mesmo nome |

### `.github/workflows/validate.yml`

Não usa secrets nem acessa a AWS.

| Variável | O que faz | Valor |
|---|---|---|
| `CONFTEST` | Comando que roda o conftest em Docker | fixo, versão `v0.56.0` |
| `matrix.stack` | Repete a validação do Terraform | `producer`, `governance`, `github_oidc` |

---

## 7. Terraform `infra/producer`

Aplicado pelo pipeline.

### `infra/producer/main.tf`

| Variável | Padrão | O que faz | Valores aceitos | Não aceitos |
|---|---|---|---|---|
| `data_bucket` | `""` | Bucket dos dados. Vazio usa `glue.data_bucket` | nome de bucket | o exemplo `meu-datalake-paraguai-001` (validado) |

`local.cfg` é o `config.yaml` lido; `local.data_bucket` é o bucket que vale depois da regra acima.

### Módulo `infra/modules/glue_table/main.tf`

São as variáveis preenchidas em cada arquivo `infra/producer/tabela_<nome>.tf`.
"OPA" é a checagem de `policy/tabelas.rego`, na etapa validar; "Terraform" é a checagem no apply.

| Variável | Obrigatória | O que faz | Valores aceitos | Não aceitos | Quem barra |
|---|---|---|---|---|---|
| `source` | Sim | Módulo usado | `../modules/glue_table` | outro módulo, ou `resource "aws_glue_catalog_table"` direto | OPA |
| `database_name` | Sim | Database da tabela | `aws_glue_catalog_database.this.name` | | |
| `name` | Sim | Nome da tabela | começa com letra minúscula; minúsculas, números e `_` | `Vendas`, `vendas-py`, `1vendas` | Terraform |
| `location` | Sim | Pasta dos dados no S3 | `s3://${local.data_bucket}/<pasta>/` | | |
| `metadata.description` | Sim | Descrição da tabela | texto | vazio | OPA e Terraform |
| `metadata.owner` | Sim | Dono dos dados | texto | vazio | OPA e Terraform |
| `metadata.domain` | Sim | Área de negócio | texto | vazio | OPA e Terraform |
| `metadata.classification` | Sim | Nível de sigilo | `public`, `internal`, `confidential`, `restricted` | qualquer outro, ex.: `secreta`, `Public` | OPA e Terraform |
| `columns` | Sim | Colunas: `name`, `type`, `comment` | ao menos uma; todas com `comment` | lista vazia, `comment` vazio | OPA e Terraform |
| `partition_keys` | Não (`[]`) | Colunas de partição, mesmo formato | todas com `comment` | `comment` vazio | OPA e Terraform |

Em `type`, use tipos do Glue/Hive: `string`, `int`, `bigint`, `double`, `boolean`, `date`, `timestamp`,
`decimal(18,2)`. O código não valida o tipo.

O módulo grava os metadados como parâmetros da tabela (`data_owner`, `data_domain`, `data_classification`)
e devolve o output `arn`. O formato é sempre Parquet.

---

## 8. Script de sync `scripts/datazone_sync.py`

| Variável de ambiente | Obrigatória | O que faz | Se faltar |
|---|---|---|---|
| `DATAZONE_DOMAIN_ID` | Sim | Domínio onde o run é iniciado | o script termina com erro |
| `DATAZONE_DATA_SOURCE_ID` | Sim | Data source que será executado | o script termina com erro |

Do `config.yaml` ele lê `region`, `sync.timeout_seconds` e `sync.poll_seconds`.
A credencial AWS vem do ambiente (no pipeline, da role de sync).

```powershell
$env:DATAZONE_DOMAIN_ID = "<id do domínio>"
```

---

## 9. Scripts de teste `testes/`

### `testes_locais.ps1` (não acessa a AWS)

| Parâmetro | Padrão | O que faz | Valores |
|---|---|---|---|
| `-Instalar` | desligado | Cria o `.venv`, instala as ferramentas e baixa o conftest em `.tools` | presente ou ausente |
| `-Python` | `.venv`, senão o do sistema | Qual Python usar | caminho do executável |
| `-Conftest` | `.tools`, senão o do PATH, senão Docker | Qual conftest usar | caminho do executável |
| `-PluginDir` | vazio | Providers do Terraform já baixados | caminho da pasta |

### `testes_aws.ps1` (usa AWS e GitHub)

| Parâmetro | Obrigatório | Padrão | O que faz | Valores |
|---|---|---|---|---|
| `-DomainId` | Sim | | Domínio do DataZone | ID do domínio |
| `-Repo` | Sim, exceto com `-SemPipeline` | | Repositório do pipeline | `dono/repositorio` |
| `-DataSourceId` | Não | | Também testa o data source | ID |
| `-Region` | Não | `sa-east-1` | Região | código de região |
| `-Database` | Não | `glue.database` | Database a conferir | nome |
| `-Tabela` | Não | `vendas` | Tabela a conferir | nome |
| `-Modos` | Não | `plan,sync,completo` | Modos do pipeline a disparar | só `plan`, `sync`, `completo` (validado). `completo` faz apply de verdade |
| `-SemPipeline` | Não | desligado | Só consulta a AWS | presente ou ausente |
| `-TimeoutMinutos` | Não | `20` | Espera máxima por execução | número inteiro |
