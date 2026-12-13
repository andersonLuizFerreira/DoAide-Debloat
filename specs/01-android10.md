# SPEC 01 — Compatibilidade Android 10/API 29
Status: Em revisão | Dependências: nenhuma

## Problema
`probe_device()` aceita tokens de respostas `Unknown` / `Unknown command: get-role-holders` como pacotes e impede fallback, provocando rollback espúrio. Referências: upstream PR #1 e #5, relatos Motorola Moto G8 Plus e Samsung SM-J400M.

## Implementação
- Revisar os diffs dos PRs e adaptar somente o necessário; não assumir que API 29 suporta todos os comandos em todas as ROMs.
- Filtrar mensagens de erro sem diferenciar maiúsculas/minúsculas; aceitar somente identificadores exatos de pacotes instalados; validar resultados de Home, IME e fallback de SMS/dialer. Implementar fallback de leitura compatível ou marcar explicitamente como não resolvido. Separar ausência legítima de erro na leitura.
- Verificar titulares reais dos papéis antes/depois, e não apenas se o pacote antigo segue habilitado; não produzir falso "verificado" se não houver evidência. Preservar comportamento para Android recente.
- Tornar a suíte não interativa e determinística; investigar problemas relatados com EOF. Não depender de aparelho ou rede em testes unitários.

## Aceitação
Testes fake ADB de Android 10 com `Unknown`, erro de subcomando, resposta vazia, pacote inválido, titulares múltiplos, fallback válido/inválido, troca real de titular e caminho moderno. Caso de limpeza válida não tem rollback falso; leitura incompleta é identificada. Suíte e validador executados; PR com evidências.

## Evidências da implementação

Implementado em 13/12/2026 na branch `spec/01-android10`, a partir do fork em
`7d09839ee6736737371be875fd77a7d7ef0cd470` (a base auditada
`aba57e422a3bf4abc1e9060d8827bf5da9c102f6` é seu pai imediato).

- Revisados os PRs upstream #1 e #5; os patches não foram aplicados diretamente.
- A leitura ADB agora preserva o código de saída, filtra erros sem diferenciar
  maiúsculas/minúsculas e só aceita pacotes instalados com identificador válido.
- Home, IME, SMS e discador inválidos ou ilegíveis bloqueiam alterações. Ausência
  válida (`null`, resposta vazia ou placeholder `Unknown` bem-sucedido) permanece
  distinta de falha de leitura.
- Titulares de papéis são comparados antes/depois, inclusive listas com mais de um
  titular; uma troca real não é aceita só porque o titular anterior segue habilitado.
- Leituras opcionais não resolvidas são exibidas como não verificadas. A confirmação
  sem entrada/TTY recusa com segurança, sem `EOFError`.

Resultados locais no Windows, Python 3.12.12, sem aparelho físico e sem rede nos
testes unitários:

- Antes da alteração: `python -m unittest discover -s tests -v` executou 82 testes
  e terminou com 3 erros `EOFError` preexistentes nos fluxos sem `--yes`.
- Depois da alteração: `python -m unittest discover -s tests -v` — 88 testes,
  todos aprovados.
- `python tools/validate_lists.py` — aprovado; 8 perfis, 217 entradas e 229 padrões
  `never-disable`.
- `python -m compileall -q tools tests` e `git diff --check` — aprovados.

Risco remanescente: o resultado funcional em ROM real continua pendente de
homologação física separada e explicitamente autorizada; esta implementação foi
validada somente com ADB simulado.
