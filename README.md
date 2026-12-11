# Terraform → Glue Data Catalog → Amazon DataZone

Pipeline que cria tabelas no Glue Data Catalog da conta produtora (Paraguai) e publica no catálogo do Amazon DataZone,
na conta central de governança. Tudo acontece dentro do próprio pipeline: sem SNS, SQS, Lambda ou Scheduler.

**O deploy só fica verde se a sincronização com o DataZone terminar com sucesso.**

Para configurar e rodar, siga o **[passo a passo](docs/COMO_EXECUTAR.md)**. Ele parte do zero, em qualquer conta AWS
e repositório GitHub: nenhum valor de uma conta específica fica no código.

Para criar uma **cópia deste repositório** com outro nome, [abra uma issue](docs/CLONE_POR_ISSUE.md) pelo modelo
*Clonar este repositório*. A automação cria um repositório privado, grava o `config.yaml` e cadastra a variável,
os environments e os secrets do GitHub Actions com os valores informados no formulário.

> **CodePipeline:** o deploy automático agora roda no AWS CodePipeline e CodeBuild, e outros repositórios podem
> publicar metadados no DataZone alterando `tables/*.yaml`. Veja **[docs/CODEPIPELINE.md](docs/CODEPIPELINE.md)**.
> O fluxo abaixo, no GitHub Actions, continua disponível para execução manual.

## O fluxo

```mermaid
flowchart LR
    subgraph P["Conta AWS Paraguai (produtora) · sa-east-1"]
        V["1. validar"] -->|ok| A["2. apply"]
        A -->|cria ou atualiza| G[("Glue Data Catalog")]
        A -->|ok| S["3. sync-datazone"]
        ST[("State no S3<br/>criptografado com KMS")] -.- A
    end
    subgraph C["Conta AWS Governança · sa-east-1"]
        R["Role de sync"] -->|StartDataSourceRun| DZ["Amazon DataZone<br/>data source Glue"]
        DZ -->|publica| CAT["Catálogo DataZone"]
    end
    GIT["Git: tabela.tf + metadados"] --> V
    S -->|sts:AssumeRole| R
    DZ -.->|lê as tabelas| G
```

Se um estágio falha, os seguintes não rodam e o pipeline fica vermelho.

### 1. validar

Não acessa a AWS. Roda em todo Pull Request e de novo antes de cada deploy.

| Verificação | Ferramenta | O que barra |
|---|---|---|
| Metadados obrigatórios | OPA/conftest (`policy/`) | tabela sem dono, domínio, descrição, classificação ou comentário de coluna |
| Formato e sintaxe | `terraform fmt` e `validate` | Terraform mal formado |
| Segurança da infraestrutura | Checkov | configurações inseguras |
| Código do sync | ruff e pytest | erros no script |

### 2. apply

Assume a role da conta produtora por OIDC (sem chaves fixas no GitHub), roda `terraform plan` e `terraform apply`
e cria ou atualiza o database e as tabelas no Glue. Antes de gravar, o módulo da tabela confere os metadados de novo
(`lifecycle precondition`), o que vale também para um apply feito à mão.

### 3. sync-datazone

Só roda se o apply passou.

1. Assume uma role na conta produtora que só serve para o passo seguinte.
2. Faz `sts:AssumeRole` na role de sync da conta de governança.
3. Chama `StartDataSourceRun` no data source do produtor.
4. Consulta `GetDataSourceRun` a cada 15 segundos até o run terminar.

| Resultado do run | Pipeline |
|---|---|
| `SUCCESS`, sem falhas, ao menos um asset | 🟢 verde |
| `FAILED`, `PARTIALLY_SUCCEEDED` ou algum asset com falha | 🔴 vermelho |
| Nenhum asset processado (filtro do data source errado) | 🔴 vermelho |
| Já existe outro run em andamento | espera e inicia o próprio |
| Passou de 15 minutos (`sync.timeout_seconds`) | 🔴 vermelho |

O estágio é idempotente: rodar de novo é a forma de tentar outra vez.

## Formas de executar

