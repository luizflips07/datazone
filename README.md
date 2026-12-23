# Publicação de metadados no Amazon DataZone

Este repositório **não cria database nem tabela**. Ele só lê os databases do Glue que forem cadastrados na pasta
[`cadastrados/`](cadastrados/) e publica os metadados deles no catálogo do Amazon DataZone.

Há duas partes, com responsabilidades separadas:

| Parte | O que faz | Onde roda |
|---|---|---|
| **Criar os recursos** | para cada arquivo de `cadastrados/`, cria um CodePipeline, um projeto CodeBuild e as roles | workflow `deploy` (GitHub Actions, com aprovação) |
| **Publicar** | leva os metadados dos arquivos `tables/*.yaml` de outro repositório para os assets do DataZone | CodePipeline, disparado por push nesse outro repositório |

Para configurar e rodar, siga o **[passo a passo](docs/COMO_EXECUTAR.md)**. Ele parte do zero, em qualquer conta AWS
e repositório GitHub: nenhum valor de uma conta específica fica no código.

## O fluxo

```mermaid
flowchart LR
    subgraph R["Este repositório"]
        C["cadastrados/*.yaml<br/>um arquivo por database"] -->|push na main| D["GitHub Actions<br/>deploy, com aprovação"]
    end
    D -->|terraform apply| P["CodePipeline<br/>origem-NOME, um por arquivo"]
    subgraph O["Repositórios de dados"]
        T["tables/*.yaml"]
    end
    T -->|push, só tables/*.yaml| P
    P -->|Validar, PublicarDataZone| DZ["Amazon DataZone<br/>assets e metadados"]
    DZ -.->|lê as tabelas já existentes| G[("Glue Data Catalog")]
```

1. Você cadastra um database: cria `cadastrados/<origem>.yaml` com o repositório, o database Glue e os IDs do DataZone.
2. O push na `main` roda o `deploy`: valida, espera a aprovação e cria o pipeline `<project>-origem-<origem>`.
3. Quando alguém cria ou altera um arquivo em `tables/` do repositório informado, esse pipeline roda sozinho.
4. O pipeline confere os arquivos, espera as tabelas existirem no Glue, roda o data source do DataZone e grava os
   metadados em cada asset.

Adicionar outro repositório ou database é só **criar outro arquivo** em `cadastrados/`.

## Cadastrar um database

Copie [`cadastrados/exemplo.yaml.example`](cadastrados/exemplo.yaml.example) para `cadastrados/<origem>.yaml`. O nome
do arquivo é o nome da origem (até 30 caracteres: minúsculas, números e hífen).

```yaml
repositorio: dono/repo-de-dados      # repositório com a pasta tables/
glue_database: raw                   # database Glue que já existe
datazone_project_id: xxxxxxxxxxxxxx  # projeto dono do data source
datazone_data_source_id: xxxxxxxxxxxxxx
```

Os campos opcionais (`branch`, `glue_database_visao`, `glue_regiao`, `tabela_prefixo`, `owner`, `domain`,
`classification`) estão explicados em [docs/CODEPIPELINE.md](docs/CODEPIPELINE.md#cadastrar-um-database).

> Os IDs do DataZone não são segredo, mas ficam visíveis em repositório público. Não coloque conta, ARN nem bucket nesses arquivos.

## Formas de executar

| Como | O que acontece |
|---|---|
| Pull Request | roda só o `validate`: ruff, pytest, `cadastrados/`, `terraform fmt`/`validate` e Checkov |
| Push na `main` que muda `cadastrados/`, `infra/pipeline/`, `pipeline/` ou `config.yaml` | `deploy` completo, com aprovação do environment `infra-prod` |
| Manual, modo `completo` | igual ao push |
| Manual, modo `plan` | mostra o que mudaria, sem alterar nada |
| Push em `tables/*.yaml` de um repositório cadastrado | o pipeline dele publica no DataZone |

A execução manual fica em **Actions → deploy → Run workflow**.

## Estrutura do projeto

| Caminho | Conteúdo |
|---|---|
| `cadastrados/` | **um arquivo por database cujos metadados serão publicados** |
| `config.yaml` | projeto, região, tags e tempos de espera do DataZone |
| `.github/workflows/validate.yml` | validações, sem acesso à AWS |
| `.github/workflows/deploy.yml` | cria os recursos (aplica `infra/pipeline`) |
| `infra/pipeline/` | CodePipeline, CodeBuild, roles, bucket de artefatos e chave KMS |
| `infra/github_oidc/` | OIDC do GitHub, role do deploy e chave KMS do state (aplicado à mão) |
| `infra/governance/` | role que grava no DataZone, na conta de governança (aplicado à mão) |
| `pipeline/origem.yml` | buildspec dos pipelines de publicação |
| `scripts/publicar_metadados.py` | valida os arquivos de tabela e grava os metadados nos assets |
| `scripts/datazone_sync.py` | dispara e acompanha o data source run |
| `scripts/validar_cadastrados.py` | confere os arquivos de `cadastrados/` |
| `tests/`, `testes/` | testes dos scripts e scripts que executam todos os testes |
| `docs/COMO_EXECUTAR.md` | passo a passo |
| `docs/CODEPIPELINE.md` | pipelines, padrão do arquivo de tabela e metadados publicados |
| `docs/CRIACAO_MANUAL.md` | [criar tudo à mão, com o porquê de cada passo](docs/CRIACAO_MANUAL.md) |
| `docs/VARIAVEIS.md` | [todas as variáveis, onde são criadas e os valores aceitos](docs/VARIAVEIS.md) |
| `docs/CRIAR_DOMINIO_PROJETO.md` | [criação manual do domínio e do projeto no DataZone](docs/CRIAR_DOMINIO_PROJETO.md) |
| `docs/TESTES.md` | [o que é testado e como rodar](docs/TESTES.md) |

## Segurança

- Sem chaves de acesso no GitHub: autenticação por OIDC, restrita a este repositório e ao environment `infra-prod`.
- Todas as políticas IAM são só de **permissão** (`Allow`), limitadas aos recursos com o prefixo do projeto.
- A role do deploy cria pipelines, mas não lê Glue, DataZone nem dados.
- O CodeBuild só lê as tabelas Glue dos databases cadastrados e assume a role de governança.
- A role de governança só confia na role de publicação do CodeBuild.

## Limitações

- A documentação IAM do DataZone não lista tipo de recurso para as ações de data source e de asset, então a política
  da governança usa `Resource: "*"`. O limite vem de a role ser membro apenas dos projetos donos dos data sources.
- Os databases e as tabelas precisam existir antes: este repositório não os cria.
- Apagar um arquivo de `cadastrados/` remove o pipeline, mas não os assets já publicados.
- A role do deploy pode criar roles `<project>-*`. A aprovação do environment `infra-prod` é a barreira contra uso indevido.
