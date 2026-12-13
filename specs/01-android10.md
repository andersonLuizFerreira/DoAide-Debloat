# SPEC 01 — Compatibilidade Android 10/API 29
Status: Pendente | Dependências: nenhuma

## Problema
`probe_device()` aceita tokens de respostas `Unknown` / `Unknown command: get-role-holders` como pacotes e impede fallback, provocando rollback espúrio. Referências: upstream PR #1 e #5, relatos Motorola Moto G8 Plus e Samsung SM-J400M.

## Implementação
- Revisar os diffs dos PRs e adaptar somente o necessário; não assumir que API 29 suporta todos os comandos em todas as ROMs.
- Filtrar mensagens de erro sem diferenciar maiúsculas/minúsculas; aceitar somente identificadores exatos de pacotes instalados; validar resultados de Home, IME e fallback de SMS/dialer. Implementar fallback de leitura compatível ou marcar explicitamente como não resolvido. Separar ausência legítima de erro na leitura.
- Verificar titulares reais dos papéis antes/depois, e não apenas se o pacote antigo segue habilitado; não produzir falso "verificado" se não houver evidência. Preservar comportamento para Android recente.
- Tornar a suíte não interativa e determinística; investigar problemas relatados com EOF. Não depender de aparelho ou rede em testes unitários.

## Aceitação
Testes fake ADB de Android 10 com `Unknown`, erro de subcomando, resposta vazia, pacote inválido, titulares múltiplos, fallback válido/inválido, troca real de titular e caminho moderno. Caso de limpeza válida não tem rollback falso; leitura incompleta é identificada. Suíte e validador executados; PR com evidências.
