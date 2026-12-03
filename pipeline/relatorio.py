"""Relatório HTML gerado a partir do banco: disponibilidade das estações, chuva,
temperatura, qualidade dos dados e histórico de execuções."""
from __future__ import annotations

import base64
import io
from datetime import timedelta
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from matplotlib.colors import LinearSegmentedColormap  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.engine import Engine  # noqa: E402

FUSO = timedelta(hours=-3)  # Fortaleza: UTC-3, sem horário de verão
MESES = ["Jan", "Fev", "Mar", "Abr", "Mai", "Jun", "Jul", "Ago", "Set", "Out", "Nov", "Dez"]
COBERTURA_MINIMA = 0.7  # mês com menos de 70% das horas medidas não entra nas estatísticas mensais

# Paleta (validada para daltonismo): séries em ordem fixa, tinta e grade neutras.
SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600"]
AZUL_SEQUENCIAL = ["#cce3fd", "#84b9f3", "#338ced", "#2370cd", "#0f4a96"]
TINTA, TINTA_2, GRADE, EIXO = "#191919", "#666666", "#e7e7e7", "#c2c2c2"

plt.rcParams.update({
    "font.family": ["Segoe UI", "DejaVu Sans", "sans-serif"], "font.size": 10,
    "axes.edgecolor": EIXO, "axes.labelcolor": TINTA_2, "xtick.color": TINTA_2, "ytick.color": TINTA_2,
    "axes.spines.top": False, "axes.spines.right": False, "axes.grid": True, "grid.color": GRADE,
    "grid.linewidth": 0.6, "axes.axisbelow": True, "axes.titlecolor": TINTA, "axes.titlesize": 12,
    "axes.titleweight": "semibold", "axes.titlelocation": "left",
})


