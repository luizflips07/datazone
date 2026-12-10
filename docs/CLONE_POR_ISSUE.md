# Clonar o repositório abrindo uma issue

Abrir uma issue pelo modelo **Clonar este repositório** cria um repositório **privado**, na mesma conta do GitHub,
com o conteúdo e o histórico da `main`, mais um commit com os valores informados no `config.yaml`.

## Antes de começar (uma vez)

1. **Issues habilitadas:** *Settings → General → Features → Issues*.
2. **Criar um token** no seu perfil, em *Settings → Developer settings → Personal access tokens*, com data de expiração:
   - *Fine-grained*: **All repositories**, com **Administration**, **Contents** e **Workflows** em *Read and write*; ou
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

Conta AWS, buckets, ARNs e IDs **não** são pedidos: a issue é visível para quem vê o repositório.
Eles são cadastrados como secrets no repositório novo.

## Abrir a issue pelo site

1. Vá em **Issues → New issue**.
2. Escolha **Clonar este repositório**.
3. No título, mantenha `[clone]` e complete, ex.: `[clone] vendas`.
4. Preencha os campos e clique em **Create**.
5. Em um ou dois minutos a issue recebe um comentário:
   - **sucesso:** link do repositório novo, valores gravados e os comandos para configurá-lo. A issue é fechada;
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
```

```powershell
gh issue create --repo <dono>/<repositorio> --title "[clone] vendas" --body-file pedido.md
```

```powershell
gh run list --repo <dono>/<repositorio> --workflow clone.yml --limit 3
```

## Depois do clone

O repositório novo nasce com o GitHub Actions **desligado**, e sem secrets nem environments.

1. Preparar a AWS e o DataZone: [COMO_EXECUTAR.md](COMO_EXECUTAR.md), a partir do passo 2.
2. Cadastrar a variável e os secrets com os comandos que vieram no comentário da issue.
3. Ligar o Actions em *Settings → Actions → General* e disparar o `deploy`.

Na **mesma conta AWS** do original: use um database diferente e, no passo 4, `-var="create_oidc_provider=false"`.

A tabela de exemplo (`infra/producer/tabela_vendas.tf`) é copiada como está. Ajuste ou substitua.

## Peças

| Arquivo | Papel |
|---|---|
| `.github/ISSUE_TEMPLATE/clonar-repositorio.yml` | Formulário |
| `.github/workflows/clone.yml` | Cria o repositório, desliga o Actions nele, copia e responde na issue |
| `scripts/clone_request.py` | Valida os campos, ajusta o `config.yaml` e monta a resposta |
| `tests/test_clone_request.py` | Testes |

## Segurança

- Só **dono, membros e colaboradores** disparam a automação.
- O texto da issue chega ao script apenas por variável de ambiente e é validado campo a campo.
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
