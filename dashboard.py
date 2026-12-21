"""
Dashboard SPC – espessura da parede das canetas
Só usa a biblioteca padrão do Python: NÃO é preciso instalar nada.

Como usar no VS Code:
  1. Abrir esta pasta no VS Code.
  2. Abrir dashboard.py e carregar em ▷ (Run Python File).
  3. O navegador abre sozinho em http://localhost:8000
  4. Para parar: Ctrl+C no terminal do VS Code.

Dados: producao_canetas_8cavidades.csv (400 ciclos x 8 cavidades = 3200 canetas, 1 hora de produção),
       com as colunas Ciclo, Cavidade, Espessura_mm, Short_Shot e Rebarbas.

Divisão do trabalho:
  - dashboard.py  (este ficheiro) faz os cálculos: limites, regras de Nelson, EWMA, Cpk,
                  simulação de ciclos novos e gravação no CSV.
  - dashboard.html só mostra os resultados e envia os cliques dos botões para aqui.
"""
import csv
import io
import json
import math
import random
import shutil
import statistics as st
import webbrowser
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock
from urllib.parse import parse_qs, urlparse

# ------------------------------------------------------------ parâmetros
PASTA = Path(__file__).parent
CSV_ORIGINAL = PASTA / "producao_canetas_8cavidades.csv"      # nunca é alterado
CSV_TRABALHO = PASTA / "dados_dashboard_8cavidades.csv"       # recebe e guarda os ciclos simulados
QIP_REGISTOS = PASTA / "qip_registos.json"                     # registos do QIP digital guardados
PORTA = 8000

LIE, LSE, NOM = 2.30, 2.50, 2.40     # especificação da espessura (mm) – hipótese do grupo
FASE1 = 100                          # ciclos usados para calcular os limites
LAMBDA, L = 0.2, 3.0                 # EWMA: peso do valor mais recente e largura dos limites (σ)
CAVIDADES = [1, 2, 3, 4, 5, 6, 7, 8]
# O CSV original só tem Ciclo, Cavidade, Espessura_mm, Short_Shot e Rebarbas.
# O ficheiro de trabalho acrescenta Data_Hora (produção por dia) e Conforme (calculado).
COLUNAS = ["Ciclo", "Data_Hora", "Cavidade", "Espessura_mm", "Short_Shot", "Rebarbas", "Conforme"]
INTEIROS = {"Ciclo", "Cavidade", "Short_Shot", "Rebarbas", "Conforme"}


# ------------------------------------------------------------ dados
def ler_csv(texto):
    """Converte o texto de um CSV numa lista de dicionários (uma linha por caneta)."""
    sep = ";" if texto.splitlines()[0].count(";") > texto.splitlines()[0].count(",") else ","
    linhas = []
    for r in csv.DictReader(io.StringIO(texto), delimiter=sep):
        for c in ["Ciclo", "Cavidade", "Espessura_mm"]:
            if c not in r:
                raise ValueError(f"falta a coluna {c}")
        d = {}
        for c, v in r.items():
            v = (v or "").strip()
            if c is None:                      # colunas a mais numa linha
                continue
            if c == "Data_Hora":
                d[c] = v
            elif c in INTEIROS:
                d[c] = int(float(v.replace(",", "."))) if v else 0
            else:
                d[c] = float(v.replace(",", ".")) if v else None
        d.setdefault("Data_Hora", "")
        d.setdefault("Short_Shot", 0)
        d.setdefault("Rebarbas", 0)
        if "Conforme" not in r or r["Conforme"] in ("", None):
            d["Conforme"] = int(LIE <= d["Espessura_mm"] <= LSE and not d["Short_Shot"] and not d["Rebarbas"])
        linhas.append(d)
    linhas.sort(key=lambda d: (d["Ciclo"], d["Cavidade"]))
    return linhas


def gravar_csv(linhas, caminho, acrescentar=False):
    with open(caminho, "a" if acrescentar else "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=COLUNAS, extrasaction="ignore")
        if not acrescentar:
            w.writeheader()
        w.writerows(linhas)


def texto_csv(linhas):
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=COLUNAS, extrasaction="ignore")
    w.writeheader()
    w.writerows(linhas)
    return buf.getvalue()


