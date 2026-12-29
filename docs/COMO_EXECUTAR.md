# Como executar: passo a passo

Este guia cria o fluxo do zero, em **qualquer conta AWS e repositório GitHub**. Os passos 1 a 6 são feitos
**uma única vez** por ambiente. Depois disso, para publicar outro database basta o passo 7.

O fluxo **não cria database nem tabela**: ele lê os databases Glue que você cadastrar em `cadastrados/`. Eles
precisam existir antes (por exemplo, criados pelo repositório de dados). Para o fluxo completo, veja o [README](../README.md).

Comandos em PowerShell. Troque tudo que estiver entre `< >`.

## Começar a partir deste repositório

Se você está copiando o projeto de um repositório que já existe, baixe o código e descarte o histórico e o vínculo
com o repositório antigo:

```powershell
git clone --depth 1 https://github.com/<dono-original>/<repositorio-original>.git datazone
```

```powershell
cd datazone
```

```powershell
Remove-Item -Recurse -Force .git
```

Remova também os arquivos de `cadastrados/` que não são seus (deixe só o `exemplo.yaml.example`).
Secrets, variáveis e environments **não** são copiados: eles são criados nos passos 5 e 6.

O que é próprio de cada ambiente:

| Onde | O quê |
|---|---|
| `config.yaml` (versionado) | nome do projeto, região, tags |
| `cadastrados/*.yaml` (versionado) | repositório e database Glue de cada origem |
| Variável do GitHub | `AWS_REGION` |
| Secret do GitHub | nome do bucket de state |
| `config.yaml` | ARNs da role do deploy e da chave KMS (saída do `infra/github_oidc`) |

Para usar outra região, mude `region` no `config.yaml`, a variável `AWS_REGION` e o `us-east-1` dos comandos abaixo.

## Antes de começar

| Você precisa de | Para quê |
|---|---|
| Terraform 1.11 ou mais novo | criar a infraestrutura |
| AWS CLI, com acesso de administrador IAM à conta | passo 4 |
| GitHub CLI (`gh auth login` feito) | criar o repositório e cadastrar secrets |
| Bucket S3 para o state, já criado | passo 4 e deploy |
| Os databases Glue a publicar, já existentes | origem dos metadados |

## 1. Ajustar o `config.yaml`

| Campo | O que colocar |
|---|---|
| `project` | prefixo dos nomes de roles, chave, pipelines e state. Se mudar, mude antes do passo 4 |
| `region` | região dos pipelines e do domínio do DataZone |
| `datazone.project` | nome do projeto do DataZone que o deploy cria |
| `tags` | dono e centro de custo da sua equipe |

Os nomes dos buckets ficam em `buckets` no `config.yaml`. O que já existe é usado como está; o que falta é criado.
O do state precisa existir antes do passo 4: rode `python scripts/buckets.py state`, ou crie à mão:

```powershell
aws s3 mb s3://<BUCKET_STATE> --region us-east-1
```

## 2. O que o deploy cria sozinho (você não faz nada)

Depois do passo 4 e do push do passo 7, **todo o resto é criado pelo GitHub Actions**, na ordem, sem aprovação extra:

| Etapa do `deploy` | Cria ou reaproveita | Grava |
|---|---|---|
| Governança (`infra/governance`) | role `<project>-datazone-sync`, que o CodeBuild assume para gravar no DataZone | |
| Provisionamento (`scripts/provisionar_catalogo.py`) | roles do DataZone, bucket, domínio (com o nome do `project`), blueprint, administradores do Lake Formation, projeto (`datazone.project` do `config.yaml`), ambiente, membro (a role de sync) e **um data source por arquivo de `cadastrados/`** | no **SSM**: `/<project>/datazone/domain_id`, `/project_id` e `/data_source/<origem>` |
| Pipeline (`infra/pipeline`) | pipeline único, projetos CodeBuild, roles, bucket de artefatos, conexão com o GitHub | lê o SSM e passa os IDs como variáveis de ambiente do CodeBuild |

Cada etapa procura o recurso pelo nome e só cria o que falta: um domínio que você criou à mão com o mesmo nome é
reaproveitado. Limite atual: a conta da governança é a mesma do deploy, e `glue_regiao` igual a `region`.

## 3. Pré-requisito: Glue

Os databases Glue a publicar (por exemplo `raw` e `trusted`) precisam existir antes de o deploy criar o data source.

## 4. Criar OIDC, a role do deploy e a chave KMS (a **única** parte manual)

É a **única parte criada à mão** da conta produtora. Precisa de Python com `boto3` no PATH (`pip install -r requirements-dev.txt`),
porque o Terraform consulta a conta para saber se o provedor OIDC já existe. Com a credencial da conta produtora, na pasta `infra/github_oidc`:

```powershell
terraform init -backend-config="bucket=<BUCKET_STATE>" -backend-config="key=github-oidc/datazone.tfstate" -backend-config="region=us-east-1" -backend-config="encrypt=true" -backend-config="use_lockfile=true"
```

