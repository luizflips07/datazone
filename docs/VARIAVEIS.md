# Variáveis do projeto

Todas as variáveis, organizadas por ferramenta e **na ordem em que são criadas** num ambiente novo.
Para os comandos completos de instalação, veja [COMO_EXECUTAR.md](COMO_EXECUTAR.md).

**Validado** na coluna de valores significa que o código recusa um valor errado. Quando não há validação,
o erro só aparece mais tarde, na execução.

## Ordem de criação

| # | Onde | O que se define | De onde vem o valor |
|---|---|---|---|
| 1 | [`config.yaml`](#1-configyaml) | nome do projeto, região, tags | você escolhe |
| 2 | [Criação do DataZone](#2-criação-do-datazone-powershell) | IDs do domínio, projeto e data source | a AWS gera |
| 3 | [`infra/governance`](#3-terraform-infragovernance) | role de publicação | você informa a conta; o Terraform devolve o ARN |
| 4 | [`infra/github_oidc`](#4-terraform-infragithub_oidc) | role do deploy e chave KMS | você informa o repositório; o Terraform devolve os ARNs, que você cola no `config.yaml` |
| 5 | [GitHub](#5-github-variável-e-secrets) | variável e secrets | passos anteriores |
| 6 | [`cadastrados/`](#6-cadastrados) | um arquivo por database | você escreve |
| 7 | [`infra/pipeline`](#7-terraform-infrapipeline) | pipelines e projetos CodeBuild | arquivos de `cadastrados/` e secrets |
| 8 | [Workflows](#8-github-actions-workflows) | entrada manual e variáveis de ambiente | o GitHub monta na execução |
| 9 | [Script de publicação](#9-script-de-publicação-scriptspublicar_metadadospy) | variáveis de ambiente | o CodeBuild entrega |
| 10 | [Scripts de teste](#10-scripts-de-teste-testes) | parâmetros | você passa na linha de comando |

---

## 1. `config.yaml`

Arquivo na raiz, versionado no Git. **Não coloque aqui** contas, ARNs ou nomes reais de bucket.

| Variável | O que faz | Valores aceitos | Não aceitos | Usada por |
|---|---|---|---|---|
| `project` | Prefixo das roles, do alias KMS, dos pipelines e do caminho do state | Letras, números, `-` e `_`, **sem aspas**. Até 50 caracteres (limite do nome de role) | Espaços, acentos, pontos, valor entre aspas (o `deploy.yml` não lê) | `deploy.yml`, `github_oidc`, `governance`, `pipeline` |
| `environment` | Informativo | Texto livre, ex.: `dev`, `prod` | | |
| `region` | Região de todos os recursos | Código de região AWS, ex.: `us-east-1`. Deve ser **igual** à variável `AWS_REGION` do GitHub | Nome por extenso (`São Paulo`) | Terraform e scripts |
| `datazone.domain_id` | Publica num DataZone que já existe; o deploy não cria nada nele | ID `dzd-...`; vazio (padrão) = o deploy cria o catálogo | Domínio de outra conta ou região | `provisionar_catalogo.py`, `pipeline` |
| `datazone.project_id` | Projeto do DataZone existente | ID do projeto ou vazio (descoberto pelo database) | Preenchido sem `domain_id` | `pipeline` |
| `datazone.filtro_dado_pessoal` | Cria o filtro `without_personal_data` nos assets com coluna pessoal (ver [CODEPIPELINE.md](CODEPIPELINE.md)) | `true` ou `false` (padrão) | Texto, `"true"` entre aspas | script de publicação |
| `buckets.state` | Bucket do state. Existe: usado como está; não existe: criado | Nome de bucket; vazio = secret `TFSTATE_BUCKET` ou `<project>-state-<conta>-<região>` | De outra conta ou região | `buckets.py`, `deploy.yml`, `github_oidc` |
| `buckets.artifacts` | Bucket de artefatos do CodePipeline, mesma regra | Vazio = `<project>-artifacts-<conta>-<região>`. Um bucket existente precisa ter versionamento | De outra conta ou região | `buckets.py`, `pipeline`, `github_oidc` |
| `buckets.data` | Bucket do data lake do ambiente DataZone, mesma regra | Vazio = `<project>-data-<conta>-<região>` | De outra conta ou região | `provisionar_catalogo.py`, `github_oidc` |
| `sync.timeout_seconds` | Tempo máximo esperando o data source run do DataZone | Número inteiro positivo, até `2100` (o job é cortado em 40 minutos) | Texto | script de publicação |
| `sync.poll_seconds` | Intervalo entre as consultas de andamento | Número positivo, menor que o timeout | Texto, negativo | script de publicação |
| `github_oidc.infra_role_arn` | Role que o deploy assume | ARN `arn:aws:iam::<conta>:role/gha-<project>-infra`, saída `infra_role_arn` de `infra/github_oidc`. Vazio faz o deploy falhar logo no início | `deploy.yml` |
| `github_oidc.kms_key_arn` | Chave que criptografa o state | ARN `arn:aws:kms:<região>:<conta>:key/<id>`, saída `kms_key_arn` | `deploy.yml` |
| `tags.*` | Tags aplicadas aos recursos AWS | Pares `chave: "valor"` | As chaves `project`, `managed-by` e `layer` são sobrescritas pelo Terraform | todos os stacks |

---

## 2. Criação do DataZone (PowerShell)

Variáveis temporárias dos comandos de [CRIAR_DOMINIO_PROJETO.md](CRIAR_DOMINIO_PROJETO.md). Valem só no terminal aberto.
Quem cria pelo console da AWS não precisa delas.

| Ordem | Variável | O que guarda | Como é criada |
|---|---|---|---|
| 1 | `$REGIAO` | Região | você define (`us-east-1`) |
| 2 | `$BUCKET_DADOS` | Bucket dos dados do DataZone | você define |
| 3 | `$CONTA` | ID da conta AWS | `aws sts get-caller-identity` |
| 4 | `$PASTA` | Pasta temporária dos arquivos JSON | `$env:TEMP\datazone-setup` |
| 5 | `$DOMINIO` | **ID do domínio** (o deploy o encontra pelo nome) | `aws datazone create-domain` |
| 6 | `$ROLE_ACESSO` | Nome da role de acesso ao Glue | montado: `AmazonDataZoneGlueManageAccessRole-<região>-<domínio>` |
| 7 | `$BLUEPRINT` | ID do blueprint `DefaultDataLake` | `aws datazone list-environment-blueprints` |
| 8 | `$PROJETO` | **ID do projeto** (a role de publicação precisa ser membro) | `aws datazone create-project` |
| 9 | `$PERFIL` | ID do perfil de ambiente | `aws datazone create-environment-profile` |
| 10 | `$AMBIENTE` | ID do ambiente | `aws datazone create-environment` |
| 11 | `$DATABASE` | Nome do database a publicar | você define; **igual** a `glue_database` |
| 12 | `$DATA_SOURCE` | **ID do data source** (descoberto pelo database) | `aws datazone create-data-source` |

---

## 3. Terraform `infra/governance`

Arquivo: `infra/governance/main.tf`. Aplicado à mão, uma vez, na conta de **governança**.

### Entrada

| Variável | Obrigatória | O que faz | Valores aceitos | Não aceitos |
|---|---|---|---|---|
| `producer_account_id` | Sim | Conta cuja role de publicação poderá assumir a role criada aqui | Exatamente 12 dígitos (validado) | Com hífens ou espaços, ARN |

```powershell
terraform apply -var="producer_account_id=<12 dígitos>"
```

### Calculadas (`locals`)

| Nome | Conteúdo |
|---|---|
| `cfg` | `config.yaml` lido |
| `partition` | partição AWS (`aws`) |
| `producer_roles` | ARN `.../role/<project>-codebuild-publish` da conta produtora, a única que pode assumir a role |

### Saída

| Output | O que é | Para onde vai |
|---|---|---|
| `sync_role_arn` | Role `<project>-datazone-sync` | informativo (o deploy a encontra pelo nome) |

---

### Parâmetros do SSM (criados pelo deploy)

Gravados por `scripts/provisionar_catalogo.py` e lidos pelo `infra/pipeline` com `data "aws_ssm_parameter"`:

| Parâmetro | Conteúdo | Vira |
|---|---|---|
| `/<project>/datazone/domain_id` | ID do domínio `<project>` | `DATAZONE_DOMAIN_ID` do CodeBuild |
| `/<project>/datazone/project_id` | ID do projeto `datazone.project` | `DATAZONE_PROJECT_ID` |
| `/<project>/datazone/data_source/<origem>` | ID do data source `glue-<origem>` | `DATAZONE_DATA_SOURCE_ID` |

A role de sincronização (`DATAZONE_SYNC_ROLE_ARN`) é montada como `<project>-datazone-sync` na conta do deploy. Um arquivo de
`cadastrados/` com `datazone_project`, `datazone_project_id` ou `datazone_data_source_id` tem prioridade sobre o SSM.

## 4. Terraform `infra/github_oidc`

Arquivo: `infra/github_oidc/main.tf`. Aplicado à mão, uma vez, na conta **produtora**.

### Entradas

| Variável | Obrigatória | Padrão | O que faz | Valores aceitos | Não aceitos |
|---|---|---|---|---|---|
| `github_repository` | Sim | | Repositório autorizado a usar a role | `dono/repositorio` (validado) | Curinga `*`, URL completa |
| `github_subject_prefix` | Não | `""` | Para repositório com *subject imutável* | vazio ou `repo:<dono>@<id>/<repo>@<id>` (validado) | Curinga `*`, IDs não numéricos |
| `state_bucket` | Não | do `config.yaml` | Bucket do state, já existente | Nome do bucket; o mesmo do secret `TFSTATE_BUCKET` | `s3://...`, ARN |

### Calculadas (`locals`)

| Nome | Conteúdo |
|---|---|
| `cfg`, `project`, `region` | lidos do `config.yaml` |
| `account`, `partition` | descobertos pela credencial em uso |
| `arn` | pedaço usado para montar os ARNs |
| `state_key` | `<project>/pipeline.tfstate`, o único objeto do state que a role pode escrever |
| `state_bucket`, `artifacts_bucket`, `data_bucket` | nomes dos buckets que a role pode acessar |
| `subject` | `github_subject_prefix`, ou `repo:<github_repository>` |
| `oidc_existing`, `create_provider` | resultado da consulta `scripts/oidc_provider.py`: se o provedor já existe e se foi criado por este projeto (tag `project`). Existe de outro projeto: usa o existente; não existe ou é deste projeto: cria e gerencia |
| `provider_arn` | ARN do provedor OIDC (criado ou existente) |
| `environments` | `infra` → `infra-prod` |

### Saídas

| Output | O que é | Para onde vai |
|---|---|---|
| `infra_role_arn` | Role `gha-<project>-infra` | `config.yaml`: `github_oidc.infra_role_arn` |
| `kms_key_arn` | Chave KMS `alias/<project>` | `config.yaml`: `github_oidc.kms_key_arn` |
| `oidc_provider_arn` | Provedor OIDC usado | informativo |
| `config_yaml` | Trecho pronto para colar | `terraform output -raw config_yaml` |

A role `infra` só tem permissões `Allow`: state, roles `<project>-*`, pipelines e projetos `<project>-*`, conexão do
GitHub, buckets `<project>-artifacts-*` e chaves KMS. Não tem acesso a Glue, DataZone nem dados.

### Backend dos stacks manuais

Passado com `-backend-config` no `terraform init`:

| Chave | `governance` | `github_oidc` |
|---|---|---|
| `bucket` | bucket de state da governança | bucket de state da produtora |
| `key` | `<project>/governance.tfstate` (o deploy; à mão, qualquer key) | `github-oidc/datazone.tfstate` |
| `region` | região | região |
| `encrypt`, `use_lockfile` | `true` | `true` |

---

## 5. GitHub: variável e secrets

Criados com a GitHub CLI ou em **Settings → Secrets and variables → Actions** e **Settings → Environments**.
Tudo fica no nível do **repositório**. O environment `infra-prod` guarda só a regra de aprovação, e precisa existir antes.

| Ordem | Nome | Tipo | Onde fica | O que é | Valor aceito | De onde vem |
|---|---|---|---|---|---|---|
| 1 | `AWS_REGION` | variável | repositório | Região do deploy | ex.: `us-east-1`, igual a `region` | `config.yaml` |
| 2 | `TFSTATE_BUCKET` | secret (opcional) | repositório | Bucket do state, se `buckets.state` estiver vazio | nome, sem `s3://` | você criou |
| 3 | `CONNECTION_ARN` | secret (opcional) | repositório | Conexão com o GitHub já existente | ARN de conexão. Vazio = o deploy cria uma | console AWS |
| 4 | `DATAZONE_DONOS` | variável (opcional) | repositório | Pessoas que viram donas do projeto no DataZone e podem aprovar assinaturas | Nomes de usuário IAM ou ARNs de usuário/role, separados por vírgula. Vazio = ninguém. Retirar um nome não remove o acesso | console IAM |

```powershell
gh variable set AWS_REGION --body "us-east-1"
```

Se um secret de mesmo nome existir também no environment, o do environment vale: não crie duplicados.

---

## 6. `cadastrados/`

Um arquivo `cadastrados/<origem>.yaml` por database. O nome do arquivo (sem `.yaml`) é o nome da origem: até 30
caracteres, minúsculas, números e hífen. Arquivos `.example` são ignorados. Validado por `scripts/validar_cadastrados.py`,
pelas regras OPA de `policy/cadastrados.rego` e pelo Terraform.

| Campo | Obrigatório | Padrão | O que faz | Valores aceitos | Não aceitos |
|---|---|---|---|---|---|
| `repositorio` | Sim | | Repositório que dispara o pipeline | `dono/repositorio` | URL, curinga |
| `branch` | Não | `main` | Branch observada | nome da branch | |
| `glue_database` | Sim | | Database Glue com as tabelas | nome de database existente | |
| `glue_database_visao` | Não | vazio | Database das views tipadas | nome de database existente | |
| `glue_regiao` | Não | `region` do `config.yaml` | Região do Glue | código de região | |
| `tabela_prefixo` | Não | vazio | Tabela Glue = `<prefixo><table_name>` | texto | |
| `datazone_project` | Não | descoberto | Nome do projeto; desempata quando mais de um data source inclui o database | nome exato do projeto | ID, valor de exemplo (`xxxx`) |
| `datazone_project_id` | Não | descoberto | Projeto dono do data source (fixa o projeto) | ID | nome, valor de exemplo (`xxxx`) |
| `datazone_data_source_id` | Não | descoberto | Data source Glue (fixa o data source; exige o projeto) | ID | nome, valor de exemplo (`xxxx`) |
| `owner`, `domain` | Não | vazio | Usados quando o arquivo da tabela não informa | texto | |
| `classification` | Não | vazio | Idem | `public`, `internal`, `confidential`, `restricted` | qualquer outro |

Dois arquivos não podem ter o mesmo repositório, branch, database e região. Qualquer outro campo é recusado.

---

## 7. Terraform `infra/pipeline`

Aplicado pelo workflow `deploy` (ou à mão). State: `<project>/pipeline.tfstate`.

| Variável | Obrigatória | Padrão | O que faz | Valores aceitos |
|---|---|---|---|---|
| `repositorio_datazone` | Sim | | Este repositório, de onde o CodeBuild baixa o código | `dono/repositorio` (validado). No deploy: `github.repository` |
| `branch` | Não | `main` | Branch deste repositório | nome da branch |
| `connection_arn` | Não | `""` | Conexão com o GitHub já existente | ARN; vazio = cria uma |
| `datazone_domain_id` | Sim | | Domínio do DataZone | ID `dzd-...` |
| `datazone_sync_role_arn` | Sim | | Role que o CodeBuild assume na governança | output `sync_role_arn` de `infra/governance` |

Os databases e os repositórios **não** são variáveis: vêm dos arquivos de `cadastrados/`.

Para cada arquivo, o Terraform cria `<project>-source-<origem>` (CodePipeline) e o projeto CodeBuild de mesmo nome.
Os demais recursos são únicos: conexão, chave KMS, bucket de artefatos e as roles `<project>-codebuild-publish` e
`<project>-codepipeline`.

Saídas: `connection_arn`, `pipelines`, `codebuild_publicar_role_arn`.

---

## 8. GitHub Actions (workflows)

### `.github/workflows/deploy.yml`

| Variável | Job | O que faz | Valores | Origem |
|---|---|---|---|---|
| `inputs.modo` | `apply` | Escolhe a execução manual | `completo` (padrão), `plan`. Outros são recusados. Vazio no push, que aplica | tela **Run workflow** ou `-f modo=` |
| `TF_VAR_repositorio_datazone` | `apply` | Variável `repositorio_datazone` | `dono/repositorio` | `github.repository` |
| `TF_VAR_connection_arn` | `apply` | Variável `connection_arn` | ARN ou vazio | `secrets.CONNECTION_ARN` |
| `role`, `kms` (passo `cfg`) | `apply` | Role assumida e chave usada no `terraform init` | ARN | `github_oidc` do `config.yaml` |
| `KMS_KEY_ARN` | `apply` | Chave usada no `terraform init` | ARN | passo `cfg` |
| `PROJECT` | `apply` | Monta o caminho do state | texto | lido de `project` no `config.yaml` |

### `.github/workflows/validate.yml`

Não usa secrets nem acessa a AWS.

| Variável | O que faz | Valor |
|---|---|---|
| `CONFTEST` | Comando que roda o conftest em Docker | fixo, versão `v0.56.0` |
| `matrix.stack` | Repete a validação do Terraform | `governance`, `github_oidc`, `pipeline` |

---

## 9. Script de publicação `scripts/publicar_metadados.py`

Roda no CodeBuild (`pipeline/origem.yml`). Os valores vêm do arquivo de `cadastrados/` pelo Terraform.

| Variável de ambiente | Obrigatória | O que faz | Origem |
|---|---|---|---|
| `ARTIFACT_ORIGEM` | Sim | Nome do artefato do repositório de origem (`origem_<origem>`); o buildspec usa para achar `CODEBUILD_SRC_DIR_<artefato>` e define `ORIGEM_DIR` | Terraform |
| `ORIGEM_NOME`, `ORIGEM_DIR` | Sim | Nome da origem e pasta do repositório baixado | nome do arquivo; o buildspec |
| `GLUE_DATABASE` | Sim | Database lido | `glue_database` |
| `GLUE_DATABASE_VISAO` | Não | Database das views | `glue_database_visao` |
| `GLUE_REGIAO` | Não | Região do Glue | `glue_regiao` |
| `TABELA_PREFIXO` | Não | Prefixo da tabela Glue | `tabela_prefixo` |
| `PADRAO_OWNER`, `PADRAO_DOMAIN`, `PADRAO_CLASSIFICATION` | Não | Valores padrão dos metadados | `owner`, `domain`, `classification` |
| `DATAZONE_DOMAIN_ID` | Sim | Domínio | `datazone_domain_id` |
| `DATAZONE_PROJECT` | Não | Nome do projeto | `datazone_project` |
| `DATAZONE_PROJECT_ID` | Não | Projeto fixo | `datazone_project_id` |
| `DATAZONE_DATA_SOURCE_ID` | Não | Data source fixo | `datazone_data_source_id` |

Sem `DATAZONE_PROJECT_ID`/`DATAZONE_DATA_SOURCE_ID`, `datazone_sync.resolve` procura o data source Glue cujo filtro inclui `GLUE_DATABASE` (a role de publicação precisa de `ListProjects`, `ListDataSources` e `GetDataSource`, dados pelo `infra/governance`).
| `DATAZONE_SYNC_ROLE_ARN` | Não | Role assumida na governança; vazio = a sua credencial (execução manual) | `datazone_sync_role_arn` |
| `ESPERA_GLUE_SEGUNDOS` | Não | Espera pelas tabelas no Glue (padrão `1800`) | opcional |

Do `config.yaml` ele lê `region`, `sync.timeout_seconds` e `sync.poll_seconds`.

---

## 10. Scripts de teste `testes/`

### `testes_locais.ps1` (não acessa a AWS)

| Parâmetro | Padrão | O que faz | Valores |
|---|---|---|---|
| `-Instalar` | desligado | Cria o `.venv`, instala as ferramentas e baixa o conftest em `.tools` | presente ou ausente |
| `-Python` | `.venv`, senão o do sistema | Qual Python usar | caminho do executável |
| `-Conftest` | `.tools`, senão o do PATH | Qual conftest usar | caminho do executável |
| `-PluginDir` | vazio | Providers do Terraform já baixados | caminho da pasta |

### `testes_aws.ps1` (só leitura na AWS)

| Parâmetro | Obrigatório | Padrão | O que faz | Valores |
|---|---|---|---|---|
| `-DomainId` | Sim | | Domínio do DataZone | ID do domínio |
| `-Region` | Não | `us-east-1` | Região | código de região |
| `-Tabela` | Não | vazio | Confere também que a tabela está publicada | nome |
