> **Não é mais necessário.** O deploy cria o domínio, o projeto, o ambiente e os data sources sozinho e grava os IDs no SSM (veja [COMO_EXECUTAR](COMO_EXECUTAR.md#2-o-que-o-deploy-cria-sozinho-voce-não-faz-nada)). Este guia fica como referência para criar tudo à mão.

# Criar o domínio e o projeto do DataZone (manual)

Faça isto se a conta de governança ainda não tem um domínio do Amazon DataZone. É feito **uma única vez**.

Há dois caminhos, escolha um:

| Caminho | Situação |
|---|---|
| [A. Pelo console](#a-pelo-console) | mais visual |
| [B. Pela AWS CLI](#b-pela-aws-cli) | comandos usados no teste real deste projeto |

Os dois terminam com os valores que o [passo a passo](COMO_EXECUTAR.md) pede:

| Valor | Usado em |
|---|---|
| Nome do domínio | precisa ser igual ao `project` do `config.yaml`: o deploy descobre o ID sozinho |
| ID do projeto | adicionar a role de publicação como membro (é assim que a publicação o encontra) |
| ID do ambiente | criar o data source |
| ID do data source | descoberto sozinho pelo `glue_database`; não vai para `cadastrados/` |

## Antes de começar

- Credencial com perfil de administrador na conta de governança.
- Um bucket S3 para os dados do DataZone.
- Região `us-east-1` (troque se usar outra).

> O DataZone é um serviço pago. Se for só um teste, apague o ambiente, o projeto e o domínio depois.

---

## A. Pelo console

Os passos A1 a A3 seguem o guia oficial da AWS. A4 e os nomes dos botões podem variar conforme a versão do console.

### A1. Criar o domínio

1. Abra <https://console.aws.amazon.com/datazone> e escolha a região no topo da tela.
2. Clique em **Create domain**.
3. Preencha **Name** (não pode ser alterado depois), por exemplo `catalogo-dados`.
4. Em **Service access**, deixe o console criar a role de execução do domínio.
5. Marque **Quick setup**. Ele cria as roles necessárias, um bucket S3, um projeto administrativo e habilita o blueprint de data lake.
6. Clique em **Create domain**.

Anote o **ID do domínio** na página de detalhes.

### A2. Habilitar o blueprint de data lake

Se marcou **Quick setup**, ele já está habilitado: pule para A3.

1. **View domains** → escolha o domínio → aba **Blueprints**.
2. Escolha **DefaultDataLake** → **Enable in this account**.
3. Em **Glue Manage Access role** e **Provisioning role**, deixe criar roles novas ou escolha as existentes.
4. Clique em **Enable blueprint**.

Anote o ARN da **Glue Manage Access role**: o data source usa essa role para ler o Glue.

### A3. Criar o projeto

1. Na página do domínio, clique em **Open data portal**.
2. Clique em **Create Project**.
3. Preencha **Name** (ex.: `produtor`) e **Description**.
4. Clique em **Create project**.

O ID do projeto aparece no endereço (URL) da página do projeto.

### A4. Criar o ambiente do projeto

1. Dentro do projeto, vá em **Environments** e crie um **environment profile** com o blueprint **DefaultDataLake**, na conta produtora e na região.
2. Crie um **environment** usando esse profile, por exemplo `lake-produtor`.
3. Espere o status ficar **Active** (leva alguns minutos).

Agora volte ao [passo a passo](COMO_EXECUTAR.md#3-criar-a-role-de-publicação-conta-de-governança), a partir do passo 3.

---

## B. Pela AWS CLI

Rode os blocos em ordem, **na mesma janela do PowerShell**, porque os próximos usam as variáveis dos anteriores.

Neste caminho, uma única conta faz o papel de governança e de produtora, que foi o cenário testado.

### B1. Variáveis

```powershell
$REGIAO = "us-east-1"
$BUCKET_DADOS = "<BUCKET_DADOS>"
$CONTA = aws sts get-caller-identity --query Account --output text
$PASTA = Join-Path $env:TEMP "datazone-setup"
New-Item -ItemType Directory -Force $PASTA | Out-Null
```

### B2. Role de execução do domínio

```powershell
@"
{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Principal":{"Service":"datazone.amazonaws.com"},"Action":["sts:AssumeRole","sts:TagSession"],"Condition":{"StringEquals":{"aws:SourceAccount":"$CONTA"}}}]}
"@ | Set-Content "$PASTA\trust-dominio.json" -Encoding ascii
aws iam create-role --role-name datazone-domain-execution --assume-role-policy-document "file://$PASTA\trust-dominio.json"
aws iam attach-role-policy --role-name datazone-domain-execution --policy-arn arn:aws:iam::aws:policy/service-role/AmazonDataZoneDomainExecutionRolePolicy
```

Espere uns 15 segundos antes do próximo bloco, para a role ficar disponível.

### B3. Criar o domínio

```powershell
$DOMINIO = aws datazone create-domain --region $REGIAO --name catalogo-dados --domain-execution-role "arn:aws:iam::${CONTA}:role/datazone-domain-execution" --query id --output text
"ID do dominio: $DOMINIO"
```

### B4. Roles do data lake

```powershell
@"
{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Principal":{"Service":"datazone.amazonaws.com"},"Action":"sts:AssumeRole","Condition":{"StringEquals":{"aws:SourceAccount":"$CONTA"}}}]}
"@ | Set-Content "$PASTA\trust-datazone.json" -Encoding ascii
$ROLE_ACESSO = "AmazonDataZoneGlueManageAccessRole-$REGIAO-$DOMINIO"
aws iam create-role --role-name $ROLE_ACESSO --assume-role-policy-document "file://$PASTA\trust-datazone.json"
aws iam attach-role-policy --role-name $ROLE_ACESSO --policy-arn arn:aws:iam::aws:policy/service-role/AmazonDataZoneGlueManageAccessRolePolicy
aws iam create-role --role-name datazone-provisioning --assume-role-policy-document "file://$PASTA\trust-datazone.json"
aws iam attach-role-policy --role-name datazone-provisioning --policy-arn arn:aws:iam::aws:policy/AmazonDataZoneRedshiftGlueProvisioningPolicy
```

Espere uns 15 segundos.

### B5. Habilitar o blueprint de data lake

```powershell
$BLUEPRINT = aws datazone list-environment-blueprints --region $REGIAO --domain-identifier $DOMINIO --managed --query "items[?name=='DefaultDataLake'].id | [0]" --output text
@"
{"$REGIAO":{"S3Location":"s3://$BUCKET_DADOS/datazone"}}
"@ | Set-Content "$PASTA\regional.json" -Encoding ascii
aws datazone put-environment-blueprint-configuration --region $REGIAO --domain-identifier $DOMINIO --environment-blueprint-identifier $BLUEPRINT --enabled-regions $REGIAO --manage-access-role-arn "arn:aws:iam::${CONTA}:role/$ROLE_ACESSO" --provisioning-role-arn "arn:aws:iam::${CONTA}:role/datazone-provisioning" --regional-parameters "file://$PASTA\regional.json"
```

### B6. Criar o projeto

```powershell
$PROJETO = aws datazone create-project --region $REGIAO --domain-identifier $DOMINIO --name produtor --query id --output text
"ID do projeto: $PROJETO"
```

### B7. Criar o ambiente

```powershell
$PERFIL = aws datazone create-environment-profile --region $REGIAO --domain-identifier $DOMINIO --project-identifier $PROJETO --environment-blueprint-identifier $BLUEPRINT --name datalake --aws-account-id $CONTA --aws-account-region $REGIAO --query id --output text
$AMBIENTE = aws datazone create-environment --region $REGIAO --domain-identifier $DOMINIO --project-identifier $PROJETO --environment-profile-identifier $PERFIL --name lake-produtor --query id --output text
"ID do ambiente: $AMBIENTE"
```

A criação leva alguns minutos. Repita até aparecer `ACTIVE`:

```powershell
aws datazone get-environment --region $REGIAO --domain-identifier $DOMINIO --identifier $AMBIENTE --query status --output text
```

Agora volte ao [passo a passo](COMO_EXECUTAR.md#3-criar-a-role-de-publicação-conta-de-governança), a partir do passo 3.

### B8. Criar o data source de cada database

Faça este bloco para **cada database** a publicar. O database já precisa existir no Glue: o fluxo não o cria.
Troque `$DATABASE` pelo nome dele.

```powershell
$DATABASE = "<database>"
@"
{"glueRunConfiguration":{"dataAccessRole":"arn:aws:iam::${CONTA}:role/$ROLE_ACESSO","relationalFilterConfigurations":[{"databaseName":"$DATABASE","filterExpressions":[{"type":"INCLUDE","expression":"*"}]}]}}
"@ | Set-Content "$PASTA\data-source.json" -Encoding ascii
$DATA_SOURCE = aws datazone create-data-source --region $REGIAO --domain-identifier $DOMINIO --project-identifier $PROJETO --environment-identifier $AMBIENTE --name glue-$DATABASE --type GLUE --enable-setting ENABLED --publish-on-import --configuration "file://$PASTA\data-source.json" --query id --output text
"ID do data source: $DATA_SOURCE"
```

Confira que o status é `READY`:

```powershell
aws datazone get-data-source --region $REGIAO --domain-identifier $DOMINIO --identifier $DATA_SOURCE --query status --output text
```

Anote o ID do projeto (`$PROJETO`) e o do data source (`$DATA_SOURCE`): eles vão no arquivo do database em
`cadastrados/`. Se houver database de views (como `trusted`), inclua um segundo item em `relationalFilterConfigurations`.

---

## Problemas comuns

| Sintoma | Causa provável |
|---|---|
| Erro ao criar domínio ou ambiente citando a role | a role acabou de ser criada: espere um pouco e repita |
| `EntityAlreadyExists` ao criar uma role | ela já existe na conta: pule o `create-role` |
| Data source em `FAILED_CREATION` | o database não existe, ou a role de acesso não consegue ler o Glue. Apague o data source e crie de novo |
| Projeto não aparece no portal | seu usuário não é membro dele: peça para um dono do domínio adicionar |
