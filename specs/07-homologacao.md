# SPEC 07 — Homologação e manual Windows
Status: Pendente | Dependência: 06

## Entregáveis
- Manual em português para Windows/PowerShell, Python suportado e ADB oficial; comandos exatos verificados com o CLI final. Clonar fork, fixar commit aprovado, configurar ambiente, testar offline, conectar via USB com autorização, inventariar, gerar plano, dry-run, backup pessoal externo, aplicar lote, verificar e restaurar. Desativar depuração USB/revogar autorizações ao concluir; se o usuário precisar ADB no desenvolvimento, combinar o momento apropriado.
- Checklist físico: confirmar modelo/Android, validar estado inicial e backup pessoal; tela inicial/teclado, ligação/SMS, Wi-Fi/dados móveis, câmera, GPS, notificações, atualização OTA, segurança, banco se utilizado, BLE e aplicativo de carga (leitura e comunicação ESP32, reconexão e operação de relé em ambiente de teste seguro). Não alterar funções elétricas ou automatizar teste de relé sem controle do proprietário. Reiniciar e repetir checklist. Demonstrar restore de lote e repetir verificação; somente depois decidir reaplicação.
- Definir condições de parada: divergência, desconexão, falha funcional, rollback incompleto ou pacote desconhecido. Não prosseguir sem nova aprovação. Sem desinstalação, reset ou publicação automática. Separar resultado CI de homologação física.

## Aceitação
Documentação e CI prontos, testes automatizados aprovados, checklist registrado como pendente até execução real autorizada; não declarar sucesso no telefone sem evidência. Resultado real fica local e usuário decide o que compartilhar.
