# Clonar o repositório abrindo uma issue

Abrir uma issue pelo modelo **Clonar este repositório** cria um repositório **privado**, na mesma conta do GitHub,
com o conteúdo e o histórico da `main`, mais um commit com os valores informados no `config.yaml`.
A variável, os environments e os secrets do GitHub Actions também são criados no repositório novo.

## Como funciona, passo a passo

```mermaid
flowchart LR
    I["Issue [clone]"] --> V{"Campos válidos?"}
    V -->|não| E["Comenta o motivo"]
    V -->|sim| C["Cria o repositório privado<br/>e copia o código"]
    C --> S["Cadastra variável,<br/>environments e secrets"]
    S --> R["Comenta os próximos passos<br/>e fecha a issue"]
```

**Você faz:**

1. Prepara a AWS para o projeto novo (buckets, roles, chave KMS e domínio do DataZone), porque o formulário pede esses valores.
2. Abre uma issue pelo modelo **Clonar este repositório** e preenche os campos.

**O workflow `clone.yml` faz sozinho, em menos de um minuto:**

1. Confere se quem abriu é dono, membro ou colaborador e se o título começa com `[clone]`.
2. Valida os campos. Com erro, comenta o motivo e não cria nada.
3. Apaga os valores dos secrets do texto da issue.
4. Grava os dados do projeto no `config.yaml`.
5. Cria o repositório privado, desliga o Actions nele e copia o código.
6. Cadastra a variável `AWS_REGION`, os environments e os 8 secrets.
7. Comenta o link e os próximos passos, e fecha a issue.