| Como | Quando acontece |
|---|---|
| Pull Request | roda só o `validar` |
| Merge na `main` | fluxo completo, automático |
| Manual, modo `completo` | fluxo completo |
| Manual, modo `plan` | mostra o que mudaria, sem alterar nada |
| Manual, modo `sync` | só publica no DataZone, sem Terraform |

A execução manual fica em **Actions → deploy → Run workflow**. Detalhes no [passo a passo](docs/COMO_EXECUTAR.md#executar-o-fluxo).

## Como adicionar uma tabela

Crie `infra/producer/tabela_<nome>.tf`:

```hcl
module "tabela_clientes" {
  source        = "../modules/glue_table"
  database_name = aws_glue_catalog_database.this.name
  name          = "clientes"
  location      = "s3://${local.data_bucket}/clientes/"

  metadata = {
    description    = "Cadastro de clientes"
    owner          = "squad-dados"
    domain         = "comercial"
    classification = "confidential" # public, internal, confidential ou restricted
  }

  columns = [
    { name = "id_cliente", type = "string", comment = "Identificador do cliente" },
    { name = "nome", type = "string", comment = "Nome completo" },
  ]
}
```

Todos os campos de `metadata` e o `comment` de cada coluna são obrigatórios. As tabelas são criadas no formato Parquet.

## Estrutura do projeto

| Caminho | Conteúdo |
|---|---|
| `config.yaml` | região, database, bucket de dados e tempos do sync |
| `.github/workflows/validate.yml` | estágio validar |
| `.github/workflows/deploy.yml` | fluxo completo e execução manual |
| `infra/producer/` | database e tabelas (um arquivo por tabela) |
| `infra/modules/glue_table/` | módulo padrão de tabela |
| `infra/github_oidc/` | OIDC, roles do pipeline e chave KMS (aplicado à mão) |
| `infra/governance/` | role de sync na conta de governança (aplicado à mão) |
| `policy/` | regras de metadados e os testes delas |
| `scripts/datazone_sync.py` | dispara e acompanha o data source run |
| `tests/` | testes dos scripts |
| `.github/workflows/clone.yml` | cria uma cópia do repositório a partir de uma issue |
| `docs/CLONE_POR_ISSUE.md` | [como clonar por issue](docs/CLONE_POR_ISSUE.md) |
| `testes/` | scripts que executam todos os testes (locais e na AWS) |
| `docs/COMO_EXECUTAR.md` | passo a passo |
| `docs/CODEPIPELINE.md` | [pipelines na AWS, padrão do arquivo de tabela e instalação](docs/CODEPIPELINE.md) |
| `infra/pipeline/`, `pipeline/` | Terraform do CodePipeline e os buildspecs |
| `scripts/publicar_metadados.py` | leva os metadados dos arquivos das origens aos assets |
| `docs/VARIAVEIS.md` | [todas as variáveis, onde são criadas e os valores aceitos](docs/VARIAVEIS.md) |
| `docs/CRIAR_DOMINIO_PROJETO.md` | [criação manual do domínio e do projeto no DataZone](docs/CRIAR_DOMINIO_PROJETO.md) |
| `docs/TESTES.md` | [o que é testado e como rodar](docs/TESTES.md) |

## Segurança

- Sem chaves de acesso no GitHub: autenticação por OIDC, restrita a este repositório e a cada environment.
- A role do `apply` não tem acesso à conta de governança.
- A role do `sync` não altera nada na conta produtora.
- A role de governança só tem `datazone:StartDataSourceRun` e `datazone:GetDataSourceRun`.

## Limitações

- A documentação IAM do DataZone não lista tipo de recurso para essas duas ações, então a política usa `Resource: "*"`.
  O limite a um data source vem de a role ser membro de um único projeto no DataZone.
- O script confere o resultado do run como um todo. Uma tabela fora do filtro do data source não é detectada se
  houver outras dentro dele.
- A conta produtora passa a ter acesso à governança, e o tempo de espera do sync consome minutos de execução.

## Sobre o diagrama original

O desenho do cenário usa CodePipeline e CodeBuild. Esta implementação usa GitHub Actions: cada CodeBuild do desenho
virou um job.
