# Dashboard SPC – Espessura da parede das canetas (molde de 8 cavidades)

Dashboard de controlo estatístico do processo (SPC): cartas de controlo, regras de Nelson, EWMA, Cpk, simulação de novos ciclos e QIP digital.

**Ver o dashboard online:** https://aricarvalho-prog.github.io/dashboard-spc-canetas/

## Ficheiros

| Ficheiro | Para que serve |
|---|---|
| `index.html` | Versão do dashboard que abre diretamente no navegador (é a que está online). Faz os mesmos cálculos do `dashboard.py`, mas em JavaScript. |
| `dashboard.py` + `dashboard.html` | Versão original: servidor em Python que faz os cálculos e grava os ciclos simulados no CSV |
| `producao_canetas_8cavidades.csv` | Dados originais: 400 ciclos × 8 cavidades = 3200 canetas |
| `dados_dashboard_8cavidades.csv` | Ficheiro de trabalho da versão Python (recebe os ciclos simulados) |

## Correr a versão Python (opcional)

Basta ter o Python 3 instalado:
```
python dashboard.py
```
O navegador abre em http://localhost:8000
