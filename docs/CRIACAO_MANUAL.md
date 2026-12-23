# Criar toda a estrutura manualmente

> **Região única (configuração atual):** o domínio e o ambiente do catálogo ficam em `us-east-1`, a mesma região dos dados. Nos comandos abaixo, `$SA` é a região do domínio e `$US` a do Glue; ao usar uma só região, faça `$SA = $US = "us-east-1"`, pule o segundo perfil e o segundo ambiente (`datalake-use1` / `lake-use1`) e os buckets `*_SA`.

Este guia cria tudo pelo seu terminal, **sem GitHub Actions e sem CodePipeline**: DataZone, catálogo, o fluxo de
dados do `extract_dynamodb2` e a publicação dos metadados. Cada passo diz o que fazer e **por quê**.

| Caminho | Quando usar |
|---|---|
| **Manual (este guia)** | aprender como as peças se ligam, testar, ou quando não há pipeline |
| [GitHub Actions](COMO_EXECUTAR.md) e [CodePipeline](CODEPIPELINE.md) | uso contínuo, com validação e publicação automáticas |

Cenário: **uma conta AWS**, DataZone e dados do DynamoDB em `us-east-1` (ver a nota acima). Os valores `sa-east-1` abaixo são do cenário de duas regiões.

> **Custo:** DataZone, DynamoDB, Lambda, KMS e S3 são cobrados. Ao terminar um teste, faça a [remoção](#remover-tudo).
>
> **Já existe um ambiente nesta conta?** Não repita os passos sobre ele: criaria um segundo domínio e usaria o mesmo state.

## Ordem e dependências

```mermaid
flowchart TD
    A["1-2. Variáveis e buckets"] --> B["3-5. Roles, domínio, blueprint"]
    B --> C["6-7. Projeto e ambientes"]
    A --> D["8. Tabelas DynamoDB"]
    D --> E["9-12. RAW, carga inicial, CDC, visões"]
    C --> F["13. Data sources"]
    E --> F
    F --> G["14. Publicar metadados"]
```

## Antes de começar

| Você precisa de | Por quê |
|---|---|
| Terraform 1.11 ou mais novo | o state usa o bloqueio nativo do S3, que não existe antes |
| AWS CLI, Python 3.12 e Git | criar os recursos e rodar os scripts |
| Credencial de administrador | o guia cria roles IAM, chaves KMS e um domínio |
| Os repositórios `datazone` e `extract_dynamodb2` na mesma pasta | um tem o catálogo, o outro tem os dados |

Rode os passos 1 a 14 **na mesma janela do PowerShell**, porque cada um usa variáveis dos anteriores.

---

## 1. Definir as variáveis

**Por quê:** os mesmos nomes aparecem em muitos comandos. Defini-los uma vez evita erro de digitação, e o número da
conta nos nomes dos buckets os torna únicos no mundo.

Troque os caminhos e o e-mail:

```powershell
$DZ_REPO = "C:\caminho\datazone"
$EX_REPO = "C:\caminho\extract_dynamodb2"
$EMAIL = "<e-mail que recebe os alarmes>"
$SA = "sa-east-1"
$US = "us-east-1"
$CONTA = aws sts get-caller-identity --query Account --output text
$STATE_SA = "catalogo-dados-state-$CONTA"
$DADOS_SA = "catalogo-dados-dados-$CONTA"
$DADOS_US = "catalogo-dados-use1-$CONTA"
$STATE_US = "catalogo-dados-tfstate-$CONTA"
$RAW = "catalogo-dados-raw-$CONTA"
$PASTA = Join-Path $env:TEMP "datazone-manual"
New-Item -ItemType Directory -Force $PASTA | Out-Null
pip install -r "$DZ_REPO\requirements-dev.txt"
```

## 2. Criar os buckets

**Por quê:** o Terraform guarda no *state* o que já criou. No S3 ele não se perde e pode ser usado de outra máquina.
Os buckets de dados são onde o DataZone e as tabelas gravam. O `RAW` **não** é criado aqui: o passo 9 o cria.

```powershell
aws s3api create-bucket --region $SA --bucket $STATE_SA --create-bucket-configuration LocationConstraint=$SA
aws s3api create-bucket --region $SA --bucket $DADOS_SA --create-bucket-configuration LocationConstraint=$SA
aws s3api create-bucket --region $US --bucket $DADOS_US
aws s3api create-bucket --region $US --bucket $STATE_US
```

Bloqueie o acesso público e ligue o versionamento do state, para recuperar um state apagado ou corrompido:

```powershell
foreach ($b in $STATE_SA, $DADOS_SA, $DADOS_US, $STATE_US) { aws s3api put-public-access-block --bucket $b --public-access-block-configuration BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true }
foreach ($b in $STATE_SA, $STATE_US) { aws s3api put-bucket-versioning --bucket $b --versioning-configuration Status=Enabled }
```

## 3. Criar as roles do DataZone

**Por quê:** o DataZone age na sua conta por meio de roles. Sem elas ele não consegue criar ambientes nem ler o Glue.

| Role | Para quê |
|---|---|
| execução do domínio | o DataZone opera o domínio |
| provisionamento | cria os recursos de cada ambiente, por CloudFormation |
| acesso ao Glue | o data source lê as tabelas e libera acesso a quem assina (criada no passo 4) |

```powershell
@"
{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Principal":{"Service":"datazone.amazonaws.com"},"Action":["sts:AssumeRole","sts:TagSession"],"Condition":{"StringEquals":{"aws:SourceAccount":"$CONTA"}}}]}
"@ | Set-Content "$PASTA\trust-dominio.json" -Encoding ascii
@"
{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Principal":{"Service":"datazone.amazonaws.com"},"Action":"sts:AssumeRole","Condition":{"StringEquals":{"aws:SourceAccount":"$CONTA"}}}]}
"@ | Set-Content "$PASTA\trust-datazone.json" -Encoding ascii
aws iam create-role --role-name catalogo-dados-domain-execution --assume-role-policy-document "file://$PASTA\trust-dominio.json"
aws iam attach-role-policy --role-name catalogo-dados-domain-execution --policy-arn arn:aws:iam::aws:policy/service-role/AmazonDataZoneDomainExecutionRolePolicy
aws iam create-role --role-name catalogo-dados-provisioning --assume-role-policy-document "file://$PASTA\trust-datazone.json"
aws iam attach-role-policy --role-name catalogo-dados-provisioning --policy-arn arn:aws:iam::aws:policy/AmazonDataZoneRedshiftGlueProvisioningPolicy
```

Espere uns 15 segundos: uma role recém-criada demora a ficar visível.

## 4. Criar o domínio

**Por quê:** o domínio é o recipiente de tudo no DataZone: projetos, catálogo e usuários.

```powershell
$DOMINIO = aws datazone create-domain --region $SA --name catalogo-dados --domain-execution-role "arn:aws:iam::${CONTA}:role/catalogo-dados-domain-execution" --query id --output text
aws datazone get-domain --region $SA --identifier $DOMINIO --query status --output text
```

Repita o segundo comando até aparecer `AVAILABLE`. Depois crie a role de acesso ao Glue, cujo nome usa o ID do domínio:

```powershell
$ACESSO = "AmazonDataZoneGlueManageAccessRole-$SA-$DOMINIO"
aws iam create-role --role-name $ACESSO --assume-role-policy-document "file://$PASTA\trust-datazone.json"
aws iam attach-role-policy --role-name $ACESSO --policy-arn arn:aws:iam::aws:policy/service-role/AmazonDataZoneGlueManageAccessRolePolicy
```

## 5. Habilitar o blueprint de data lake nas duas regiões

**Por quê:** o *blueprint* é o molde dos ambientes. Precisa das duas regiões porque um data source só lê o Glue da
região do ambiente dele, e há tabelas em `sa-east-1` e em `us-east-1`.

```powershell
$BLUEPRINT = aws datazone list-environment-blueprints --region $SA --domain-identifier $DOMINIO --managed --query "items[?name=='DefaultDataLake'].id | [0]" --output text
@"
{"$SA":{"S3Location":"s3://$DADOS_SA/datazone"},"$US":{"S3Location":"s3://$DADOS_US/datazone"}}
"@ | Set-Content "$PASTA\regional.json" -Encoding ascii
aws datazone put-environment-blueprint-configuration --region $SA --domain-identifier $DOMINIO --environment-blueprint-identifier $BLUEPRINT --enabled-regions $SA $US --manage-access-role-arn "arn:aws:iam::${CONTA}:role/$ACESSO" --provisioning-role-arn "arn:aws:iam::${CONTA}:role/catalogo-dados-provisioning" --regional-parameters "file://$PASTA\regional.json"
```

## 6. Criar o projeto

**Por quê:** todo asset pertence a um projeto, que define quem pode editá-lo. Quem cria o projeto vira dono dele, e é
isso que permite publicar metadados com a sua própria credencial no passo 14.

```powershell
$PROJETO = aws datazone create-project --region $SA --domain-identifier $DOMINIO --name produtor --query id --output text
```

## 7. Criar os ambientes

**Por quê:** o ambiente liga o projeto a uma conta e região. O *perfil* guarda essa combinação, e o ambiente é criado
a partir dele.

```powershell
$PERFIL_SA = aws datazone create-environment-profile --region $SA --domain-identifier $DOMINIO --project-identifier $PROJETO --environment-blueprint-identifier $BLUEPRINT --name datalake --aws-account-id $CONTA --aws-account-region $SA --query id --output text
$PERFIL_US = aws datazone create-environment-profile --region $SA --domain-identifier $DOMINIO --project-identifier $PROJETO --environment-blueprint-identifier $BLUEPRINT --name datalake-use1 --aws-account-id $CONTA --aws-account-region $US --query id --output text
$AMB_SA = aws datazone create-environment --region $SA --domain-identifier $DOMINIO --project-identifier $PROJETO --environment-profile-identifier $PERFIL_SA --name lake-produtor --query id --output text
$AMB_US = aws datazone create-environment --region $SA --domain-identifier $DOMINIO --project-identifier $PROJETO --environment-profile-identifier $PERFIL_US --name lake-use1 --query id --output text
```

Leva alguns minutos. Repita até os dois mostrarem `ACTIVE`:

```powershell
foreach ($a in $AMB_SA, $AMB_US) { aws datazone get-environment --region $SA --domain-identifier $DOMINIO --identifier $a --query status --output text }
```

Se um deles falhar, apague-o (`aws datazone delete-environment`) e crie de novo.

## 8. Criar as tabelas DynamoDB de teste

**Por quê:** são a origem dos dados. Precisam de *Streams* (para capturar alterações) e *PITR* (para a carga inicial).
Se você já tem tabelas reais com os dois, pule este passo.

```powershell
terraform -chdir="$EX_REPO\mock\terraform" init
terraform -chdir="$EX_REPO\mock\terraform" apply -var="allowed_account_id=$CONTA"
cd $EX_REPO
python mock/data/load_data.py --region $US --vendas 1000
```

A carga vem **antes** da captura (passo 11), para os dados existentes entrarem pela carga inicial. O `--vendas 1000`
reduz o volume de teste, que por padrão é de 100.000.

## 9. Criar a camada RAW

**Por quê:** cria o bucket RAW, a chave KMS que o criptografa e os databases `raw` e `trusted` no Glue.

O `extract_dynamodb2` traz valores de exemplo no lugar da conta e dos buckets. Preencha os reais:

```powershell
cd $EX_REPO
$env:DATALAKE_ACCOUNT_ID = $CONTA
$env:RAW_BUCKET = $RAW
$env:KMS_OPTIONAL = "1"
$env:ALARM_EMAILS = $EMAIL
$env:SOURCE_ACCOUNT_IDS = "local=$CONTA"
$env:PYTHONUTF8 = "1"
python scripts/ci_config.py
```

> Esse comando altera `config.yaml` e `sources/`. **Não faça commit** dessas alterações: o repositório é público e elas
> têm o número da conta e o seu e-mail. O passo 12 as desfaz.

```powershell
terraform -chdir="$EX_REPO\infra\datalake" init -reconfigure -backend-config="bucket=$STATE_US" -backend-config="key=datalake/raw.tfstate" -backend-config="region=$US" -backend-config="encrypt=true" -backend-config="use_lockfile=true"
terraform -chdir="$EX_REPO\infra\datalake" apply -var="use_permissions_boundary=false"
```

`use_permissions_boundary=false` porque o limite de permissões só é criado no caminho com pipeline.

Agora informe a chave criada, que os próximos passos usam:

```powershell
$KMS_ARN = terraform -chdir="$EX_REPO\infra\datalake" output -raw raw_kms_key_arn
$env:RAW_KMS_KEY_ID = $KMS_ARN.Split("/")[-1]
Remove-Item Env:KMS_OPTIONAL
python scripts/ci_config.py
```

## 10. Fazer a carga inicial

**Por quê:** o stream só entrega alterações novas. O que já estava nas tabelas vem de uma exportação (PITR).

```powershell
python scripts/initial_load.py --all --source local --wait
python scripts/load_initial_to_raw.py --all --source local
```

## 11. Ligar a captura de alterações

**Por quê:** cria a Lambda que lê os streams e grava no RAW, com fila de falhas, alarmes e a tabela de parâmetros.
A partir daqui, cada inserção, alteração ou exclusão chega ao RAW em poucos minutos.

```powershell
terraform -chdir="$EX_REPO\infra\producer" init -reconfigure -backend-config="bucket=$STATE_US" -backend-config="key=producer/local.tfstate" -backend-config="region=$US" -backend-config="encrypt=true" -backend-config="use_lockfile=true"
terraform -chdir="$EX_REPO\infra\producer" apply -var="source_name=local" -var="use_permissions_boundary=false"
```

Confirme a inscrição no e-mail que a AWS envia, ou os alarmes não chegam.

## 12. Criar as visões tipadas

**Por quê:** o RAW guarda cada alteração como JSON. A visão `trusted` mostra o estado atual, com uma coluna por
campo, que é o que as pessoas consultam.

```powershell
python scripts/apply_trusted_views.py
git checkout -- config.yaml sources
```

O segundo comando desfaz o preenchimento do passo 9.

## 13. Criar os data sources

**Por quê:** o data source é o que lê o Glue e cria os *assets* no catálogo. `--publish-on-import` publica cada um,
para aparecer a todo o domínio, e não só ao projeto.

```powershell
function New-DataSource($nome, $ambiente, $databases) {
    $filtros = ($databases | ForEach-Object { '{"databaseName":"' + $_ + '","filterExpressions":[{"type":"INCLUDE","expression":"*"}]}' }) -join ","
    "{`"glueRunConfiguration`":{`"dataAccessRole`":`"arn:aws:iam::${CONTA}:role/$ACESSO`",`"relationalFilterConfigurations`":[$filtros]}}" | Set-Content "$PASTA\$nome.json" -Encoding ascii
    aws datazone create-data-source --region $SA --domain-identifier $DOMINIO --project-identifier $PROJETO --environment-identifier $ambiente --name $nome --type GLUE --enable-setting ENABLED --publish-on-import --configuration "file://$PASTA\$nome.json" --query id --output text
}
$DS_DYNAMO = New-DataSource "glue-dynamodb" $AMB_US @("raw", "trusted")
aws datazone get-data-source --region $SA --domain-identifier $DOMINIO --identifier $DS_DYNAMO --query status --output text
```

Precisa mostrar `READY`. Para publicar outro database, chame `New-DataSource` com o ambiente da região dele. Com `FAILED_CREATION`, apague e crie de novo: ele não se recupera sozinho.

## 14. Publicar os metadados

**Por quê:** o data source só traz nomes e tipos. Descrições, dono, classificação, dado pessoal e frequência vêm dos
arquivos `tables/*.yaml`, e este script os grava nos assets. É o que o CodePipeline faz no caminho automático.

```powershell
cd $DZ_REPO
$env:ORIGEM_NOME = "dynamodb"
$env:ORIGEM_DIR = $EX_REPO
$env:GLUE_DATABASE = "raw"
$env:GLUE_DATABASE_VISAO = "trusted"
$env:GLUE_REGIAO = $US
$env:TABELA_PREFIXO = "dynamodb_"
$env:PADRAO_OWNER = "squad-dados"
$env:PADRAO_DOMAIN = "comercial"
$env:PADRAO_CLASSIFICATION = "confidential"
$env:DATAZONE_DOMAIN_ID = $DOMINIO
# projeto e data source são descobertos pelo GLUE_DATABASE (opcional: $env:DATAZONE_PROJECT = "produtor")
Remove-Item Env:DATAZONE_SYNC_ROLE_ARN -ErrorAction SilentlyContinue
python scripts/publicar_metadados.py validar
python scripts/publicar_metadados.py publicar
```

Sem `DATAZONE_SYNC_ROLE_ARN`, o script usa a sua credencial, que precisa ser membro do projeto (passo 6).

## 15. Conferir

**Por quê:** confirma que o fluxo está ligado de ponta a ponta, e não só que os comandos terminaram.

1. No console do DataZone, abra o domínio `catalogo-dados` e clique em **Open data portal**.
2. Pesquise `vendas`. Devem aparecer `dynamodb_vendas` e `local_vendas`.
3. Abra `local_vendas`: a página mostra a frequência, os dados pessoais e a descrição de cada coluna.

## 16. Passar para o caminho automático (opcional)

**Por quê:** a partir daqui, cada push em `tables/*.yaml` publica sozinho, sem você repetir o passo 14.

1. Crie `cadastrados/dynamodb.yaml` com os IDs deste ambiente (`$PROJETO` e `$DS_DYNAMO`), seguindo o modelo
   `cadastrados/exemplo.yaml.example`, e confira com `python scripts/validar_cadastrados.py`.
2. Crie os pipelines com [CODEPIPELINE.md](CODEPIPELINE.md#como-instalar) ou rodando o `deploy`
   ([COMO_EXECUTAR.md](COMO_EXECUTAR.md)).

---

## Depois de criado: mudanças do dia a dia

| Mudança | Passos a repetir | Por quê |
|---|---|---|
| Só textos (descrição, dono, dado pessoal) | 14 | o Glue não muda |
| Tabela nova | 8 (se for de teste), 9, 10, 11, 12, 14 | precisa de tabela Glue, carga, captura e asset |
| Colunas de uma tabela | 9, 11, 12, 14 | o formato muda: a tabela Glue é recriada |

Nos passos 9 a 12, preencha os valores de novo com `ci_config.py` e desfaça no fim. Numa janela nova do PowerShell,
redefina antes as variáveis do passo 1 e recupere os IDs:

```powershell
$DOMINIO = aws datazone list-domains --region $SA --query "items[?name=='catalogo-dados'].id | [0]" --output text
$PROJETO = aws datazone list-projects --region $SA --domain-identifier $DOMINIO --query "items[?name=='produtor'].id | [0]" --output text
$DS_DYNAMO = aws datazone list-data-sources --region $SA --domain-identifier $DOMINIO --project-identifier $PROJETO --query "items[?name=='glue-dynamodb'].dataSourceId | [0]" --output text
```

## Remover tudo

A ordem é a **inversa** da criação, porque cada recurso depende dos anteriores. **A remoção não pode ser desfeita.**

1. **Assets:** no portal, despublique e apague cada um. Um data source com assets publicados não é apagado.
2. **DataZone:** apague, nesta ordem, data sources, ambientes (espere terminar), perfis, projeto e domínio
   (`aws datazone delete-domain --skip-deletion-check`).
3. **Captura e RAW:** `terraform destroy` em `infra\producer` e depois em `infra\datalake` do `extract_dynamodb2`, com as
   mesmas variáveis dos passos 9 e 11 (preencha com `ci_config.py` antes).
4. **Tabelas de teste:** `terraform destroy` em `mock\terraform`.
5. **Pipelines (se criou):** `terraform destroy` em `infra\pipeline`, ou apague os arquivos de `cadastrados/` e rode o deploy.
6. **Roles:** desanexe as políticas e apague as três roles dos passos 3 e 4. Remova-as também dos administradores do
   Lake Formation (nas duas regiões), senão a próxima alteração ali falha com *invalid principal*.
7. **Buckets:** no console do S3, **Empty** e depois **Delete**. Os de state por último, pois o Terraform precisa deles.

## Problemas comuns

| Sintoma | Causa provável | O que fazer |
|---|---|---|
| Erro citando a role ao criar domínio ou ambiente | role recém-criada | espere e repita |
| `EntityAlreadyExists` | a role já existe na conta | pule o `create-role` |
| Ambiente falha com `Database already exists` | sobra de uma tentativa anterior | apague o ambiente e crie de novo |
| `asset da tabela ... não encontrado` | o data source não inclui o database | confira o passo 13 |
| `AccessDeniedException` no passo 14 | sua credencial não é membro do projeto | adicione-a como membro no portal |
| `valores de exemplo sem secret correspondente` | falta uma variável do passo 9 | defina e rode `ci_config.py` de novo |