# ------------------------------------------------------------ estatística
def limites_fase1(x):
    """Média e desvio-padrão da Fase I, retirando pontos fora de ±3s até não haver nenhum."""
    while True:
        m, s = st.mean(x), st.stdev(x)
        dentro = [v for v in x if abs(v - m) <= 3 * s]
        if len(dentro) == len(x):
            return m, s
        x = dentro


def regras_nelson(x, m, s):
    """Para cada ponto, a lista das regras de Nelson violadas (vazia = sem alarme)."""
    z = [(v - m) / s for v in x]
    out = []
    for i in range(len(x)):
        r = []
        if abs(z[i]) > 3:
            r.append(1)                                                     # 1 ponto além de 3σ
        if i >= 8 and (all(t > 0 for t in z[i-8:i+1]) or all(t < 0 for t in z[i-8:i+1])):
            r.append(2)                                                     # 9 do mesmo lado
        if i >= 5:
            d = [x[j] - x[j-1] for j in range(i-4, i+1)]
            if all(t > 0 for t in d) or all(t < 0 for t in d):
                r.append(3)                                                 # 6 a subir/descer
        if i >= 13:
            d = [x[j] - x[j-1] for j in range(i-12, i+1)]
            if all(d[j] * d[j-1] < 0 for j in range(1, len(d))):
                r.append(4)                                                 # 14 a alternar
        if i >= 2 and (sum(t > 2 for t in z[i-2:i+1]) >= 2 or sum(t < -2 for t in z[i-2:i+1]) >= 2):
            r.append(5)                                                     # 2 de 3 além de 2σ
        if i >= 4 and (sum(t > 1 for t in z[i-4:i+1]) >= 4 or sum(t < -1 for t in z[i-4:i+1]) >= 4):
            r.append(6)                                                     # 4 de 5 além de 1σ
        if i >= 14 and all(abs(t) < 1 for t in z[i-14:i+1]):
            r.append(7)                                                     # 15 dentro de ±1σ
        if i >= 7 and all(abs(t) > 1 for t in z[i-7:i+1]):
            r.append(8)                                                     # 8 fora de ±1σ
        out.append(r)
    return out


def ewma(x, m, s):
    """Valores EWMA e limites superior/inferior de cada ponto."""
    z, lsc, lic, ant = [], [], [], m
    for i, v in enumerate(x, start=1):
        ant = LAMBDA * v + (1 - LAMBDA) * ant
        w = L * s * math.sqrt(LAMBDA / (2 - LAMBDA) * (1 - (1 - LAMBDA) ** (2 * i)))
        z.append(ant); lsc.append(m + w); lic.append(m - w)
    return z, lsc, lic


def analisar(linhas):
    """Para cada cavidade: limites, regras de Nelson e EWMA."""
    res = {}
    for k in CAVIDADES:
        d = [r for r in linhas if r["Cavidade"] == k]
        if len(d) < 3:
            continue
        x = [r["Espessura_mm"] for r in d]
        fase1 = [r["Espessura_mm"] for r in d if r["Ciclo"] <= FASE1]
        m, s = limites_fase1(fase1 if len(fase1) > 2 else x)
        regras = regras_nelson(x, m, s)
        z, lsc, lic = ewma(x, m, s)
        fora = [zi > a or zi < b for zi, a, b in zip(z, lsc, lic)]
        res[k] = dict(d=d, x=x, m=m, s=s, regras=regras, z=z, lsc=lsc, lic=lic, fora=fora,
                      alarme_agora=bool(regras[-1]) or fora[-1])
    return res


# ------------------------------------------------------------ simulador de ciclos
# As variáveis do processo (temperaturas, pressão, arrefecimento) só existem dentro do simulador,
# para os defeitos terem causas coerentes; no CSV ficam apenas espessura, short shot e rebarbas.
CAV_OFF = {1: 0.000, 2: 0.005, 3: 0.010, 4: 0.000, 5: -0.010, 6: -0.005, 7: 0.004, 8: -0.006}
TM_OFF = {1: 0, 2: 0, 3: 1.0, 4: 0, 5: -1.0, 6: 0, 7: 0.5, 8: -0.5}
RUIDO = {1: 0.016, 2: 0.010, 3: 0.012, 4: 0.008, 5: 0.012, 6: 0.015, 7: 0.014, 8: 0.013}