def _png(fig) -> str:
    buffer = io.BytesIO()
    fig.savefig(buffer, format="png", dpi=150, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return base64.b64encode(buffer.getvalue()).decode()


def _situacao(pct: float) -> str:
    if pct >= 90:
        return "✅ Operando"
    if pct >= 50:
        return "⚠️ Parcial"
    if pct > 0:
        return "🔴 Crítica"
    return "⛔ Sem dados"


def carregar(engine: Engine, ano: int) -> dict[str, pd.DataFrame]:
    inicio, fim = f"{ano}-01-01 03:00:00", f"{ano + 1}-01-01 03:00:00"  # ano local em UTC
    obs = pd.read_sql(
        text("SELECT * FROM observacoes WHERE data_hora_utc >= :i AND data_hora_utc < :f"),
        engine, params={"i": inicio, "f": fim}, parse_dates=["data_hora_utc"])
    obs["data_hora_local"] = obs["data_hora_utc"] + FUSO
    return {
        "obs": obs,
        "estacoes": pd.read_sql(text("SELECT * FROM estacoes"), engine),
        "rejeicoes": pd.read_sql(text(
            "SELECT estacao, variavel, motivo, COUNT(*) AS quantidade FROM rejeicoes "
            "WHERE data_hora_utc >= :i AND data_hora_utc < :f GROUP BY estacao, variavel, motivo "
            "ORDER BY quantidade DESC"), engine, params={"i": inicio, "f": fim}),
        "execucoes": pd.read_sql(text("SELECT * FROM execucoes ORDER BY id DESC LIMIT 10"), engine,
                                 parse_dates=["inicio", "fim"]),
    }


def disponibilidade(obs: pd.DataFrame, estacoes: pd.DataFrame, ano: int) -> pd.DataFrame:
    """% das horas do período com temperatura válida, por estação."""
    fim_local = obs["data_hora_local"].max() if not obs.empty else pd.Timestamp(f"{ano}-12-31 23:00")
    horas = int((fim_local - pd.Timestamp(f"{ano}-01-01")) / pd.Timedelta(hours=1)) + 1
    validas = obs.dropna(subset=["temperatura_c"]).groupby("estacao").size()
    tabela = estacoes[["codigo", "nome", "fonte"]].copy()
    tabela["horas_validas"] = tabela["codigo"].map(validas).fillna(0).astype(int)
    tabela["disponibilidade_pct"] = (100 * tabela["horas_validas"] / horas).clip(upper=100).round(1)
    tabela["situacao"] = tabela["disponibilidade_pct"].map(_situacao)
    return tabela.sort_values("disponibilidade_pct", ascending=False).reset_index(drop=True)


def mensal(obs: pd.DataFrame, variavel: str, agregacao: str, ano: int) -> pd.DataFrame:
    """Agrega uma variável por estação (linhas) e mês (colunas 1–12).

    Meses com menos de COBERTURA_MINIMA das horas medidas ficam vazios: uma soma de chuva
    com metade das horas subestima o total, e uma média de temperatura com só algumas
    horas (geralmente as do dia) superestima a média.
    """
    if obs.empty:
        return pd.DataFrame(columns=range(1, 13))
    df = obs.assign(mes=obs["data_hora_local"].dt.month)
    valores = df.pivot_table(index="estacao", columns="mes", values=variavel, aggfunc=agregacao)
    medidas = df.pivot_table(index="estacao", columns="mes", values=variavel, aggfunc="count")
    horas_mes = pd.Series({m: pd.Timestamp(ano, m, 1).days_in_month * 24 for m in range(1, 13)})
    cobertura = medidas.reindex(columns=range(1, 13)).div(horas_mes, axis=1)
    resultado = valores.reindex(columns=range(1, 13)).where(cobertura >= COBERTURA_MINIMA)
    return resultado.dropna(how="all").round(1)


def grafico_disponibilidade(tabela: pd.DataFrame) -> str:
    dados = tabela.iloc[::-1]
    fig, ax = plt.subplots(figsize=(8, 0.32 * len(dados) + 1))
    ax.barh(dados["nome"], dados["disponibilidade_pct"], color=SERIES[0], height=0.6)
    for y, pct in enumerate(dados["disponibilidade_pct"]):
        ax.text(pct + 1, y, f"{pct:.0f}%", va="center", fontsize=9, color=TINTA)
    ax.set_xlim(0, 110)
    ax.set_xticks([0, 25, 50, 75, 100])
    ax.xaxis.set_major_formatter(lambda x, _: f"{x:.0f}%")
    ax.grid(axis="y", visible=False)
    ax.set_title("Horas com medição válida de temperatura")
    return _png(fig)


def grafico_chuva(chuva: pd.DataFrame) -> str:
    fig, ax = plt.subplots(figsize=(9, 0.42 * len(chuva) + 1.2))
    mapa = LinearSegmentedColormap.from_list("azul", AZUL_SEQUENCIAL)
    mapa.set_bad("#f3f3f3")
    valores = chuva.to_numpy(dtype=float)
    imagem = ax.imshow(np.ma.masked_invalid(valores), cmap=mapa, aspect="auto", vmin=0)
    limite = np.nanmax(valores) if np.isfinite(valores).any() else 0
    for (i, j), valor in np.ndenumerate(valores):
        if not np.isnan(valor):
            ax.text(j, i, f"{valor:.0f}", ha="center", va="center", fontsize=8,
                    color="white" if valor > 0.55 * limite else TINTA)
    ax.set_xticks(range(12), MESES)
    ax.set_yticks(range(len(chuva)), chuva.index)
    ax.grid(False)
    ax.tick_params(length=0)
    for lado in ax.spines.values():
        lado.set_visible(False)
    ax.set_title("Chuva acumulada por mês (mm) — cinza: dados insuficientes")
    fig.colorbar(imagem, ax=ax, fraction=0.025, pad=0.02).outline.set_visible(False)
    return _png(fig)


def grafico_temperatura(temperatura: pd.DataFrame, nomes: dict[str, str]) -> str:
    """Recebe a tabela estação × mês (já filtrada por cobertura); no máximo 4 estações."""
    fig, ax = plt.subplots(figsize=(8, 4))
    for cor, (codigo, linha) in zip(SERIES, temperatura.iterrows()):
        # plota com os NaN para a linha se interromper nos meses sem dados (não esconder falhas)
        ax.plot(linha.index, linha.values, color=cor, linewidth=2, marker="o", markersize=4,
                label=nomes.get(codigo, codigo))
        serie = linha.dropna()
        if not serie.empty:
            ax.annotate(nomes.get(codigo, codigo), (serie.index[-1], serie.values[-1]),
                        xytext=(6, 0), textcoords="offset points", va="center", fontsize=8, color=TINTA)
    ax.set_xticks(range(1, 13), MESES)
    ax.set_xlim(0.7, 13.8)
    ax.set_ylabel("°C")
    ax.legend(frameon=False, loc="upper left", fontsize=8, ncol=2)
    ax.set_title("Temperatura média mensal — estações com melhor disponibilidade")
    return _png(fig)


def _para_exibir(tabela: pd.DataFrame, nomes: dict[str, str]) -> pd.DataFrame:
    return tabela.set_axis([nomes.get(c, c) for c in tabela.index], axis=0).set_axis(MESES, axis=1)


def _tabela_html(df: pd.DataFrame, indice: bool = False) -> str:
    return df.to_html(index=indice, border=0, classes="tabela", na_rep="—", escape=True)


def gerar(engine: Engine, ano: int, destino: Path) -> Path:
    dados = carregar(engine, ano)
    obs, estacoes = dados["obs"], dados["estacoes"]
    nomes = dict(zip(estacoes["codigo"], estacoes["nome"]))

    disp = disponibilidade(obs, estacoes, ano)

    # A estação 3G é simulada a partir de uma estação real: entra na disponibilidade e na
    # qualidade, mas não nas estatísticas climáticas (seria uma cópia de outra estação).
    reais = set(estacoes.loc[estacoes["fonte"] == "INMET", "codigo"])
    obs_clima = obs[obs["estacao"].isin(reais)]
    chuva = mensal(obs_clima, "precipitacao_mm", "sum", ano)
    temperatura = mensal(obs_clima, "temperatura_c", "mean", ano)
    ordem = [c for c in disp["codigo"] if c in temperatura.index][:4]  # as 4 mais completas
    temperatura = temperatura.loc[ordem]

    secoes = []
    secoes.append(f"""
      <h2>1. Disponibilidade das estações</h2>
      <p>Percentual das horas de {ano} (até a última leitura recebida) com temperatura válida.
      Estações abaixo de 50% precisam de manutenção.</p>
      <img src="data:image/png;base64,{grafico_disponibilidade(disp)}" alt="Gráfico de disponibilidade por estação">
      {_tabela_html(disp.rename(columns={'codigo': 'Código', 'nome': 'Estação', 'fonte': 'Fonte',
                                          'horas_validas': 'Horas válidas', 'disponibilidade_pct': 'Disponibilidade (%)',
                                          'situacao': 'Situação'}))}""")

    aviso = (f"Somente estações reais do INMET. Meses com menos de {COBERTURA_MINIMA:.0%} das horas "
             "medidas ficam em branco, para não distorcer o resultado.")
    if not chuva.empty:
        exibir = _para_exibir(chuva, nomes)
        secoes.append(f"""
      <h2>2. Chuva acumulada por mês</h2>
      <p>{aviso}</p>
      <img src="data:image/png;base64,{grafico_chuva(exibir)}" alt="Mapa de calor da chuva mensal por estação">
      {_tabela_html(exibir, indice=True)}""")

    if not temperatura.empty:
        secoes.append(f"""
      <h2>3. Temperatura média mensal</h2>
      <p>{aviso}</p>
      <img src="data:image/png;base64,{grafico_temperatura(temperatura, nomes)}" alt="Temperatura média mensal por estação">
      {_tabela_html(_para_exibir(temperatura, nomes).T, indice=True)}""")

    rej = dados["rejeicoes"].assign(estacao=lambda d: d["estacao"].map(nomes).fillna(d["estacao"]))
    secoes.append(f"""
      <h2>4. Qualidade dos dados</h2>
      <p>Valores descartados pelo controle de qualidade (viram ausentes no banco).</p>
      {_tabela_html(rej.rename(columns={'estacao': 'Estação', 'variavel': 'Variável', 'motivo': 'Motivo',
                                        'quantidade': 'Quantidade'})) if not rej.empty else '<p>Nenhuma rejeição.</p>'}""")

    execs = dados["execucoes"][["id", "inicio", "fonte", "status", "linhas_lidas", "linhas_gravadas",
                                "valores_rejeitados", "linhas_vazias", "duplicadas", "mensagens_invalidas"]]
    secoes.append(f"""
      <h2>5. Últimas execuções do pipeline</h2>
      {_tabela_html(execs.assign(inicio=execs['inicio'].dt.strftime('%d/%m/%Y %H:%M')).rename(columns={
          'id': '#', 'inicio': 'Início (UTC)', 'fonte': 'Fonte', 'status': 'Status', 'linhas_lidas': 'Lidas',
          'linhas_gravadas': 'Gravadas', 'valores_rejeitados': 'Rejeitados', 'linhas_vazias': 'Vazias',
          'duplicadas': 'Duplicadas', 'mensagens_invalidas': 'Msgs inválidas (3G)'}))}""")

    total = f"{len(obs):,}".replace(",", ".")
    pagina = f"""<!doctype html>
<html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Relatório Meteorológico {ano}</title>
<style>
  body {{ font-family: "Segoe UI", system-ui, sans-serif; color: {TINTA}; background: #f9f9f9; margin: 0; }}
  main {{ max-width: 960px; margin: 0 auto; padding: 24px 16px 48px; background: #fff; }}
  h1 {{ margin: 0 0 4px; font-size: 1.6rem; }}
  h2 {{ margin-top: 36px; font-size: 1.2rem; border-bottom: 1px solid {GRADE}; padding-bottom: 4px; }}
  p {{ color: {TINTA_2}; }}
  img {{ max-width: 100%; height: auto; display: block; margin: 12px 0; }}
  .resumo {{ display: flex; gap: 12px; flex-wrap: wrap; margin-top: 16px; }}
  .resumo div {{ flex: 1 1 150px; border: 1px solid {GRADE}; border-radius: 8px; padding: 12px; }}
  .resumo b {{ display: block; font-size: 1.5rem; }}
  .tabela {{ border-collapse: collapse; width: 100%; font-size: 0.85rem; font-variant-numeric: tabular-nums;
             display: block; overflow-x: auto; }}
  .tabela th, .tabela td {{ padding: 4px 8px; border-bottom: 1px solid {GRADE}; text-align: right; }}
  .tabela th:first-child, .tabela td:first-child {{ text-align: left; }}
</style></head>
<body><main>
  <h1>Relatório Meteorológico — Ceará {ano}</h1>
  <p>Gerado automaticamente pelo pipeline a partir do banco de dados.
  Fontes: estações automáticas do INMET e estação 3G (simulada).</p>
  <div class="resumo">
    <div><b>{len(estacoes)}</b>estações cadastradas</div>
    <div><b>{(disp['disponibilidade_pct'] >= 90).sum()}</b>operando (≥ 90%)</div>
    <div><b>{(disp['disponibilidade_pct'] < 50).sum()}</b>precisam de manutenção</div>
    <div><b>{total}</b>leituras horárias válidas</div>
  </div>
  {''.join(secoes)}
</main></body></html>"""

    destino.mkdir(parents=True, exist_ok=True)
    caminho = destino / f"relatorio_{ano}.html"
    caminho.write_text(pagina, encoding="utf-8")
    return caminho


def gerar_indice(anos: list[int], destino: Path, atualizado_em: str) -> Path:
    """Página inicial do site publicado, com links para o relatório de cada ano."""
    links = "".join(f'<li><a href="relatorio_{ano}.html">Relatório {ano}</a></li>' for ano in sorted(anos, reverse=True))
    pagina = f"""<!doctype html>
<html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Pipeline Meteorológico do Ceará</title>
<style>
  body {{ font-family: "Segoe UI", system-ui, sans-serif; color: {TINTA}; background: #f9f9f9; margin: 0; }}
  main {{ max-width: 720px; margin: 0 auto; padding: 32px 16px; background: #fff; min-height: 100vh; }}
  p {{ color: {TINTA_2}; line-height: 1.5; }}
  li {{ margin: 8px 0; font-size: 1.1rem; }}
  a {{ color: #1b64be; }}
</style></head>
<body><main>
  <h1>Pipeline Meteorológico do Ceará</h1>
  <p>Relatórios gerados automaticamente todos os dias pelo pipeline, executado no GitHub Actions:
  coleta das estações automáticas do INMET e de uma estação 3G simulada (mensagens criptografadas via FTP),
  controle de qualidade e carga em PostgreSQL.</p>
  <ul>{links}</ul>
  <p>Última atualização: {atualizado_em} (UTC) ·
  <a href="https://github.com/f-claudiosena/pipeline-meteorologico-ce">código-fonte</a></p>
</main></body></html>"""
    destino.mkdir(parents=True, exist_ok=True)
    caminho = destino / "index.html"
    caminho.write_text(pagina, encoding="utf-8")
    return caminho