```powershell
terraform apply -var="github_repository=<dono>/<repositorio>" -var="state_bucket=<BUCKET_STATE>"
```

`state_bucket` pode ser omitido: vale o `buckets.state` do `config.yaml` ou o nome padrão. Se mudar o nome de um
bucket, reaplique esta stack, porque a role só acessa os nomes configurados.

Opções:

- **Provedor OIDC:** não há opção. Se a conta já tem o provedor do GitHub (de outro projeto), o Terraform usa o existente; se não tem, ou se ele foi criado por este projeto, o Terraform o cria e continua gerenciando.
- Repositório com *subject imutável* (veja com `gh api repos/<dono>/<repositorio>/actions/oidc/customization/sub`): acrescente `-var="github_subject_prefix=<sub_claim_prefix>"`.

Ao terminar, o Terraform mostra os ARNs criados. Pegue o trecho pronto:

```powershell
terraform output -raw config_yaml
```

Cole os dois valores no `github_oidc` do **`config.yaml`** da raiz do projeto (`infra_role_arn` e `kms_key_arn`) e envie para a `main`.
O deploy lê essas duas linhas para assumir a role e abrir o state; **o resto dos recursos o GitHub Actions cria sozinho**.
Esta stack é aplicada à mão de propósito: o deploy não pode alterar as próprias permissões.

> Os ARNs têm o número da conta AWS. Se o repositório for público, esse número fica visível; ele não dá acesso, mas é um dado da conta.

## 5. Criar o repositório e o environment

Na raiz do projeto:

```powershell
git init -b main
```

```powershell
git add .
```

```powershell
git commit -m "publicacao de metadados no datazone"
```

Crie o repositório **sem enviar o código ainda**, para o deploy não rodar antes de estar configurado:

```powershell
gh repo create <dono>/<repositorio> --private --source . --remote origin
```

No GitHub, em **Settings → Environments → New environment**, crie `infra-prod` com *Deployment branches*: somente
`main` e **sem** *Required reviewers*: o environment só liga a role da AWS ao workflow. A barreira é a aprovação do
Pull Request: proteja a `main` (**Settings → Branches**) exigindo PR aprovado antes do merge.

## 6. Cadastrar variáveis e secrets

Todos ficam no **repositório** (visíveis para todos os workflows). O environment `infra-prod` não guarda secrets.
A role do deploy e a chave KMS **não** são secrets: vêm do `config.yaml` (passo 4).

```powershell
gh variable set AWS_REGION --body "us-east-1"
```

```powershell
gh secret set TFSTATE_BUCKET --body "<BUCKET_STATE>"
```

O ID do domínio, do projeto e dos data sources e a role de sincronização **não** são secrets nem variáveis: o deploy os cria e grava no SSM, e o pipeline os lê de lá.

Opcional, se já existe uma conexão CodeConnections com o GitHub (sem ela, o deploy cria uma):

```powershell
gh secret set CONNECTION_ARN --body "<arn da conexão>"
```

## 7. Cadastrar os databases e enviar o código

