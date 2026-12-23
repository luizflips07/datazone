# Publicação de metadados no Amazon DataZone

Este repositório **não cria database nem tabela**. Ele só lê os databases do Glue que forem cadastrados na pasta
[`cadastrados/`](cadastrados/) e publica os metadados deles no catálogo do Amazon DataZone.

Há duas partes, com responsabilidades separadas:

| Parte | O que faz | Onde roda |
|---|---|---|
| **Criar os recursos** | cria **um único CodePipeline** para todos os repositórios de `cadastrados/`, um projeto CodeBuild por arquivo e as roles | workflow `deploy` (GitHub Actions), depois do merge do PR |
| **Publicar** | leva os metadados dos arquivos `tables/*.yaml` de outro repositório para os assets do DataZone | CodePipeline, disparado por push nesse outro repositório |

Para configurar e rodar, siga o **[passo a passo](docs/COMO_EXECUTAR.md)**. Ele parte do zero, em qualquer conta AWS
e repositório GitHub: nenhum valor de uma conta específica fica no código.

## O fluxo

```mermaid
flowchart LR
    subgraph R["Este repositório"]
        C["cadastrados/*.yaml<br/>um arquivo por database"] -->|push na main| D["GitHub Actions<br/>deploy, após o merge do PR"]
    end
    D -->|terraform apply| P["CodePipeline único<br/>publicar"]
    subgraph O["Repositórios de dados"]
        T["tables/*.yaml"]
    end
    T -->|push, só tables/*.yaml| P
    P -->|Publicar, uma ação por repositório| DZ["Amazon DataZone<br/>assets e metadados"]
    DZ -.->|lê as tabelas já existentes| G[("Glue Data Catalog")]
```

1. Você cadastra um database: cria `cadastrados/<origem>.yaml` com o repositório, o database Glue e os IDs do DataZone.
2. O merge do PR na `main` roda o `deploy`: valida e aplica, sem outra aprovação. Ele cria a role de sincronização, o domínio, o projeto, o ambiente e os data sources do DataZone (gravando os IDs no SSM) e o pipeline único `<project>-publicar` e o projeto CodeBuild `<project>-origem-<origem>`.
3. Quando alguém cria ou altera um arquivo em `tables/` de qualquer repositório cadastrado, o pipeline roda sozinho.
4. O pipeline confere os arquivos, espera as tabelas existirem no Glue, roda o data source do DataZone e grava os
   metadados em cada asset.

Adicionar outro repositório ou database é só **criar outro arquivo** em `cadastrados/`.

## Cadastrar um database

Copie [`cadastrados/exemplo.yaml.example`](cadastrados/exemplo.yaml.example) para `cadastrados/<origem>.yaml`. O nome
do arquivo é o nome da origem (até 30 caracteres: minúsculas, números e hífen).

```yaml
repositorio: dono/repo-de-dados      # repositório com a pasta tables/
glue_database: raw                   # database Glue que já existe
```

O projeto e o data source do DataZone **não são informados**: a publicação os descobre pelo `glue_database` (o data source Glue cujo
filtro inclui esse database). Só se houver mais de um, informe `datazone_project: <nome do projeto>`.

