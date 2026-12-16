# Publicação com CodePipeline e CodeBuild

Este repositório guarda o código e a infraestrutura. Outros repositórios (as **origens**) só guardam os arquivos
`tables/*.yaml`. Quando um desses arquivos é criado ou alterado, um pipeline leva os metadados dele para o asset
da tabela no DataZone.

## Os pipelines

```mermaid
flowchart LR
    subgraph O["Repositórios de origem"]
        A["extract_dynamodb2<br/>tables/*.yaml"]
        B["outra origem<br/>tables/*.yaml"]
    end
    D["Repositório datazone<br/>código + Terraform"]
    A -->|push| PA["CodePipeline<br/>origem-dynamodb"]
    B -->|push| PB["CodePipeline<br/>origem-outra"]
    D -.->|código| PA
    D -.->|código| PB
    D -->|push| PE["CodePipeline<br/>estrutura"]
    PA --> DZ["Asset no DataZone"]
    PB --> DZ
    PE --> G["Tabelas Glue"] --> DZ
```

| Pipeline | Dispara quando | Estágios |
|---|---|---|
| `<project>-origem-<nome>` (um por origem) | muda `tables/*.yaml` na origem | Source → Validar → PublicarDataZone |
| `<project>-estrutura` | muda `infra/producer/`, `infra/modules/` ou `config.yaml` aqui | Source → Validar → Apply → SyncDataZone |

## O que o pipeline de uma origem faz

1. **Source:** baixa a origem e o código deste repositório.
2. **Validar:** confere todos os arquivos em `tables/`. Subpastas, como `_examples`, são ignoradas.
3. **PublicarDataZone:**
   1. espera as tabelas existirem no Glue (até 30 minutos), porque quem as cria é o deploy da própria origem;
   2. roda o data source do DataZone, que cria os assets;
   3. grava os metadados do arquivo em cada asset e publica a revisão nova.

Rodar de novo sem mudança nos arquivos não cria revisão.

O pipeline da estrutura não cria tabelas de exemplo. A `vendas` fica em `infra/exemplos` e é [criada só à mão](COMO_EXECUTAR.md#criar-a-tabela-de-exemplo-manual-para-testes): faça isso antes de usar o próprio `datazone` como origem de teste.

## Padrão do arquivo de tabela

Todas as origens usam o mesmo formato:

```yaml
table_name: clientes              # obrigatório
glue_table: dynamodb_clientes     # opcional (padrão: <prefixo da origem> + table_name)

metadata:                         # opcional: o que faltar vem do padrão da origem
  description: Cadastro de clientes
  owner: squad-crm
  domain: comercial
  classification: confidential    # public, internal, confidential ou restricted
  update_frequency: tempo_real    # tempo_real, horaria, diaria, semanal, mensal ou sob_demanda

keys: [id]                        # opcional
partition_by: uf                  # opcional

columns:                          # obrigatório, ao menos uma
  - { name: id, dynamo: S, comment: Identificador do cliente, personal_data: true }   # personal_data: opcional
  - { name: criado_em, type: timestamp, comment: Data do cadastro }
```

Campos que a origem usa para outras coisas (`source`, `streaming`) são ignorados. Os arquivos atuais do
`extract_dynamodb2` funcionam sem alteração.

## Para onde vai cada metadado

| No arquivo | No asset do DataZone |
|---|---|
| `metadata.description` | descrição e resumo |
| `owner`, `domain`, `classification`, `keys`, `partition_by` | texto da página do asset (*README*) |
| `columns` | tabela de colunas no *README* |
| `description` ou `comment` da coluna | descrição da coluna, se ela existir na tabela Glue |
| `update_frequency` | "Frequência de atualização" no *README* |
| `personal_data` da coluna | lista "Dados pessoais" e coluna no *README*; a descrição da coluna ganha "(dado pessoal)". Na tabela RAW, também `newimage`, `oldimage` e, se for o caso, `keys` |

Com `glue_database_visao`, os metadados vão para **dois assets**: a tabela e a visão `<source>_<table_name>` desse database. As colunas do arquivo são descritas na visão; o data source precisa incluir os dois databases.

Na tabela RAW do `extract_dynamodb2`, as colunas do Glue são as do envelope CDC, e não as do arquivo. Por isso
as colunas do arquivo aparecem no *README* do asset.

Para criar e publicar tudo sem pipeline, veja [CRIACAO_MANUAL.md](CRIACAO_MANUAL.md).

## Como instalar

Você precisa de: bucket de state, chave KMS (`infra/github_oidc`), domínio e projeto do DataZone
([como criar](CRIAR_DOMINIO_PROJETO.md)).

### 1. Atualizar a role da governança

Ela ganhou permissão para gravar metadados e passou a aceitar o CodeBuild:

```powershell
terraform -chdir=infra/governance apply -var="producer_account_id=<conta produtora>"
```

(Antes, rode o `terraform init` do passo 3 do [COMO_EXECUTAR.md](COMO_EXECUTAR.md).)

### 2. Preparar cada origem no DataZone

- Crie um data source Glue apontando para o database da origem, com **publicação automática**.
- Garanta que a role `<project>-datazone-sync` é membro do projeto dono desse data source.

### 3. Enviar este código para o GitHub

Os pipelines leem o código do repositório, então ele precisa estar na `main`.

### 4. Criar os pipelines

```powershell
Copy-Item infra\pipeline\terraform.tfvars.example infra\pipeline\terraform.tfvars
```

Preencha o `terraform.tfvars` (não vai para o Git). Depois:

```powershell
terraform -chdir=infra/pipeline init -backend-config="bucket=<bucket de state>" -backend-config="key=datazone/pipeline.tfstate" -backend-config="region=sa-east-1" -backend-config="encrypt=true" -backend-config="use_lockfile=true"
```

```powershell
terraform -chdir=infra/pipeline apply
```

### 5. Autorizar o GitHub

A conexão nasce **pendente**. No console da AWS: **Developer Tools → Settings → Connections**, abra a conexão,
clique em **Update pending connection** e dê acesso a este repositório e a cada origem.

### 6. Primeira execução

No CodePipeline, abra o pipeline e clique em **Release change**.

## Adicionar uma origem

Acrescente um bloco em `origens` no `terraform.tfvars`, faça o passo 2, libere o repositório na conexão e rode
`terraform apply`. Nada muda no repositório de origem.

## Limites

- As tabelas Glue das origens precisam estar na **mesma conta AWS** dos pipelines.
- O data source do DataZone lê o Glue da região do ambiente dele. Uma origem em outra região precisa de um
  ambiente do DataZone nessa região.
- Apagar um arquivo em `tables/` não remove o asset.
- O workflow `deploy` do GitHub Actions continua disponível só para execução manual.

## Problemas comuns

| Mensagem | O que fazer |
|---|---|
| `tabelas não encontradas no Glue` | faça o deploy da origem e clique em **Release change** |
| `asset da tabela ... não encontrado` | o data source não inclui o database da origem |
| `metadata.owner ausente` | preencha no arquivo ou no padrão da origem |
| `AccessDenied` no `AssumeRole` | refaça o passo 1 |
| Source falha com erro de conexão | passo 5 |

Os logs ficam no CloudWatch, no grupo `/aws/codebuild/<project>`.
