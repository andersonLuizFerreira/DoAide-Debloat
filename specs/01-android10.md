# SPEC 01 — Compatibilidade Android 10/API 29
Status: Mesclada (#1) | Dependências: nenhuma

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
  válida (resposta vazia bem-sucedida do papel) permanece distinta de falha de
  leitura; o placeholder `Unknown` exige confirmação pelo fallback compatível.
- Titulares de papéis são comparados antes/depois, inclusive listas com mais de um
  titular; uma troca real não é aceita só porque o titular anterior segue habilitado.
- Leituras opcionais não resolvidas são exibidas como não verificadas. A confirmação
  sem entrada/TTY recusa com segurança, sem `EOFError`.

Resultados locais no Windows, Python 3.12.12, sem aparelho físico e sem rede nos
testes unitários:

- Antes da alteração: `python -m unittest discover -s tests -v` executou 82 testes
  e terminou com 3 erros `EOFError` preexistentes nos fluxos sem `--yes`.
- Depois da revisão técnica: `python -m unittest discover -s tests -v` — 92 testes,
  todos aprovados.
- `python tools/validate_lists.py` — aprovado; 8 perfis, 217 entradas e 229 padrões
  `never-disable`.
- `python -m compileall -q tools tests` e `git diff --check` — aprovados.

Risco remanescente: o resultado funcional em ROM real continua pendente de
homologação física separada e explicitamente autorizada; esta implementação foi
validada somente com ADB simulado.

### Ajustes da revisão técnica — rodada 1

- O fallback de SMS/discador só é consultado quando a leitura do papel falha ou é
  inválida. Uma ausência confirmada com sucesso pelo comando de papéis é preservada.
- `null` exato ou resposta vazia no fallback são inconclusivos, assim como valores
  malformados (`nullXYZ`): permanecem `unresolved` e bloqueiam `apply` antes de
  qualquer comando de mutação.
- A fixture de regressão agora declara Android 10/API 29 e cobre pela CLI
  `plan`/`apply`/`restore`, desativação simulada sem rollback espúrio, preservação de
  SMS/discador e bloqueio fail-closed. O EOF é injetado diretamente no teste, sem
  depender do TTY do executor.
- O SHA originalmente revisado não possuía execução de workflow associada. Os
  resultados acima são locais; o novo push deverá acionar o CI de `pull_request`,
  cuja situação deve ser verificada separadamente antes da aprovação.

### Ajustes da revisão técnica — rodada 2

- Uma resposta de `cmd role` composta somente de separadores (por exemplo,
  `; ;`) agora é inconclusiva, em vez de confirmar uma lista vazia. SMS e
  discador tentam o fallback compatível; sem um titular válido, permanecem
  não resolvidos e `apply` recusa antes de qualquer mutação.
- Respostas de Home, IME e fallback são validadas integralmente. Componentes
  truncados ou com sufixo malformado (como `pacote/` ou
  `pacote/.Classe/extra`) não herdam validade apenas do prefixo instalado.
- Em 13/12/2026, sem aparelho físico: `python -m unittest discover -s tests -v`
  — 95 testes aprovados; `python tools/validate_lists.py` — aprovado (8 perfis,
  217 entradas, 229 padrões); `python -m compileall -q tools tests` e
  `git diff --check` — aprovados. CI remoto continua não confirmado nesta
  execução; não foi declarado aprovado.

### Ajustes da revisão técnica — rodada 3

- Identificadores de pacote/componentes sintaticamente completos são reconhecidos
  antes da detecção textual de diagnósticos. Assim, titulares instalados como
  `com.example.errorfree` ou `com.example.exceptional` não são trocados por um
  fallback divergente apenas por conterem essas palavras; retornos com código não
  zero continuam sendo erros e o fallback compatível permanece sujeito à validação.
- Testes fake ADB cobrem titular único e múltiplo com esses nomes, fallback
  divergente, diagnóstico real com caixa mista e a nova checagem no apply de um
  plano editado. Nenhum titular é desativado nesses cenários.
- Em 13/12/2026, sem aparelho físico: `python -m unittest discover -s tests -v`
  — 98 testes aprovados; `python tools/validate_lists.py` — aprovado (8 perfis,
  217 entradas, 229 padrões); `python -m compileall -q tools tests` e
  `git diff --check` — aprovados. CI remoto permanece não confirmado e não foi
  declarado aprovado.

### Ajustes da revisão técnica — rodada 4

- Uma resposta de papel parcialmente válida preserva os titulares instalados já
  reconhecidos como protegidos. O fallback de SMS/discador não pode substituí-los:
  se divergir, ou mesmo se só confirmar o titular conhecido, a leitura continua
  inconclusiva e bloqueia `apply` antes de qualquer mutação.
- Testes fake ADB cobrem SMS e discador isoladamente, com um titular válido e um
  token ausente do inventário, fallback divergente, proteção no plano e nova
  leitura no `apply`; não há desativação nem mensagem `Verified` nesses casos.
- Em 13/12/2026, sem aparelho físico: `python -m unittest discover -s tests -v`
  — 99 testes aprovados; `python tools/validate_lists.py` — aprovado (8 perfis,
  217 entradas e 229 padrões `never-disable`); `python -m compileall -q tools tests`
  e `git diff --check` — aprovados. CI remoto permanece não confirmado e não foi
  declarado aprovado.

### Ajustes da revisão técnica — rodada 5

- Respostas mistas de `cmd role` agora retêm cada titular instalado reconhecido
  mesmo quando também contêm um diagnóstico. A leitura permanece incompleta, e o
  fallback divergente não pode substituir nem desproteger esse titular.
- Os testes fake ADB exercitam SMS e discador individualmente com diagnóstico de
  caixa mista e token malformado que contém `error`, além de revalidar um plano
  já criado. Em todos os casos o `apply` recusa antes de `pm disable-user` e não
  emite `Verified`; o fallback sem evidência de titular permanece disponível.
- Em 13/12/2026, sem aparelho físico: `python -m unittest discover -s tests -v`
  — 99 testes aprovados; `python tools/validate_lists.py` — aprovado (8 perfis,
  217 entradas e 229 padrões `never-disable`); `python -m compileall -q tools tests`
  e `git diff --check` — aprovados. CI remoto permanece não confirmado e não foi
  declarado aprovado.

### Ajustes da revisão técnica — rodada 6

- `Unknown` (sem distinção de caixa) de `cmd role` deixa de ser interpretado como
  ausência confirmada. SMS e discador consultam o fallback compatível; somente um
  pacote instalado e válido resolve a leitura, e `null`/ausência mantém o estado
  essencial incompleto, bloqueando `apply` antes de qualquer mutação.
- Metadados `priority=...` de `resolve-activity --brief` são separados de um
  componente completo. Assim launchers instalados cujo identificador contém
  `error` ou `exception` continuam reconhecidos, mas uma linha de diagnóstico
  real ainda torna Home ilegível.
- Os testes fake ADB cobrem ambos os papéis com fallback válido e inconclusivo na
  revalidação de `apply`, bem como Home com e sem diagnóstico. Resultados locais
  desta rodada, em 13/12/2026 sem aparelho físico: `python -m unittest discover
  -s tests -v` — 102 testes aprovados; `python tools/validate_lists.py` —
  aprovado (8 perfis, 217 entradas e 229 padrões `never-disable`); `python -m
  compileall -q tools tests` e `git diff --check` — aprovados. CI remoto continua
  não confirmado e não foi declarado aprovado.

### Ajustes da revisão técnica — rodada 7

- A leitura de Home agora reconhece metadados pelo formato do componente, sem
  descartar um pacote instalado cujo nome comece por `priority`. Todos os
  componentes candidatos são validados integralmente; dois pacotes instalados
  distintos tornam a leitura inconclusiva, em vez de escolher o último.
- Testes fake ADB cobrem o prefixo `priority` com e sem metadados, ambas as
  ordens de candidatos conflitantes e a revalidação de `apply`. No caso
  ambíguo, `apply` recusa antes de `pm disable-user` e não emite `Verified`.
- Em 13/12/2026, sem aparelho físico: `python -m unittest discover -s tests -v`
  — 105 testes aprovados; `python tools/validate_lists.py` — aprovado (8 perfis,
  217 entradas e 229 padrões `never-disable`); `python -m compileall -q tools
  tests` e `git diff --check` — aprovados. CI remoto continua não confirmado e
  não foi declarado aprovado.