Os campos opcionais (`branch`, `glue_database_visao`, `glue_regiao`, `tabela_prefixo`, `owner`, `domain`,
`classification`, `datazone_project`) estão explicados em [docs/CODEPIPELINE.md](docs/CODEPIPELINE.md#cadastrar-um-database).

> Os IDs do DataZone não são segredo, mas ficam visíveis em repositório público. Não coloque conta, ARN nem bucket nesses arquivos.

## Formas de executar

| Como | O que acontece |
|---|---|
| Pull Request | roda só o `validate`: ruff, pytest, `cadastrados/`, OPA/conftest, `terraform fmt`/`validate` e Checkov |
| Push na `main` que muda `cadastrados/`, `infra/pipeline/`, `pipeline/` ou `config.yaml` | `deploy` completo, sem aprovação extra: vale a aprovação do PR |
| Manual, modo `completo` | igual ao push |
| Manual, modo `plan` | mostra o que mudaria, sem alterar nada |
| Push em `tables/*.yaml` de um repositório cadastrado | o pipeline `<project>-publicar` roda e publica no DataZone |

A execução manual fica em **Actions → deploy → Run workflow**.

## Estrutura do projeto

| Caminho | Conteúdo |
|---|---|
| `cadastrados/` | **um arquivo por database cujos metadados serão publicados** |
| `config.yaml` | projeto, região, tags e tempos de espera do DataZone |
| `.github/workflows/validate.yml` | validações, sem acesso à AWS |
| `.github/workflows/deploy.yml` | cria os recursos (aplica `infra/pipeline`) |
| `infra/pipeline/` | CodePipeline, CodeBuild, roles, bucket de artefatos e chave KMS |
| `infra/github_oidc/` | OIDC do GitHub (reaproveita o existente), role do deploy e chave KMS do state. **Único passo manual**: os ARNs da saída vão para o `config.yaml` |
| `infra/governance/` | role que grava no DataZone, na conta de governança (aplicado à mão) |
| `policy/` | requisitos dos arquivos de `cadastrados/` em OPA/Rego e os testes deles |
| `pipeline/origem.yml` | buildspec das ações de publicação |
| `scripts/publicar_metadados.py` | valida os arquivos de tabela e grava os metadados nos assets |
| `scripts/datazone_sync.py` | dispara e acompanha o data source run |
| `scripts/validar_cadastrados.py` | confere os arquivos de `cadastrados/` |
| `scripts/provisionar_catalogo.py` | cria domínio, projeto, ambiente e data sources do DataZone e grava os IDs no SSM (rodado pelo deploy) |
| `scripts/oidc_provider.py` | diz ao `infra/github_oidc` se o provedor OIDC já existe na conta |
| `tests/`, `testes/` | testes dos scripts e scripts que executam todos os testes |
| `docs/COMO_EXECUTAR.md` | passo a passo |
| `docs/CODEPIPELINE.md` | pipelines, padrão do arquivo de tabela e metadados publicados |
| `docs/CRIACAO_MANUAL.md` | [criar tudo à mão, com o porquê de cada passo](docs/CRIACAO_MANUAL.md) |
| `docs/VARIAVEIS.md` | [todas as variáveis, onde são criadas e os valores aceitos](docs/VARIAVEIS.md) |
| `docs/CRIAR_DOMINIO_PROJETO.md` | [criação manual do domínio e do projeto no DataZone](docs/CRIAR_DOMINIO_PROJETO.md) |
| `docs/TESTES.md` | [o que é testado e como rodar](docs/TESTES.md) |

## Segurança

- Sem chaves de acesso no GitHub: autenticação por OIDC, restrita a este repositório e ao environment `infra-prod` (sem aprovação própria).
- Todas as políticas IAM são só de **permissão** (`Allow`), limitadas aos recursos com o prefixo do projeto.
- A role do deploy cria pipelines, mas não lê Glue, DataZone nem dados.
- O CodeBuild só lê as tabelas Glue dos databases cadastrados e assume a role de governança.
- A role de governança só confia na role de publicação do CodeBuild.

## Limitações

- A documentação IAM do DataZone não lista tipo de recurso para as ações de data source e de asset, então a política
  da governança usa `Resource: "*"`. O limite vem de a role ser membro apenas dos projetos donos dos data sources.
- Os databases e as tabelas precisam existir antes: este repositório não os cria.
- Apagar um arquivo de `cadastrados/` remove o pipeline, mas não os assets já publicados.
- A role do deploy pode criar roles `<project>-*`. A barreira contra uso indevido é a aprovação do Pull Request: proteja a `main` exigindo PR aprovado.
