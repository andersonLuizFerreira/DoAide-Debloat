# SPEC 03 — Registro recuperável e restauração
Status: Pendente | Dependência: 02

## Requisitos
- Snapshot local do estado de pacotes para usuário 0; não chamar inventário de backup integral. Antes de cada ação persistir intenção, estado anterior e identificação do dispositivo/firmware; gravação atômica e durável (arquivo temporário, flush/fsync quando disponível, replace), registrar conclusão após leitura do estado real. Tratar desconexão/time-out/interrupção entre comando e gravação.
- Recuperar ações pendentes reconciliando o estado do aparelho; não executar novo plano com transação não resolvida. Fazer rollback seletivo, idempotente, em ordem inversa, preservando pacotes que já estavam desativados. Restaurar estado anterior exato quando suportado (default vs enabled), sem afirmar restauração completa se indisponível.
- Não reinstalar apps removidos pelo usuário ou por versões anteriores como parte do fluxo novo; se houver registros legados de desinstalação, encaminhar para análise manual documentada. Validar todos os registros. `restore --backup` não deve reabilitar alterações alheias nem prometer recuperação de dados; documentar modo legado ou restringi-lo.
- Falha de rollback deve aparecer claramente, com pendências e instruções seguras. Não marcar sucesso por texto de comando sem conferir estado.

## Aceitação
Testes simulando queda após comando antes da confirmação, desconexão, falha de gravação, ação parcial, repetição de restore, pacote originalmente desativado e verificação pós-restauração. Nenhum dado pessoal em fixtures. Documentação diferencia inventário de backup pessoal.
