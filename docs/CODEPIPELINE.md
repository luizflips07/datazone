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
    A -->|push| P["CodePipeline único<br/>publicar"]
    B -->|push| P
    D -.->|código| P
    P --> DZ["Assets no DataZone"]
```

Existe **um único pipeline para todos os repositórios** de `cadastrados/`:

| Pipeline | Dispara quando | Estágios |
|---|---|---|
| `<project>-publish` | muda `tables/*.yaml` em qualquer repositório cadastrado | Source → Publicar |

- **Source:** uma ação para este repositório (código) e uma por arquivo de `cadastrados/`. Cada repositório tem o seu gatilho, restrito a `tables/*.yaml` e à branch dele.
- **Publicar:** uma ação CodeBuild por arquivo, em paralelo. Uma falha num repositório não impede os outros de publicar.
- Qualquer push inicia uma execução que passa por **todos** os repositórios. A publicação é idempotente, então os que não mudaram terminam sem criar revisão (cada um ainda dispara o data source run).
- Execuções são enfileiradas (`QUEUED`), na ordem dos pushes.

Quem cria esse pipeline é o workflow `deploy` do GitHub Actions. Ele só cria os recursos. Quem publica é o pipeline.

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
| `datazone_project` | não | nome do projeto do DataZone; só para desempatar quando mais de um data source inclui o database |
| `datazone_project_id`, `datazone_data_source_id` | não | IDs fixos. Sem eles, o projeto e o data source são descobertos pelo `glue_database` na hora de publicar (`datazone_data_source_id` exige o projeto) |
| `owner`, `domain`, `classification` | não | valores usados quando o arquivo da tabela não informa |

Confira antes de enviar (o `validate` roda as duas verificações, a segunda em OPA/Rego):

```powershell
python scripts/validar_cadastrados.py
```

Os requisitos também estão em `policy/cadastrados.rego`: campos obrigatórios, campos desconhecidos, formato de
`repositorio` e de `glue_regiao`, `classification` válida e valores de exemplo.

Depois do push na `main`, o `deploy` atualiza o pipeline: acrescenta a fonte e a ação do repositório novo. Para remover um database,
apague o arquivo: a ação e o projeto CodeBuild são removidos, e os assets já publicados continuam no DataZone.

## O que a ação de publicação de cada repositório faz

1. **Source:** baixa o repositório de origem e o código deste repositório.
2. **Validar:** confere todos os arquivos em `tables/`. Subpastas, como `_examples`, são ignoradas. Arquivo inválido
   falha a ação desse repositório antes de qualquer publicação.
3. **Publicar:**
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

### Filtro de colunas com dado pessoal (desligado por padrão)

Com `datazone.filtro_dado_pessoal: true` no `config.yaml`, a publicação cria ou atualiza o filtro
`without_personal_data` em cada asset com coluna pessoal. Na RAW, ele esconde também `newimage`, `oldimage` e,
se a chave for pessoal, `keys`.

- **Vale sem `glue_database_visao`.** A tabela com `newimage` ou `oldimage` é tratada como RAW.
- **O filtro não bloqueia nada sozinho.** Ao aprovar uma assinatura no portal, escolha o filtro.
- **Quem aprova precisa ser dono do projeto.** Informe os usuários IAM na variável `DATAZONE_DONOS` do GitHub
  e rode o deploy.
- **Só vale para acesso concedido pelo DataZone.** Quem tem permissão direta no S3 ou no IAM vê tudo.
- **Exige Lake Formation.** A tabela precisa ser gerenciada por ele e sem `IAMAllowedPrincipals`.
- **Nada é apagado.** Se as colunas deixarem de ser pessoais, remova o filtro à mão.
- **Ainda não testado na AWS**, em especial em views do Athena e em colunas de partição.

Para criar e publicar tudo sem pipeline, veja [CRIACAO_MANUAL.md](CRIACAO_MANUAL.md).

## Usar um DataZone que já existe

Preencha no `config.yaml`:

```yaml
datazone:
  domain_id: "dzd-abc123def456"
  project_id: "abc123def456"   # opcional
```

O deploy **não cria nada no DataZone** (domínio, blueprint, projeto, ambiente, membros ou data source) e
`DATAZONE_DONOS` é ignorada. Ele cria só a role `<project>-datazone-sync`, o CodePipeline e os CodeBuild,
que publicam os metadados nos assets.

O dono do DataZone precisa deixar pronto:

1. Domínio na mesma conta e região do `config.yaml`.
2. A role `<project>-datazone-sync` (criada no primeiro deploy) como membro **contribuidor** do projeto.
3. Um data source Glue no projeto que inclua o `glue_database` (e o `glue_database_visao`) de cada arquivo
   de `cadastrados/`, com acesso às tabelas.

Sem `project_id`, o projeto é descoberto pelo database entre os que a role enxerga. O data source é sempre
descoberto pelo database; `datazone_data_source_id` no arquivo de `cadastrados/` fixa um.

## Como instalar

Você precisa de: bucket de state e dos databases Glue a publicar. O domínio, o projeto e os data sources do DataZone o deploy cria.
O passo a passo completo, com secrets e environment do GitHub, está em [COMO_EXECUTAR.md](COMO_EXECUTAR.md). Resumo:

1. **Único passo manual:** `infra/github_oidc` cria (ou reaproveita, se já existir) o OIDC do GitHub, a chave KMS
   do state e a role `gha-<project>-infra`, usada pelo `deploy`. Cole os ARNs da saída (`terraform output -raw config_yaml`)
   no `config.yaml`. **Daqui em diante o GitHub Actions cria o resto.**
2. **GitHub:** cadastre o secret `TFSTATE_BUCKET` e a variável `AWS_REGION`, crie o environment `infra-prod` (sem aprovação; a aprovação é a do PR) e envie o código para a `main`.
3. **Cadastrar:** crie os arquivos em `cadastrados/`. O `deploy` cria, nesta ordem: a role `<project>-datazone-sync` (`infra/governance`),
   o catálogo do DataZone (`scripts/provisionar_catalogo.py`: domínio, projeto, ambiente e um data source por arquivo, com os IDs gravados no SSM)
   e o pipeline com os projetos CodeBuild (`infra/pipeline`, que lê o SSM).
4. **Conexão:** a conexão com o GitHub nasce **pendente**. No console da AWS: **Developer Tools → Settings →
   Connections**, abra a conexão, clique em **Update pending connection** e dê acesso a este repositório e a cada origem.
5. **Primeira execução:** no CodePipeline, abra o pipeline e clique em **Release change**.

Sem o GitHub Actions, aplique `infra/pipeline` à mão: veja [CRIACAO_MANUAL.md](CRIACAO_MANUAL.md).

## Limites

- As tabelas Glue das origens precisam estar na **mesma conta AWS** dos pipelines.
- O data source do DataZone lê o Glue da região do ambiente dele. Uma origem em outra região precisa de um
  ambiente do DataZone nessa região.
- Apagar um arquivo em `tables/` não remove o asset.
- `cadastrados/` precisa ter ao menos um arquivo `.yaml`: sem nenhum, o pipeline não é criado e o `terraform validate` falha.
- Um pipeline aceita até 50 ações por estágio, então até cerca de 49 repositórios cadastrados.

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
