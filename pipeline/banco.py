"""Modelo do banco e carga idempotente (upsert).

Rodar o pipeline duas vezes sobre os mesmos dados não duplica nada: a chave primária
(estação, data/hora) faz a segunda carga apenas atualizar as linhas existentes.
Funciona em PostgreSQL (produção) e SQLite (desenvolvimento e testes).
"""
from __future__ import annotations

import math
from datetime import datetime, timezone

import pandas as pd
from sqlalchemy import (Column, DateTime, Float, ForeignKey, Integer, MetaData, String, Table,
                        create_engine, func, select, update)
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.engine import Engine

from .inmet import VARIAVEIS, Estacao

metadata = MetaData()

estacoes = Table(
    "estacoes", metadata,
    Column("codigo", String(8), primary_key=True),
    Column("nome", String(80), nullable=False),
    Column("uf", String(2)),
    Column("latitude", Float),
    Column("longitude", Float),
    Column("altitude", Float),
    Column("fonte", String(10), nullable=False),
)

observacoes = Table(
    "observacoes", metadata,
    Column("estacao", String(8), ForeignKey("estacoes.codigo"), primary_key=True),
    Column("data_hora_utc", DateTime, primary_key=True),
    *[Column(v, Float) for v in VARIAVEIS],
)

execucoes = Table(
    "execucoes", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("inicio", DateTime, nullable=False),
    Column("fim", DateTime),
    Column("fonte", String(40), nullable=False),
    Column("status", String(20), nullable=False),
    Column("linhas_lidas", Integer, default=0),
    Column("linhas_gravadas", Integer, default=0),
    Column("valores_rejeitados", Integer, default=0),
    Column("linhas_vazias", Integer, default=0),
    Column("duplicadas", Integer, default=0),
    Column("mensagens_invalidas", Integer, default=0),
    Column("erro", String(500)),
)

rejeicoes = Table(
    "rejeicoes", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("execucao_id", Integer, ForeignKey("execucoes.id"), nullable=False),
    Column("estacao", String(8), nullable=False),
    Column("data_hora_utc", DateTime, nullable=False),
    Column("variavel", String(40), nullable=False),
    Column("valor", Float),
    Column("motivo", String(120), nullable=False),
)

TAMANHO_LOTE = 1000


def conectar(url: str) -> Engine:
    engine = create_engine(url, future=True)
    metadata.create_all(engine)
    return engine


def agora() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _insert(engine: Engine, tabela: Table):
    dialeto = postgresql if engine.dialect.name == "postgresql" else sqlite
    return dialeto.insert(tabela)


def _registros(df: pd.DataFrame) -> list[dict]:
    """DataFrame -> lista de dicts, com NaN virando None (NULL no banco)."""
    registros = df.to_dict(orient="records")
    for registro in registros:
        for chave, valor in registro.items():
            if isinstance(valor, float) and math.isnan(valor):
                registro[chave] = None
            elif isinstance(valor, pd.Timestamp):
                registro[chave] = valor.to_pydatetime()
    return registros


def salvar_estacao(engine: Engine, estacao: Estacao) -> None:
    dados = vars(estacao)
    stmt = _insert(engine, estacoes).values(**dados)
    stmt = stmt.on_conflict_do_update(index_elements=["codigo"],
                                      set_={k: v for k, v in dados.items() if k != "codigo"})
    with engine.begin() as conn:
        conn.execute(stmt)


def salvar_observacoes(engine: Engine, df: pd.DataFrame) -> int:
    if df.empty:
        return 0
    stmt = _insert(engine, observacoes)
    stmt = stmt.on_conflict_do_update(index_elements=["estacao", "data_hora_utc"],
                                      set_={v: stmt.excluded[v] for v in VARIAVEIS})
    registros = _registros(df[["estacao", "data_hora_utc", *VARIAVEIS]])
    with engine.begin() as conn:
        for inicio in range(0, len(registros), TAMANHO_LOTE):
            conn.execute(stmt, registros[inicio:inicio + TAMANHO_LOTE])
    return len(registros)


def salvar_rejeicoes(engine: Engine, execucao_id: int, df: pd.DataFrame) -> None:
    if df.empty:
        return
    registros = _registros(df.assign(execucao_id=execucao_id))
    with engine.begin() as conn:
        conn.execute(rejeicoes.insert(), registros)


def iniciar_execucao(engine: Engine, fonte: str) -> int:
    with engine.begin() as conn:
        resultado = conn.execute(execucoes.insert().values(inicio=agora(), fonte=fonte, status="rodando"))
        return resultado.inserted_primary_key[0]


def finalizar_execucao(engine: Engine, execucao_id: int, status: str, **contadores) -> None:
    with engine.begin() as conn:
        conn.execute(update(execucoes).where(execucoes.c.id == execucao_id)
                     .values(fim=agora(), status=status, **contadores))


def contar_observacoes(engine: Engine) -> int:
    with engine.connect() as conn:
        return conn.execute(select(func.count()).select_from(observacoes)).scalar_one()
