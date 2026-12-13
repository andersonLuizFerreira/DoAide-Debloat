# Backlog — DoAide-Debloat / Motorola Android 10

Base auditada: upstream `DoAideAi/DoAide-Debloat`, commit `aba57e422a3bf4abc1e9060d8827bf5da9c102f6` (30/10/2026). Conferir SHA do fork antes de implementar. Alvo inicial presumido: Motorola One Fusion, Android 10/API 29; confirmar via leitura do aparelho. O quadro registra o andamento das SPECs. Nenhuma alteração física autorizada nesta etapa.

| Ordem | SPEC | Dependência | Status |
|---|---|---|---|
| 01 | Android 10 e testes de regressão | — | Mesclada (#1) |
| 02 | Política de segurança e validação de planos | 01 | Autorizada |
| 03 | Registro transacional e restauração | 02 | Pendente |
| 04 | Inventário e perfil conservador Motorola | 03 | Pendente |
| 05 | Offline, privacidade e integridade de listas | 04 | Pendente |
| 06 | Métricas de desempenho antes/depois | 05 | Pendente |
| 07 | Homologação e manual Windows | 06 | Pendente |

Fontes upstream a revisar: `tools/debloat.py`, `tools/uadlist.py`, `tools/parent.py`, `data/never-disable.txt`, `data/profiles/{motorola,generic}.txt`, `tests/`, `.github/workflows/ci.yml`. PRs upstream #1 e #5 são referências não incorporadas à base auditada; não fazer cherry-pick cego. Manter MIT e atribuição. Manter `main` estável e usar PRs independentes e sequenciais.