class Simulador:
    """Gera ciclos de 8 canetas com as mesmas regras do CSV e avarias aleatórias."""

    def __init__(self):
        self.resistencia = 0      # ciclos que faltam da falha de aquecimento
        self.deriva_cav = None    # cavidade com refrigeração obstruída
        self.deriva_n = 0
        self.lote = 0             # ciclos que faltam do lote de matéria-prima diferente

    def gerar_ciclo(self, linhas):
        ciclo = linhas[-1]["Ciclo"] + 1 if linhas else 1
        # Os ciclos simulados recebem a data/hora atual do computador.
        instante = datetime.now().replace(microsecond=0)

        if self.resistencia == 0 and random.random() < 0.0045:
            self.resistencia = random.randint(3, 4)
        if self.deriva_cav is None and random.random() < 0.005:
            self.deriva_cav, self.deriva_n = random.choice(CAVIDADES), 0
        if self.lote == 0 and random.random() < 0.004:
            self.lote = 50

        t_fundido = random.gauss(204, 2) if self.resistencia else random.gauss(220, 2.5)
        t_arref = random.gauss(8.0, 0.15)
        p_ciclo = random.gauss(468, 4) if random.random() < 0.007 else random.gauss(400, 5)
        sig = lambda v: 1 / (1 + math.exp(-v))

        novas = []
        for k in CAVIDADES:
            t_molde = random.gauss(45 + TM_OFF[k], 3.0 if k == 4 else 1.0)
            if self.deriva_cav == k:
                t_molde += 1.2 * self.deriva_n
            p = random.gauss(330, 8) if random.random() < 0.002 else p_ciclo + random.gauss(0, 4)
            dm = t_molde - 45 - TM_OFF[k]
            esp = (NOM + CAV_OFF[k] + 0.0015 * (p - 400) + 0.007 * dm + 0.02 * (t_arref - 8)
                   - 0.001 * (t_fundido - 220) + random.gauss(0, RUIDO[k]) + (0.010 if self.lote else 0))
            reb = int(random.random() < sig(-6.6 + 0.22 * (p - 400) + 0.45 * (t_fundido - 220) + 0.25 * dm))
            ss = int(random.random() < sig(-6.4 - 0.10 * (p - 400) - 0.40 * (t_fundido - 220) - 0.08 * dm))
            if reb and ss:
                reb, ss = (1, 0) if p > 400 else (0, 1)
            esp = round(esp, 3)
            novas.append({
                "Ciclo": ciclo, "Data_Hora": instante.strftime("%Y-%m-%d %H:%M:%S"), "Cavidade": k,
                "Espessura_mm": esp, "Short_Shot": ss, "Rebarbas": reb,
                "Conforme": int(LIE <= esp <= LSE and not ss and not reb)})

        self.resistencia = max(0, self.resistencia - 1)
        self.lote = max(0, self.lote - 1)
        if self.deriva_cav is not None:
            self.deriva_n += 1
            if self.deriva_n > 15:          # manutenção corrige
                self.deriva_cav = None
        return novas


# ------------------------------------------------------------ estado do dashboard
trinco = Lock()
simulador = Simulador()


SEG_POR_CICLO = 9          # 400 ciclos x 9 s = 1 hora de produção


def distribuir_numa_hora(linhas):
    """Dá a cada ciclo uma data/hora: os 400 ciclos (3200 canetas) ocupam a última hora,
    um ciclo a cada 9 segundos, terminando no início do intervalo de 10 minutos atual."""
    if not linhas:
        return linhas
    agora = datetime.now().replace(second=0, microsecond=0)
    fim = agora - timedelta(minutes=agora.minute % 10)
    ciclos = sorted({r["Ciclo"] for r in linhas})
    inicio = fim - timedelta(seconds=SEG_POR_CICLO * len(ciclos))
    instante = {c: inicio + timedelta(seconds=SEG_POR_CICLO * i) for i, c in enumerate(ciclos)}
    for r in linhas:
        r["Data_Hora"] = instante[r["Ciclo"]].strftime("%Y-%m-%d %H:%M:%S")
    return linhas


