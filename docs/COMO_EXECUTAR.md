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
| `cadastrados/*.yaml` (versionado) | repositório, database Glue e IDs do DataZone de cada origem |
| Variável do GitHub | `AWS_REGION` |
| Secrets do GitHub | nome do bucket de state, ARNs das roles e da chave KMS, ID do domínio |

Para usar outra região, mude `region` no `config.yaml`, a variável `AWS_REGION` e o `us-east-1` dos comandos abaixo.

## Antes de começar

| Você precisa de | Para quê |
|---|---|
| Terraform 1.11 ou mais novo | criar a infraestrutura |
| AWS CLI, com acesso de administrador IAM às contas produtora e de governança | passos 3 e 4 |
| GitHub CLI (`gh auth login` feito) | criar o repositório e cadastrar secrets |
| Bucket S3 para o state em cada conta, já criado | passos 3 e 4 |
| Domínio e projeto do Amazon DataZone em `us-east-1`, com a conta produtora associada. Se não tiver, [crie manualmente](CRIAR_DOMINIO_PROJETO.md) | destino da publicação |
| Os databases Glue a publicar, já existentes | origem dos metadados |

## 1. Ajustar o `config.yaml`

| Campo | O que colocar |
|---|---|
| `project` | prefixo dos nomes de roles, chave, pipelines e state. Se mudar, mude antes do passo 3 |
| `region` | região dos pipelines e do domínio do DataZone |
| `tags` | dono e centro de custo da sua equipe |

Se a conta ainda não tem o bucket do state, crie:

```powershell
aws s3 mb s3://<BUCKET_STATE> --region us-east-1
```

## 2. Criar o data source de cada database no DataZone

No portal do DataZone, dentro do projeto dono dos dados, para **cada database** a publicar:

1. Crie um data source do tipo **AWS Glue** apontando para o database (e outro para o database das views, se houver, no mesmo data source).
2. Ligue a **publicação automática** dos assets no catálogo. Sem ela, o run só cria itens de inventário.
3. Confira que a role de acesso do data source consegue ler o Glue (e as permissões do Lake Formation, se usado).
4. Anote o **ID do domínio** (`dzd-...`), o **ID do projeto** e o **ID do data source**: os dois últimos vão no arquivo de `cadastrados/`.

Se o data source ficar com status `FAILED_CREATION`, apague e crie de novo: ele não se recupera sozinho.

## 3. Criar a role de publicação (conta de **governança**)

Com a credencial da conta de governança, na pasta `infra/governance`:

```powershell
terraform init -backend-config="bucket=<BUCKET_STATE_GOVERNANCA>" -backend-config="key=datazone-sync/governance.tfstate" -backend-config="region=us-east-1" -backend-config="encrypt=true" -backend-config="use_lockfile=true"
```

```powershell
terraform apply -var="producer_account_id=<CONTA_PRODUTORA>"
```

Anote o output `sync_role_arn`. A role só aceita ser assumida pela role `<project>-codebuild-publicar` da conta produtora.

Depois, adicione a role `<project>-datazone-sync` ao domínio e como membro **somente** dos projetos donos dos data sources.
Pelo portal do DataZone ou pela AWS CLI:

```powershell
aws datazone create-user-profile --region us-east-1 --domain-identifier <dzd-...> --user-identifier <sync_role_arn> --user-type IAM_ROLE
```

```powershell
aws datazone create-project-membership --region us-east-1 --domain-identifier <dzd-...> --project-identifier <ID_PROJETO> --member userIdentifier=<sync_role_arn> --designation PROJECT_CONTRIBUTOR
```

## 4. Criar OIDC, a role do deploy e a chave KMS (conta **produtora**)

É a **única parte criada à mão** da conta produtora. Precisa de Python com `boto3` no PATH (`pip install -r requirements-dev.txt`),
porque o Terraform consulta a conta para saber se o provedor OIDC já existe. Com a credencial da conta produtora, na pasta `infra/github_oidc`:

```powershell
terraform init -backend-config="bucket=<BUCKET_STATE>" -backend-config="key=github-oidc/datazone.tfstate" -backend-config="region=us-east-1" -backend-config="encrypt=true" -backend-config="use_lockfile=true"
```

```powershell
terraform apply -var="github_repository=<dono>/<repositorio>" -var="state_bucket=<BUCKET_STATE>"
```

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

O ID do domínio e a role de sincronização **não** são secrets: o deploy os descobre sozinho (domínio com o mesmo nome do `project`, role `<project>-datazone-sync`). Se a governança estiver em **outra conta**, cadastre a variável `GOVERNANCE_ACCOUNT_ID` com o número dela:

```powershell
gh variable set GOVERNANCE_ACCOUNT_ID --body "<CONTA_GOVERNANCA>"
```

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

O push dispara o `deploy`, sem aprovação extra. Ao terminar, existem o pipeline `<project>-publicar` e um projeto
CodeBuild `<project>-origem-<origem>` por arquivo.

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
`<project>-publicar` dispara sozinho. Acompanhe no console: **CodePipeline → Pipelines**.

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
| `AccessDeniedException` na publicação | a role de governança não é membro do projeto no DataZone | fim do passo 3 |
| Pipeline `publicar` não dispara | conexão pendente, repositório sem acesso, ou o push não mudou `tables/*.yaml` | passo 8 |
| `tabelas não encontradas no Glue` | as tabelas ainda não existem | faça o deploy do repositório de dados e rode **Release change** |
| `nenhum asset processado` | o filtro do data source não inclui o database | ajuste o data source |
| `tempo esgotado` | o run demorou mais que `sync.timeout_seconds` | aumente o valor no `config.yaml` (até 2100) |
| Botão *Run workflow* não aparece | o `deploy.yml` ainda não está na `main` | envie o código (passo 7) |
