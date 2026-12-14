# Como executar: passo a passo

Este guia cria o fluxo do zero, em **qualquer conta AWS e repositório GitHub**. Os passos 1 a 6 são feitos
**uma única vez** por ambiente. Depois disso, use apenas a seção [Executar o fluxo](#executar-o-fluxo).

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

Secrets, variáveis e environments **não** são copiados: eles são criados nos passos 5 e 6.

O que é próprio de cada ambiente:

| Onde | O quê |
|---|---|
| `config.yaml` (versionado) | nome do projeto, região, database, tags |
| Variável do GitHub | `AWS_REGION` |
| Secrets do GitHub | nomes dos buckets, ARNs das roles e da chave KMS, IDs do DataZone |

Para usar outra região, mude `region` no `config.yaml`, a variável `AWS_REGION` e o `sa-east-1` dos comandos abaixo.

## Antes de começar

| Você precisa de | Para quê |
|---|---|
| Terraform 1.11 ou mais novo | criar a infraestrutura |
| AWS CLI, com acesso de administrador IAM às contas produtora e de governança | passos 3 e 4 |
| GitHub CLI (`gh auth login` feito) | criar o repositório e cadastrar secrets |
| Bucket S3 para o state em cada conta, já criado | passos 3 e 4 |
| Domínio e projeto do Amazon DataZone em `sa-east-1`, com a conta produtora associada. Se não tiver, [crie manualmente](CRIAR_DOMINIO_PROJETO.md) | destino da publicação |

## 1. Ajustar o `config.yaml`

| Campo | O que colocar |
|---|---|
| `glue.database` | nome do database Glue que será criado |
| `project` | prefixo dos nomes de roles, chave e state. Se mudar, mude antes do passo 3 |
| `tags` | dono e centro de custo da sua equipe |

O bucket dos dados **não** precisa ser editado aqui: ele é informado no secret `DATA_BUCKET` (passo 6).
Se a conta ainda não tem os buckets, crie o do state e o dos dados:

```powershell
aws s3 mb s3://<BUCKET_STATE> --region sa-east-1
```

```powershell
aws s3 mb s3://<BUCKET_DADOS> --region sa-east-1
```

## 2. Criar o data source no DataZone

No portal do DataZone, dentro do projeto produtor:

1. Crie um data source do tipo **AWS Glue** apontando para o database do `glue.database`.
2. Ligue a **publicação automática** dos assets no catálogo. Sem ela, o run só cria itens de inventário.
3. Confira que a role de acesso do data source consegue ler o Glue da conta produtora (e as permissões do Lake Formation, se usado).
4. Anote o **ID do domínio** (`dzd_...`) e o **ID do data source**.

**Atenção à ordem:** o DataZone só cria o data source se o database já existir, e o database é criado pelo primeiro deploy. Por isso:

1. Pule este passo por enquanto e faça os passos 3 a 6, com um valor provisório (ex.: `pendente`) em `DATAZONE_DATA_SOURCE_ID`.
2. O primeiro deploy cria o database no `apply` e **falha no sync**. Isso é esperado.
3. Volte aqui e crie o data source.
4. Atualize o secret com o ID real e rode no modo `sync`:

```powershell
gh secret set DATAZONE_DATA_SOURCE_ID --env datazone-sync --body "<id do data source>"
```

```powershell
gh workflow run deploy.yml --ref main -f modo=sync
```

Se o data source ficar com status `FAILED_CREATION`, apague e crie de novo: ele não se recupera sozinho.

## 3. Criar a role de sync (conta de **governança**)

Com a credencial da conta de governança, na pasta `infra/governance`:

```powershell
terraform init -backend-config="bucket=<BUCKET_STATE_GOVERNANCA>" -backend-config="key=datazone-sync/governance.tfstate" -backend-config="region=sa-east-1" -backend-config="encrypt=true" -backend-config="use_lockfile=true"
```

```powershell
terraform apply -var="producer_account_id=<CONTA_PRODUTORA>"
```

Anote o output `sync_role_arn`.

Depois, adicione a role `<project>-datazone-sync` ao domínio e como membro **somente** do projeto dono do data source.
Pelo portal do DataZone ou pela AWS CLI:

```powershell
aws datazone create-user-profile --region sa-east-1 --domain-identifier <dzd-...> --user-identifier <sync_role_arn> --user-type IAM_ROLE
```

```powershell
aws datazone create-project-membership --region sa-east-1 --domain-identifier <dzd-...> --project-identifier <ID_PROJETO> --member userIdentifier=<sync_role_arn> --designation PROJECT_CONTRIBUTOR
```

## 4. Criar OIDC, roles do pipeline e chave KMS (conta **produtora**)

Com a credencial da conta produtora, na pasta `infra/github_oidc`:

```powershell
terraform init -backend-config="bucket=<BUCKET_STATE>" -backend-config="key=github-oidc/datazone.tfstate" -backend-config="region=sa-east-1" -backend-config="encrypt=true" -backend-config="use_lockfile=true"
```

```powershell
terraform apply -var="github_repository=<dono>/<repositorio>" -var="state_bucket=<BUCKET_STATE>" -var="datazone_sync_role_arn=<sync_role_arn do passo 3>"
```

Opções:

- A conta já tem o provedor OIDC do GitHub: acrescente `-var="create_oidc_provider=false"`.
- Criptografar o Data Catalog com a chave: `-var="encrypt_glue_catalog=true"`. Vale para a **conta inteira** na região. A role de acesso do data source passa a precisar de `kms:Decrypt` nessa chave.
- Repositório com *subject imutável* (veja com `gh api repos/<dono>/<repositorio>/actions/oidc/customization/sub`): acrescente `-var="github_subject_prefix=<sub_claim_prefix>"`.

Anote os outputs `producer_role_arn`, `sync_role_arn` e `kms_key_arn`.

## 5. Criar o repositório e os environments

Na raiz do projeto:

```powershell
git init -b main
```

```powershell
git add .
```

```powershell
git commit -m "pipeline terraform para datazone"
```

Crie o repositório **sem enviar o código ainda**, para o pipeline não rodar antes de estar configurado:

```powershell
gh repo create <dono>/<repositorio> --private --source . --remote origin
```

No GitHub, em **Settings → Environments → New environment**, crie:

| Environment | Configuração |
|---|---|
| `producer-prod` | *Deployment branches*: somente `main`. *Required reviewers*: quem aprova o apply |
| `datazone-sync` | *Deployment branches*: somente `main` |

Em repositório privado, *Required reviewers* depende do plano do GitHub. Sem essa opção, o apply roda sem pedir aprovação.

## 6. Cadastrar variáveis e secrets

```powershell
gh variable set AWS_REGION --body "sa-east-1"
```

```powershell
gh secret set TFSTATE_BUCKET --body "<BUCKET_STATE>"
```

```powershell
gh secret set DATA_BUCKET --body "<BUCKET_DADOS>"
```

```powershell
gh secret set PRODUCER_DEPLOY_ROLE_ARN --env producer-prod --body "<producer_role_arn do passo 4>"
```

```powershell
gh secret set TFSTATE_KMS_KEY_ARN --env producer-prod --body "<kms_key_arn do passo 4>"
```

```powershell
gh secret set PRODUCER_SYNC_ROLE_ARN --env datazone-sync --body "<sync_role_arn do passo 4>"
```

```powershell
gh secret set DATAZONE_SYNC_ROLE_ARN --env datazone-sync --body "<sync_role_arn do passo 3>"
```

```powershell
gh secret set DATAZONE_DOMAIN_ID --env datazone-sync --body "<dzd_...>"
```

```powershell
gh secret set DATAZONE_DATA_SOURCE_ID --env datazone-sync --body "<id do data source>"
```

Agora envie o código:

```powershell
git push -u origin main
```

Esse primeiro push já dispara o deploy.

---

## Executar o fluxo

### Automático

1. Crie uma branch e adicione ou altere uma tabela (`infra/producer/tabela_<nome>.tf`).
2. Abra um Pull Request. O workflow `validate` confere tudo, sem acessar a AWS.
3. Faça o merge na `main`. O workflow `deploy` começa sozinho.
4. Aprove o job `apply` em **Review deployments**.
5. Verde significa que o data source run terminou com sucesso no DataZone.

O disparo automático acontece quando muda algo em `infra/producer/`, `infra/modules/` ou no `config.yaml`.

### Manual, pelo site do GitHub

1. Abra o repositório e clique em **Actions**.
2. Na lista à esquerda, clique em **deploy**.
3. Clique em **Run workflow**.
4. Deixe a branch **main** e escolha o **modo**.
5. Clique no botão verde **Run workflow**.
6. Abra a execução que apareceu e aprove o environment quando for pedido.

| Modo | O que faz | Quando usar |
|---|---|---|
| `completo` | validar → apply → sync | reprocessar tudo |
| `plan` | validar → `terraform plan` (não altera nada) | ver o que mudaria |
| `sync` | validar → sync (sem Terraform) | o apply passou, mas o sync falhou; ou você mudou algo no DataZone |

O modo `plan` também pede a aprovação do `producer-prod`, porque usa a role dele.

### Manual, pelo terminal

```powershell
gh workflow run deploy.yml --ref main -f modo=completo
```

```powershell
gh workflow run deploy.yml --ref main -f modo=plan
```

```powershell
gh workflow run deploy.yml --ref main -f modo=sync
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

## Criar a tabela de exemplo (manual, para testes)

A stack `infra/exemplos` tem a tabela `vendas`. **Nenhum pipeline aplica essa stack**: crie e apague à mão,
depois do primeiro deploy (que cria o database). Na pasta `infra/exemplos`, com a credencial da conta produtora:

```powershell
terraform init -backend-config="bucket=<BUCKET_STATE>" -backend-config="key=<project>/exemplos.tfstate" -backend-config="region=sa-east-1" -backend-config="encrypt=true" -backend-config="use_lockfile=true" -backend-config="kms_key_id=<kms_key_arn do passo 4>"
```

```powershell
terraform apply -var="data_bucket=<BUCKET_DADOS>"
```

Para a tabela aparecer no DataZone, rode o sync (`gh workflow run deploy.yml --ref main -f modo=sync`).

Para apagar:

```powershell
terraform destroy -var="data_bucket=<BUCKET_DADOS>"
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
terraform fmt -check -recursive infra
```

```powershell
checkov -d infra --framework terraform
```

Políticas de metadados (precisa do Docker rodando):

```powershell
docker run --rm -v "${PWD}:/project" openpolicyagent/conftest:v0.56.0 verify --policy policy
```

```powershell
docker run --rm -v "${PWD}:/project" openpolicyagent/conftest:v0.56.0 test --parser hcl2 --policy policy infra/producer/main.tf infra/exemplos/tabela_vendas.tf
```

### Rodar só o sync da sua máquina

A role de sync aceita apenas o pipeline. Para rodar localmente, sua própria credencial precisa ser da conta de governança, ter `datazone:StartDataSourceRun` e `datazone:GetDataSourceRun` e ser membro do projeto no DataZone.

```powershell
$env:DATAZONE_DOMAIN_ID = "<dzd_...>"
```

```powershell
$env:DATAZONE_DATA_SOURCE_ID = "<id do data source>"
```

```powershell
python scripts/datazone_sync.py
```

---

## Problemas comuns

| Mensagem ou sintoma | Causa provável | O que fazer |
|---|---|---|
| `Not authorized to perform sts:AssumeRoleWithWebIdentity` | repositório, environment ou branch diferente do configurado | confira o passo 4 (inclusive o *subject imutável*) |
| Erro no passo `sts:AssumeRole na conta de governança` | ARN errado em um dos dois secrets de role | confira os passos 3, 4 e 6 |
| `AccessDeniedException` no `StartDataSourceRun` | a role não é membro do projeto no DataZone | fim do passo 3 |
| `Defina o bucket de dados` | secret `DATA_BUCKET` não cadastrado | passo 6 |
| `metadado obrigatório ausente` | tabela sem `description`, `owner`, `domain` ou `classification` | complete o bloco `metadata` |
| `coluna sem comment` | coluna sem descrição | adicione `comment` |
| `nenhum asset processado` | o filtro do data source não inclui o database ou a tabela | ajuste o data source e rode no modo `sync` |
| `tempo esgotado` | o run demorou mais que `sync.timeout_seconds` | aumente o valor no `config.yaml` (até 2100) ou rode `sync` de novo |
| `AccessDenied` no `terraform apply` | falta uma permissão na role do pipeline | ajuste `infra/github_oidc/main.tf` e reaplique à mão |
| Job parado em *Waiting* | esperando aprovação | **Review deployments** |
| Botão *Run workflow* não aparece | o `deploy.yml` ainda não está na `main` | envie o código (passo 6) |
