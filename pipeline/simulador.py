"""Simulador da estação 3G.

Usa leituras reais de uma estação do INMET como base, empacota, criptografa e envia
para o FTP um arquivo por dia, como faria o equipamento em campo. Para testar o
pipeline, injeta falhas realistas: mensagens corrompidas na transmissão e leituras
absurdas de sensor com defeito.
"""
from __future__ import annotations

import logging
import random

import pandas as pd

from . import estacao3g

log = logging.getLogger(__name__)


def gerar_arquivos(base: pd.DataFrame, chave: bytes, codigo: str = "S3G1",
                   taxa_corrupcao: float = 0.01, taxa_defeito: float = 0.005,
                   semente: int = 42) -> dict[str, bytes]:
    """Gera {nome_do_arquivo: conteúdo criptografado}, um arquivo por dia."""
    aleatorio = random.Random(semente)
    base = base.dropna(subset=["data_hora_utc"]).sort_values("data_hora_utc")
    arquivos = {}
    for dia, grupo in base.groupby(base["data_hora_utc"].dt.date):
        quadros = []
        for linha in grupo.to_dict(orient="records"):
            valores = {v: linha[v] for v in estacao3g.VARIAVEIS}
            if aleatorio.random() < taxa_defeito:
                valores["temperatura_c"] = 99.9  # sensor com defeito
            quadro = estacao3g.criptografar(
                chave, estacao3g.empacotar(codigo, linha["data_hora_utc"].to_pydatetime(), valores))
            if aleatorio.random() < taxa_corrupcao:
                bytes_quadro = bytearray(quadro)
                bytes_quadro[aleatorio.randrange(len(bytes_quadro))] ^= 0xFF  # ruído na transmissão
                quadro = bytes(bytes_quadro)
            quadros.append(quadro)
        arquivos[f"{codigo}_{dia:%Y%m%d}.bin"] = estacao3g.montar_arquivo(quadros)
    return arquivos


def enviar(arquivos: dict[str, bytes], ftp, pasta: str) -> None:
    for nome, conteudo in arquivos.items():
        estacao3g.enviar_arquivo(ftp, pasta, nome, conteudo)
    log.info("%d arquivo(s) enviados para %s", len(arquivos), pasta)