**Depois você** confere a role da AWS, liga o Actions e roda o `deploy` ([Depois do clone](#depois-do-clone)).

## Antes de começar (uma vez)

1. **Issues habilitadas:** *Settings → General → Features → Issues*.
2. **Criar um token** no seu perfil, em *Settings → Developer settings → Personal access tokens*, com data de expiração:
   - *Fine-grained*: **All repositories**, com **Administration**, **Contents**, **Workflows**, **Secrets**,
     **Variables** e **Environments** em *Read and write*; ou
   - *Classic*: escopos `repo` e `workflow`.
3. **Cadastrar o token** como secret `CLONE_TOKEN`. O comando pede o valor sem mostrá-lo:

```powershell
gh secret set CLONE_TOKEN --repo <dono>/<repositorio>
```

Não cole o token em chat, issue, arquivo ou linha de comando.

## Campos do formulário

Todos são obrigatórios.

| Campo | Regra | Exemplo | Onde é gravado |
|---|---|---|---|
| Nome do novo repositório | letras, números, `.`, `-`, `_` | `datazone-vendas` | nome do repositório |
| Nome do projeto | 3 a 30: minúsculas, números, `-`; diferente do atual | `datazone-vendas` | `project` |
| Ambiente | 2 a 20: minúsculas, números, `-` | `prod` | `environment` |
| Região AWS | formato `xx-nome-n` | `sa-east-1` | `region` |
| Nome do database Glue | minúsculas, números, `_`; começa com letra | `comercial_vendas` | `glue.database` |
| Equipe dona | 2 a 50, sem espaços | `squad-dados` | `tags.owner` |
| Centro de custo | letras, números, `-` | `1234` | `tags.cost-center` |

### Variáveis do GitHub Actions

Também obrigatórias. O nome do campo é o nome do secret criado no repositório novo.
A variável `AWS_REGION` é criada com o valor do campo *Região AWS*.

| Campo | Valor aceito | Onde é criado | De onde vem |
|---|---|---|---|
| `TFSTATE_BUCKET` | nome de bucket, sem `s3://` | repositório | você cria o bucket |
| `DATA_BUCKET` | nome de bucket, sem `s3://` | repositório | você cria o bucket |
| `PRODUCER_DEPLOY_ROLE_ARN` | ARN de role | `producer-prod` | output `producer_role_arn` de `infra/github_oidc` |
| `TFSTATE_KMS_KEY_ARN` | ARN de chave KMS | `producer-prod` | output `kms_key_arn` de `infra/github_oidc` |
| `PRODUCER_SYNC_ROLE_ARN` | ARN de role | `datazone-sync` | output `sync_role_arn` de `infra/github_oidc` |
| `DATAZONE_SYNC_ROLE_ARN` | ARN de role | `datazone-sync` | output `sync_role_arn` de `infra/governance` |
| `DATAZONE_DOMAIN_ID` | ID que começa com `dzd` | `datazone-sync` | domínio do DataZone |
| `DATAZONE_DATA_SOURCE_ID` | ID, ou `pendente` | `datazone-sync` | data source; só existe depois do primeiro deploy |

Ou seja, **antes de abrir a issue** a AWS precisa estar preparada: passos 3 e 4 do
[COMO_EXECUTAR.md](COMO_EXECUTAR.md), com o `project` novo no `config.yaml` e o nome do repositório novo.

> **Visibilidade:** os ARNs contêm o número da conta AWS. A automação não os escreve no log e apaga os valores do
> texto da issue logo depois de lê-los, mas em repositório público o **histórico de edições** da issue continua
> visível, e as notificações por e-mail já terão saído. Se isso não for aceitável, deixe o repositório de origem
> **privado**.

## Abrir a issue pelo site

1. Vá em **Issues → New issue**.
2. Escolha **Clonar este repositório**.
3. No título, mantenha `[clone]` e complete, ex.: `[clone] vendas`.
4. Preencha os campos e clique em **Create**.
5. Em um ou dois minutos a issue recebe um comentário:
   - **sucesso:** link do repositório novo, o que foi configurado e os próximos passos. A issue é fechada;
   - **falha:** o motivo e o link da execução.

Para corrigir um pedido, **abra outra issue**: editar não dispara a automação.

## Abrir a issue pelo terminal

Salve em `pedido.md`, mantendo os títulos exatamente assim:

```markdown
### Nome do novo repositório

datazone-vendas

### Nome do projeto

datazone-vendas

### Ambiente

prod

### Região AWS

sa-east-1

### Nome do database Glue

comercial_vendas

### Equipe dona (tag owner)

squad-dados

### Centro de custo (tag cost-center)

1234

### TFSTATE_BUCKET

empresa-terraform-state

### DATA_BUCKET

empresa-datalake

### PRODUCER_DEPLOY_ROLE_ARN

arn:aws:iam::123456789012:role/gha-datazone-vendas-producer

### TFSTATE_KMS_KEY_ARN

arn:aws:kms:sa-east-1:123456789012:key/00000000-0000-0000-0000-000000000000

### PRODUCER_SYNC_ROLE_ARN

arn:aws:iam::123456789012:role/gha-datazone-vendas-sync

### DATAZONE_SYNC_ROLE_ARN

arn:aws:iam::123456789012:role/datazone-vendas-datazone-sync

### DATAZONE_DOMAIN_ID

dzd-xxxxxxxxxxxxxx

### DATAZONE_DATA_SOURCE_ID

pendente
```

```powershell
gh issue create --repo <dono>/<repositorio> --title "[clone] vendas" --body-file pedido.md
```

```powershell
gh run list --repo <dono>/<repositorio> --workflow clone.yml --limit 3
```

## Depois do clone

O repositório novo nasce com o GitHub Actions **desligado**, já com a variável, os environments e os secrets.

1. Conferir se a role do GitHub aceita o repositório novo (passo 4 do [COMO_EXECUTAR.md](COMO_EXECUTAR.md);
   repositório com *subject imutável* só tem o ID depois de criado).
2. Ligar o Actions em *Settings → Actions → General* e disparar o `deploy`.
3. Se `DATAZONE_DATA_SOURCE_ID` ficou `pendente`: crie o data source (passo 2 do guia) e atualize o secret.

Na **mesma conta AWS** do original: use um database diferente e, no passo 4, `-var="create_oidc_provider=false"`.

A tabela de exemplo (`infra/producer/tabela_vendas.tf`) é copiada como está. Ajuste ou substitua.

## Peças

| Arquivo | Papel |
|---|---|
| `.github/ISSUE_TEMPLATE/clonar-repositorio.yml` | Formulário |
| `.github/workflows/clone.yml` | Cria o repositório, desliga o Actions nele, copia, configura e responde na issue |
| `scripts/clone_request.py` | Valida os campos, ajusta o `config.yaml`, apaga os valores da issue e monta a resposta |
| `scripts/clone_configure.py` | Cria a variável, os environments e os secrets no repositório novo |
| `tests/test_clone_request.py` | Testes |

## Segurança

- Só **dono, membros e colaboradores** disparam a automação.
- O texto da issue é lido do arquivo do evento e validado campo a campo. Os valores dos secrets não vão para o log.
- Não há campo para senha, chave de acesso ou token: o pipeline usa OIDC.
- O `CLONE_TOKEN` cria repositórios: use um token dedicado, com expiração.

## Problemas comuns

| Sintoma | Causa |
|---|---|
| Nada acontece | Título sem `[clone]`, autor sem permissão, ou arquivos fora da `main` |
| `'<campo>' é obrigatório` ou `inválido` | Valor fora da regra; abra outra issue |
| `project ... é o mesmo deste repositório` | Escolha outro nome de projeto |
| `secret CLONE_TOKEN não configurado` | Falta o passo 3 do início |
| `Name already exists` | Já existe um repositório com esse nome |
| `403` ou `refusing to allow ... workflow` | Token sem permissão ou expirado |
| `o repositório ... foi criado, mas não foi possível criar ...` | Faltam permissões no token. Corrija, apague o repositório criado e abra outra issue |