def repor():
    """Repõe os dados-base (3200 canetas), produzidos ao longo da última hora."""
    linhas = ler_csv(CSV_ORIGINAL.read_text(encoding="utf-8"))
    linhas = distribuir_numa_hora(linhas)
    gravar_csv(linhas, CSV_TRABALHO)
    return linhas


# Sempre que o dashboard é iniciado, recomeça com as 3200 canetas do CSV original.
# (Os ciclos gerados na sessão anterior são descartados.)
dados = repor()


def qip_por_hora(linhas, horas=8):
    """Preenche automaticamente o QIP digital: por hora de produção (1h a 8h) e por cavidade,
    indica se houve rebarbas / short shots e a espessura mínima e máxima medida.
    A hora 1 começa no primeiro registo dos dados."""
    if not linhas:
        return []
    def instante(r):
        try:
            return datetime.strptime(r.get("Data_Hora", ""), "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return None
    t0 = min((t for t in (instante(r) for r in linhas) if t), default=None)
    if t0 is None:
        return []
    tabela = {}
    for r in linhas:
        t = instante(r)
        if not t:
            continue
        h = int((t - t0).total_seconds() // 3600) + 1
        if h > horas:
            continue
        c = tabela.setdefault(h, {}).setdefault(r["Cavidade"], {"n": 0, "reb": 0, "ss": 0, "emin": None, "emax": None})
        e = r["Espessura_mm"]
        c["n"] += 1
        c["reb"] += r["Rebarbas"]
        c["ss"] += r["Short_Shot"]
        c["emin"] = e if c["emin"] is None else min(c["emin"], e)
        c["emax"] = e if c["emax"] is None else max(c["emax"], e)
    return [{"hora": h, "inicio": (t0 + timedelta(hours=h - 1)).strftime("%H:%M"),
             "cav": {str(k): v for k, v in sorted(tabela[h].items())}} for h in sorted(tabela)]


def estado(cav, janela):
    """Tudo o que a página precisa de desenhar, em formato JSON."""
    res = analisar(dados)
    cav = cav if cav in res else next(iter(res))
    a = res[cav]
    ini = max(0, len(a["x"]) - janela) if janela else 0
    d = a["d"][ini:]

    n = len(dados)
    nc = sum(1 for r in dados if not r["Conforme"])
    conformes = n - nc

    # Produção agregada em intervalos de 10 minutos: últimos 6 intervalos (1 hora).
    producao_por_intervalo = {}
    for r in dados:
        data_hora = r.get("Data_Hora", "") or ""
        if len(data_hora) >= 16:
            chave = data_hora[:15] + "0"          # "AAAA-MM-DD HH:M0" (início do intervalo)
            producao_por_intervalo[chave] = producao_por_intervalo.get(chave, 0) + 1
    ultima_hora = [
        {"inicio": chave[11:16], "producao": producao_por_intervalo[chave]}
        for chave in sorted(producao_por_intervalo)[-6:]
    ]
    ultimo_registo = max((r.get("Data_Hora", "") for r in dados), default="")

    resumo = []
    for k, b in res.items():
        m, s = st.mean(b["x"]), st.stdev(b["x"])
        resumo.append({"cav": k, "media": m, "s": s, "cpk": min(LSE - m, m - LIE) / (3 * s),
                       "ss": sum(r["Short_Shot"] for r in b["d"]), "reb": sum(r["Rebarbas"] for r in b["d"]),
                       "fora": sum(1 for v in b["x"] if not LIE <= v <= LSE),   # fora da especificação de espessura
                       "pnc": 100 * sum(1 for r in b["d"] if not r["Conforme"]) / len(b["d"])})
    alarmes = []
    for k, b in res.items():
        for i, r in enumerate(b["d"]):
            if r["Ciclo"] > FASE1 and (b["regras"][i] or b["fora"][i]):
                alarmes.append({"ciclo": r["Ciclo"], "cav": k, "regras": b["regras"][i], "ewma": b["fora"][i]})
    alarmes.sort(key=lambda r: (-r["ciclo"], r["cav"]))
    ultimo_ciclo = dados[-1]["Ciclo"]

    # Taxa de rejeição agregada por ciclo, considerando as oito cavidades.
    por_ciclo = {}
    for r in dados:
        item = por_ciclo.setdefault(r["Ciclo"], {"total": 0, "rejeitadas": 0})
        item["total"] += 1
        item["rejeitadas"] += int(not r["Conforme"])
    historico_ciclos = [
        {"ciclo": ciclo, "total": v["total"], "rejeitadas": v["rejeitadas"],
         "pnc": 100 * v["rejeitadas"] / v["total"] if v["total"] else 0}
        for ciclo, v in sorted(por_ciclo.items())[-50:]
    ]

    # Vinte registos individuais mais recentes para a tabela da página de produção.
    ultimos_registos = [
        {"Ciclo": r["Ciclo"], "Cavidade": r["Cavidade"],
         "Espessura_mm": r["Espessura_mm"], "Short_Shot": r["Short_Shot"],
         "Rebarbas": r["Rebarbas"], "Conforme": r["Conforme"],
         "Data_Hora": r.get("Data_Hora", "")}
        for r in sorted(dados, key=lambda r: (r["Ciclo"], r["Cavidade"]), reverse=True)[:20]
    ]

    # Séries completas para a página de Análise Técnica da Qualidade (uma por cavidade).
    analises = []
    for k, b in res.items():
        inicio = max(0, len(b["x"]) - 200)
        registos_cav = b["d"][inicio:]
        x_cav = b["x"][inicio:]
        regras_cav = b["regras"][inicio:]
        z_cav = b["z"][inicio:]
        lsc_ewma = b["lsc"][inicio:]
        lic_ewma = b["lic"][inicio:]
        media_cav, desvio_cav = b["m"], b["s"]
        cpk_cav = min(LSE - media_cav, media_cav - LIE) / (3 * desvio_cav) if desvio_cav else 0
        pontos_alarme = [bool(r) for r in regras_cav]
        analises.append({
            "cav": k,
            "ciclos": [r["Ciclo"] for r in registos_cav],
            "x": x_cav,
            "media": media_cav,
            "s": desvio_cav,
            "lsc": media_cav + 3 * desvio_cav,
            "lic": media_cav - 3 * desvio_cav,
            "lie": LIE, "lse": LSE,
            "ewma": z_cav, "lsc_ewma": lsc_ewma, "lic_ewma": lic_ewma,
            "regras": regras_cav, "alarme": pontos_alarme,
            "cpk": cpk_cav,
            "alarmes": sum(1 for rr, ee in zip(regras_cav, b["fora"][inicio:]) if rr or ee),
            "alarme_agora": b["alarme_agora"]
        })

    return {
        "kpis": {"ciclos": ultimo_ciclo, "canetas": n, "conformes": conformes,
                 "nao_conformes": nc, "pnc": 100 * nc / n,
                 "producao_intervalos": ultima_hora, "ultimo_registo": ultimo_registo,
                 "ss": sum(r["Short_Shot"] for r in dados), "reb": sum(r["Rebarbas"] for r in dados),
                 "fora": sum(1 for r in dados if not LIE <= r["Espessura_mm"] <= LSE),
                 "em_alarme": [k for k, b in res.items() if b["alarme_agora"]]},
        "cav": cav, "lie": LIE, "lse": LSE, "fase1": FASE1, "m": a["m"], "s": a["s"],
        "ciclos": [r["Ciclo"] for r in d], "x": a["x"][ini:], "regras": a["regras"][ini:],
        "defeitos": [("short shot " if r["Short_Shot"] else "") + ("rebarbas" if r["Rebarbas"] else "") for r in d],
        "z": a["z"][ini:], "lsc_e": a["lsc"][ini:], "lic_e": a["lic"][ini:], "fora_e": a["fora"][ini:],
        "resumo": resumo, "analises": analises, "historico_ciclos": historico_ciclos, "ultimos_registos": ultimos_registos, "alarmes": alarmes[:60],
        "ultimo": [r for r in dados if r["Ciclo"] == ultimo_ciclo],
        "qip_horas": qip_por_hora(dados),
        # últimos 12 ciclos, peça a peça, para o registo ciclo a ciclo do QIP
        "qip_ciclos": [
            {"ciclo": c, "hora": next((r.get("Data_Hora", "")[11:] for r in dados if r["Ciclo"] == c), ""),
             "cav": {str(r["Cavidade"]): {"e": r["Espessura_mm"], "reb": r["Rebarbas"], "ss": r["Short_Shot"]}
                     for r in dados if r["Ciclo"] == c}}
            for c in sorted({r["Ciclo"] for r in dados[-12 * len(CAVIDADES):]}, reverse=True)[:12]
        ],
    }


# ------------------------------------------------------------ servidor web
class Pedido(BaseHTTPRequestHandler):
    def _enviar(self, corpo, tipo="application/json", extra=None):
        dados_b = corpo.encode("utf-8") if isinstance(corpo, str) else corpo
        self.send_response(200)
        self.send_header("Content-Type", tipo + "; charset=utf-8")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(dados_b)

    def do_GET(self):
        url = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        if url.path == "/":
            self._enviar((PASTA / "dashboard.html").read_text(encoding="utf-8"), "text/html")
        elif url.path == "/api/estado":
            with trinco:
                self._enviar(json.dumps(estado(int(q.get("cav", 1)), int(q.get("janela", 200)))))
        elif url.path == "/api/qip":                           # último registo do QIP guardado
            registos = json.loads(QIP_REGISTOS.read_text(encoding="utf-8")) if QIP_REGISTOS.exists() else []
            self._enviar(json.dumps({"total": len(registos), "ultimo": registos[-1] if registos else None}))
        elif url.path == "/api/csv":
            with trinco:
                self._enviar(texto_csv(dados), "text/csv",
                             {"Content-Disposition": 'attachment; filename="dados_dashboard.csv"'})
        else:
            self.send_error(404)

    def do_POST(self):
        global dados, simulador
        url = urlparse(self.path)
        corpo = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode("utf-8")
        with trinco:
            try:
                if url.path == "/api/gerar":                       # botão "Gerar 1 ciclo"
                    novas = simulador.gerar_ciclo(dados)
                    dados += novas
                    gravar_csv(novas, CSV_TRABALHO, acrescentar=True)
                    msg = f"Ciclo {novas[0]['Ciclo']} gerado e gravado em {CSV_TRABALHO.name}."
                elif url.path == "/api/repor":                     # botão "Repor dados iniciais"
                    dados, simulador = repor(), Simulador()
                    msg = "Dados iniciais repostos."
                elif url.path == "/api/qip":                       # botão "Guardar registo do QIP"
                    registo = json.loads(corpo)
                    registo["guardado_em"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                    registos = json.loads(QIP_REGISTOS.read_text(encoding="utf-8")) if QIP_REGISTOS.exists() else []
                    registos.append(registo)
                    QIP_REGISTOS.write_text(json.dumps(registos, ensure_ascii=False, indent=1), encoding="utf-8")
                    msg = f"Registo do QIP guardado em {QIP_REGISTOS.name} ({len(registos)} registos)."
                elif url.path == "/api/carregar":                  # botão "Carregar outro CSV"
                    dados, simulador = ler_csv(corpo), Simulador()
                    if not any(r["Data_Hora"] for r in dados):     # CSV sem datas: distribuir pela última hora
                        dados = distribuir_numa_hora(dados)
                    gravar_csv(dados, CSV_TRABALHO)
                    msg = f"{len(dados)} canetas carregadas."
                else:
                    self.send_error(404)
                    return
                self._enviar(json.dumps({"ok": True, "msg": msg}))
            except Exception as e:
                self._enviar(json.dumps({"ok": False, "msg": f"Erro: {e}"}))

    def log_message(self, *args):      # não encher o terminal com cada pedido
        pass


if __name__ == "__main__":
    servidor = ThreadingHTTPServer(("localhost", PORTA), Pedido)
    print(f"Dashboard em http://localhost:{PORTA}  (Ctrl+C para parar)")
    webbrowser.open(f"http://localhost:{PORTA}")
    try:
        servidor.serve_forever()
    except KeyboardInterrupt:
        print("\nDashboard parado.")
