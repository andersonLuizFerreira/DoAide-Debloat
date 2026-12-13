# SPEC 05 — Offline, privacidade e fontes de dados
Status: Pendente | Dependência: 04

## Requisitos
- Fluxo Motorola funciona sem Internet por padrão. Não buscar UAD automaticamente. Permitir consulta externa separada, explícita e apenas como informação; se adotada uma lista, fixar versão/commit e SHA-256 verificável, validar esquema e origem; manter licença/atribuição, não redistribuir conteúdo de terceiros sem cumprir condições aplicáveis. Sem rede, usar lista local conservadora ou recusar informação não verificável.
- Examinar imports, subprocessos, URLs e efeitos colaterais de todos os módulos executáveis; sem autoexecução, instalação de APK/skill ou upload. `parent` e `xray` opcionais ficam fora do fluxo recomendado e com limites documentados. Não registrar tokens ou conteúdo de captura.
- Backup, planos, logs e métricas locais excluídos de Git inclusive caminhos alternativos comuns; reduzir dados coletados (evitar dump integral de settings quando não necessário), aplicar permissões restritas onde possível, documentar limpeza e Windows. Não compartilhar serial, IMEI, identificadores, apps pessoais ou inventário real.

## Aceitação
Testes com rede bloqueada, cache ausente/corrompido, checksum divergente e dados malformados; fixture para verificar redação e gitignore. Revisão de todos os caminhos de rede e subprocesso, com relatório de limitações.
