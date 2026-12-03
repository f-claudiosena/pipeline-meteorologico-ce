"""Controle de qualidade das leituras.

Valores impossíveis não são "consertados" com chute: viram ausentes (NULL) e cada
rejeição é registrada com o motivo, para auditoria e para avisar a manutenção.
"""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from .inmet import VARIAVEIS

# Limites físicos plausíveis para estações no Nordeste brasileiro (por hora).
LIMITES = {
    "temperatura_c": (5.0, 50.0),
    "orvalho_c": (-5.0, 35.0),
    "umidade_pct": (1.0, 100.0),
    "pressao_hpa": (850.0, 1050.0),
    "precipitacao_mm": (0.0, 150.0),
    "radiacao_kjm2": (0.0, 5000.0),
    "vento_velocidade_ms": (0.0, 50.0),
    "vento_rajada_ms": (0.0, 75.0),
    "vento_direcao_graus": (0.0, 360.0),
}


@dataclass
class ResultadoValidacao:
    dados: pd.DataFrame
    rejeicoes: pd.DataFrame
    linhas_vazias: int
    duplicadas: int


def validar(df: pd.DataFrame) -> ResultadoValidacao:
    df = df.copy()
    registros = []

    def rejeitar(mascara: pd.Series, variavel: str, motivo: str) -> None:
        if mascara.any():
            ruins = df.loc[mascara, ["estacao", "data_hora_utc", variavel]]
            registros.append(ruins.rename(columns={variavel: "valor"}).assign(variavel=variavel, motivo=motivo))
            df.loc[mascara, variavel] = float("nan")

    # 1. Data/hora ilegível: a linha inteira é descartada.
    sem_data = df["data_hora_utc"].isna()
    df = df[~sem_data]

    # 2. Duplicadas (mesma estação e horário): fica a última recebida.
    antes = len(df)
    df = df.drop_duplicates(subset=["estacao", "data_hora_utc"], keep="last")
    duplicadas = antes - len(df)

    # 3. Fora da faixa física.
    for variavel, (minimo, maximo) in LIMITES.items():
        valores = df[variavel]
        rejeitar(valores.notna() & ((valores < minimo) | (valores > maximo)), variavel,
                 f"fora da faixa [{minimo:g}, {maximo:g}]")

    # 4. Consistência entre variáveis.
    rejeitar(df["orvalho_c"] > df["temperatura_c"] + 0.5, "orvalho_c",
             "ponto de orvalho acima da temperatura")
    rejeitar(df["vento_rajada_ms"] < df["vento_velocidade_ms"] - 0.1, "vento_rajada_ms",
             "rajada menor que a velocidade média")

    # 5. Linhas sem nenhuma medição (estação fora do ar) não vão para o banco.
    vazias = df[VARIAVEIS].isna().all(axis=1)
    linhas_vazias = int(vazias.sum()) + int(sem_data.sum())
    df = df[~vazias]

    colunas = ["estacao", "data_hora_utc", "variavel", "valor", "motivo"]
    rejeicoes = pd.concat(registros, ignore_index=True)[colunas] if registros else pd.DataFrame(columns=colunas)
    return ResultadoValidacao(df.reset_index(drop=True), rejeicoes, linhas_vazias, duplicadas)
