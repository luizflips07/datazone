# Publicação com CodePipeline e CodeBuild

Este repositório guarda o código e a infraestrutura. Cada database a publicar é um arquivo em
[`cadastrados/`](../cadastrados/). Os repositórios de dados (as **origens**) só guardam os arquivos `tables/*.yaml`.
Quando um desses arquivos é criado ou alterado, o pipeline da origem leva os metadados dele para o asset da tabela
no DataZone.

O repositório **não cria database nem tabela**: ele só lê os que já existem no Glue.

## Os pipelines

```mermaid
flowchart LR
    subgraph O["Repositórios de dados"]
        A["extract_dynamodb2<br/>tables/*.yaml"]
        B["outro repositório<br/>tables/*.yaml"]
    end
    D["Este repositório<br/>cadastrados/*.yaml + código"]
    A -->|push| PA["CodePipeline<br/>origem-dynamodb"]
    B -->|push| PB["CodePipeline<br/>origem-outro"]
    D -.->|código| PA
    D -.->|código| PB
    PA --> DZ["Asset no DataZone"]
    PB --> DZ
```

Existe **um pipeline por arquivo de `cadastrados/`**:

| Pipeline | Dispara quando | Estágios |
|---|---|---|
| `<project>-origem-<nome>` | muda `tables/*.yaml` no repositório do arquivo | Source → Validar → PublicarDataZone |

Quem cria esses pipelines é o workflow `deploy` do GitHub Actions. Ele só cria os recursos. Quem publica é o pipeline.

## Cadastrar um database

Crie `cadastrados/<origem>.yaml`. O nome do arquivo é o nome da origem (até 30 caracteres: minúsculas, números e hífen).
O modelo está em [`cadastrados/exemplo.yaml.example`](../cadastrados/exemplo.yaml.example). Arquivos `.example` são ignorados.

| Campo | Obrigatório | O que é |
|---|---|---|
| `repositorio` | sim | `dono/repositorio` que tem a pasta `tables/` e dispara o pipeline |
| `branch` | não (`main`) | branch observada |
| `glue_database` | sim | database Glue com as tabelas, que já precisa existir |
| `glue_database_visao` | não | database das views tipadas (ex.: `trusted`); os metadados vão também para elas |
| `glue_regiao` | não (região do `config.yaml`) | região do Glue |
| `tabela_prefixo` | não | tabela Glue = `<prefixo><table_name>` do arquivo |
| `datazone_project_id` | sim | projeto do DataZone dono do data source |
| `datazone_data_source_id` | sim | data source Glue desse database |
| `owner`, `domain`, `classification` | não | valores usados quando o arquivo da tabela não informa |

Confira antes de enviar:

```powershell
python scripts/validar_cadastrados.py
```

Depois do push na `main`, o `deploy` cria o pipeline (passo de aprovação incluído). Para remover um database,
apague o arquivo: o pipeline e o projeto CodeBuild são destruídos, e os assets já publicados continuam no DataZone.

## O que o pipeline de uma origem faz

1. **Source:** baixa a origem e o código deste repositório.
2. **Validar:** confere todos os arquivos em `tables/`. Subpastas, como `_examples`, são ignoradas.
3. **PublicarDataZone:**
   1. espera as tabelas existirem no Glue (até 30 minutos), porque quem as cria é o deploy da própria origem;
   2. roda o data source do DataZone, que cria os assets;
   3. grava os metadados do arquivo em cada asset e publica a revisão nova.

Rodar de novo sem mudança nos arquivos não cria revisão.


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

Você precisa de: bucket de state e domínio e projeto do DataZone ([como criar](CRIAR_DOMINIO_PROJETO.md)).
O passo a passo completo, com secrets e environment do GitHub, está em [COMO_EXECUTAR.md](COMO_EXECUTAR.md). Resumo:

1. **Governança** (à mão, uma vez): `infra/governance` cria a role `<project>-datazone-sync`, que só aceita a role
   `<project>-codebuild-publicar` da conta produtora.
2. **Produtora** (à mão, uma vez): `infra/github_oidc` cria o OIDC do GitHub, a chave KMS do state e a role
   `gha-<project>-infra`, usada pelo `deploy`.
3. **DataZone:** crie o data source Glue de cada database, com **publicação automática**, e deixe a role
   `<project>-datazone-sync` como membro do projeto dono dele.
4. **GitHub:** cadastre os secrets, crie o environment `infra-prod` (com aprovação) e envie o código para a `main`.
5. **Cadastrar:** crie os arquivos em `cadastrados/`. O `deploy` cria os pipelines.
6. **Conexão:** a conexão com o GitHub nasce **pendente**. No console da AWS: **Developer Tools → Settings →
   Connections**, abra a conexão, clique em **Update pending connection** e dê acesso a este repositório e a cada origem.
7. **Primeira execução:** no CodePipeline, abra o pipeline e clique em **Release change**.

Sem o GitHub Actions, aplique `infra/pipeline` à mão: veja [CRIACAO_MANUAL.md](CRIACAO_MANUAL.md).

## Limites

- As tabelas Glue das origens precisam estar na **mesma conta AWS** dos pipelines.
- O data source do DataZone lê o Glue da região do ambiente dele. Uma origem em outra região precisa de um
  ambiente do DataZone nessa região.
- Apagar um arquivo em `tables/` não remove o asset.

## Problemas comuns

| Mensagem | O que fazer |
|---|---|
| `tabelas não encontradas no Glue` | faça o deploy da origem (que cria as tabelas) e clique em **Release change** |
| `asset da tabela ... não encontrado` | o data source não inclui o database da origem |
| `metadata.owner ausente` | preencha no arquivo da tabela ou no `owner` do arquivo de `cadastrados/` |
| `AccessDenied` no `AssumeRole` | aplique de novo `infra/governance` |
| Source falha com erro de conexão | passo 6 |
| `deploy` falha em `validar` com erro de `cadastrados/` | rode `python scripts/validar_cadastrados.py` e corrija |

Os logs ficam no CloudWatch, no grupo `/aws/codebuild/<project>`.