Para cada database, crie `cadastrados/<origem>.yaml` a partir de `cadastrados/exemplo.yaml.example` (campos em
[CODEPIPELINE.md](CODEPIPELINE.md#cadastrar-um-database)) e confira:

```powershell
python scripts/validar_cadastrados.py
```

Envie o código:

```powershell
git push -u origin main
```

O push dispara o `deploy`, sem aprovação extra. Ao terminar, existem o pipeline `<project>-publish` e um projeto
CodeBuild `<project>-source-<origem>` por arquivo.

## 8. Autorizar a conexão com o GitHub

A conexão nasce **pendente**. No console da AWS: **Developer Tools → Settings → Connections**, abra a conexão,
clique em **Update pending connection** e dê acesso a este repositório e a cada repositório de origem. Depois, no
CodePipeline, abra cada pipeline e clique em **Release change** para a primeira publicação.

---

## Executar o fluxo

### Cadastrar ou alterar um database (cria os recursos)

1. Crie uma branch e adicione ou altere um arquivo em `cadastrados/`.
2. Abra um Pull Request. O workflow `validate` confere tudo, sem acessar a AWS.
3. Peça a aprovação do PR e faça o merge na `main`. O workflow `deploy` começa sozinho e aplica.

O disparo automático acontece quando muda algo em `cadastrados/`, `infra/pipeline/`, `pipeline/` ou no `config.yaml`.

### Publicar metadados (feito pelo pipeline)

Em um repositório cadastrado, crie ou altere `tables/<tabela>.yaml` e faça push na branch informada. O pipeline
`<project>-publish` dispara sozinho. Acompanhe no console: **CodePipeline → Pipelines**.

### Manual, pelo site do GitHub

1. Abra o repositório e clique em **Actions**.
2. Na lista à esquerda, clique em **deploy**.
3. Clique em **Run workflow**.
4. Deixe a branch **main** e escolha o **modo**.
5. Clique no botão verde **Run workflow**.
6. Abra a execução que apareceu e acompanhe.

| Modo | O que faz | Quando usar |
|---|---|---|
| `completo` | validar → apply | recriar ou atualizar os pipelines |
| `plan` | validar → `terraform plan` (não altera nada) | ver o que mudaria |

### Manual, pelo terminal

```powershell
gh workflow run deploy.yml --ref main -f modo=completo
```

```powershell
gh workflow run deploy.yml --ref main -f modo=plan
```

Acompanhar:

```powershell
gh run list --workflow=deploy.yml --limit 5
```

```powershell
gh run watch
```

Ver o erro de uma execução que falhou:

```powershell
gh run view <ID> --log-failed
```

Reexecutar só o que falhou:

```powershell
gh run rerun <ID> --failed
```

---

## Testar na sua máquina (sem acessar a AWS)

Na raiz do projeto:

```powershell
pip install -r requirements-dev.txt checkov
```

```powershell
ruff check scripts tests
```

```powershell
pytest -q
```

```powershell
python scripts/validar_cadastrados.py
```

Requisitos dos arquivos de `cadastrados/` (OPA; precisa do Docker rodando):

```powershell
docker run --rm -v "${PWD}:/project" openpolicyagent/conftest:v0.56.0 verify --policy policy
```

```powershell
docker run --rm -v "${PWD}:/project" openpolicyagent/conftest:v0.56.0 test --parser yaml --policy policy cadastrados/dynamodb.yaml
```

```powershell
terraform fmt -check -recursive infra
```

```powershell
checkov -d infra --framework terraform
```

Ou tudo de uma vez: `.\testes\testes_locais.ps1` (veja [TESTES.md](TESTES.md)).

### Publicar da sua máquina, sem pipeline

Com a sua própria credencial (que precisa ser membro do projeto no DataZone), para uma pasta com os arquivos `tables/`:

```powershell
$env:ORIGEM_NOME = "<origem>"
$env:ORIGEM_DIR = "<pasta do repositório de dados>"
$env:GLUE_DATABASE = "<database>"
$env:DATAZONE_DOMAIN_ID = "<dzd-...>"
# opcionais: sem eles o projeto e o data source são descobertos pelo GLUE_DATABASE
# $env:DATAZONE_PROJECT = "<nome do projeto>"
python scripts/publicar_metadados.py publicar
```

Troque `publicar` por `validar` para só conferir os arquivos. Variáveis opcionais: `GLUE_DATABASE_VISAO`,
`GLUE_REGIAO`, `TABELA_PREFIXO`, `PADRAO_OWNER`, `PADRAO_DOMAIN`, `PADRAO_CLASSIFICATION`. Detalhes em
[CRIACAO_MANUAL.md](CRIACAO_MANUAL.md).

---

## Problemas comuns

| Mensagem ou sintoma | Causa provável | O que fazer |
|---|---|---|
| `Not authorized to perform sts:AssumeRoleWithWebIdentity` | repositório, environment ou branch diferente do configurado | confira o passo 4 (inclusive o *subject imutável*) e o nome `infra-prod` |
| `campo obrigatório ausente` ou `valor de exemplo` em `cadastrados/` | arquivo incompleto | corrija e rode `python scripts/validar_cadastrados.py` |
| `Error acquiring the state lock` | outro deploy em andamento ou interrompido | espere ou remova o `.tflock` do state no S3 |
| `AccessDenied` no `terraform apply` | falta uma permissão na role do deploy | ajuste `infra/github_oidc/main.tf` e reaplique à mão |
| `AccessDeniedException` na publicação | a role de sincronização não é membro do projeto no DataZone | rode o `deploy` de novo: o provisionamento a adiciona |
| Pipeline `publicar` não dispara | conexão pendente, repositório sem acesso, ou o push não mudou `tables/*.yaml` | passo 8 |
| `tabelas não encontradas no Glue` | as tabelas ainda não existem | faça o deploy do repositório de dados e rode **Release change** |
| `nenhum asset processado` | o filtro do data source não inclui o database | confira `glue_database` e `glue_database_visao` no arquivo e rode o `deploy` |
| `CreateProjectMembership ... not permitted` no provisionamento | o projeto foi criado por outra pessoa e a role do deploy não é dona | adicione `gha-<project>-infra` como `PROJECT_OWNER` do projeto |
| `mais de um data source inclui` | dois data sources Glue cobrem o mesmo database | informe `datazone_project` no arquivo |
| `AccessDenied` ao ler o parâmetro `/<project>/datazone/...` | o provisionamento ainda não rodou | rode o `deploy` em modo completo (o `plan` não provisiona) |
| `tempo esgotado` | o run demorou mais que `sync.timeout_seconds` | aumente o valor no `config.yaml` (até 2100) |
| Botão *Run workflow* não aparece | o `deploy.yml` ainda não está na `main` | envie o código (passo 7) |
