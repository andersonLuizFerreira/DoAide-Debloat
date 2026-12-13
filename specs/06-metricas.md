# SPEC 06 — Medições de desempenho
Status: Pendente | Dependência: 05

## Requisitos
- Subcomando de leitura para medir RAM (disponível e total, não confundir cache com RAM inutilizável), processos, carga/CPU em janela definida, espaço de dados e estatísticas de bateria quando disponíveis via ADB. Compatível com API 29; campos indisponíveis marcados como tal, nunca estimados. Não resetar batterystats nem instalar app de benchmark.
- Comparar antes/depois em condições equivalentes (mesmo aparelho/firmware, rede, tela, período de repouso, alimentação e carga de trabalho), após estabilização pós-reboot; pelo menos três amostras por condição para comparação e mediana. CPU em janela comparável; bateria não inferida de medição curta ou percentual isolado.
- Relatório local JSON e resumo humano com unidades, valores brutos, diferenças, timestamp e limites; sem dados pessoais. Separar alteração medida de expectativa; nenhum ganho prometido. Se incompatível, avisar e não calcular percentuais enganosos.

## Aceitação
Testes com dumps sintéticos API 29, valores ausentes, unidades, divisão por zero, condições divergentes e agregação. Nenhuma operação de escrita no aparelho e nenhum dado remoto. Manual explica protocolo e interpretação.
