# Configuração no Codex (executar uma vez)

Crie uma tarefa recorrente no Codex, vinculada ao checkout local do repositório `andersonLuizFerreira/DoAide-Debloat`, uma vez por hora ou na frequência suportada mais próxima que não execute mais de uma vez por hora.

Prompt da tarefa: "Execute uma única iteração do protocolo DiAide. Faça git fetch origin, confirme o repositório e leia AGENTS.md, automation/STATE.json e automation/DEVELOPER.md da origin/main. Cumpra apenas a tarefa autorizada pelo estado remoto. Se não existir tarefa elegível, encerre sem alterar arquivos ou publicar comentários. Nunca faça merge, nunca execute ADB real, não altere o estado de coordenação e não inicie outra SPEC. Não repita trabalhos para o mesmo SHA. Informe apenas resultados relevantes e bloqueios; se estado completed, pause a automação se possível."

Escolha o projeto correto no Codex e uma execução isolada se disponível. Autorize apenas acesso necessário ao checkout e GitHub; não habilite acesso irrestrito. Não criar segunda automação se já existir uma equivalente. Confirmar que a tarefa foi realmente criada e está ativa. A disponibilidade do agendamento e o acesso ao ambiente local dependem do produto e permissões. Se não for possível, informe o bloqueio; não alegue criação fictícia.
