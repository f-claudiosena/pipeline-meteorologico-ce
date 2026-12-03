import math
import os
from datetime import datetime

import pandas as pd
import pytest
from cryptography.exceptions import InvalidTag

from pipeline import estacao3g, simulador


def test_ida_e_volta(chave):
    valores = {"temperatura_c": 27.3, "umidade_pct": 71.0, "pressao_hpa": 1003.4, "precipitacao_mm": float("nan")}
    quadro = estacao3g.criptografar(chave, estacao3g.empacotar("S3G1", datetime(2025, 3, 1, 12), valores))
    leitura = estacao3g.desempacotar(estacao3g.descriptografar(chave, quadro))
    assert leitura["estacao"] == "S3G1"
    assert leitura["data_hora_utc"] == datetime(2025, 3, 1, 12)
    assert leitura["temperatura_c"] == 27.3
    assert leitura["pressao_hpa"] == 1003.4
    assert math.isnan(leitura["precipitacao_mm"])


def test_mensagem_ilegivel_sem_a_chave(chave):
    quadro = estacao3g.criptografar(chave, estacao3g.empacotar("S3G1", datetime(2025, 3, 1), {}))
    assert b"S3G1" not in quadro                      # nada legível trafega pela rede
    with pytest.raises(InvalidTag):
        estacao3g.descriptografar(os.urandom(32), quadro)


def test_byte_corrompido_e_detectado(chave):
    quadro = bytearray(estacao3g.criptografar(chave, estacao3g.empacotar("S3G1", datetime(2025, 3, 1), {})))
    quadro[20] ^= 0x01
    with pytest.raises(InvalidTag):
        estacao3g.descriptografar(chave, bytes(quadro))


def test_arquivo_com_mensagens_corrompidas(chave):
    base = pd.DataFrame({
        "estacao": "A332",
        "data_hora_utc": pd.date_range("2025-01-01", periods=48, freq="h"),
        **{v: 25.0 for v in estacao3g.VARIAVEIS},
    })
    arquivos = simulador.gerar_arquivos(base, chave, taxa_corrupcao=0.25, semente=1)
    assert sorted(arquivos) == ["S3G1_20250101.bin", "S3G1_20250102.bin"]

    total_ok = total_ruins = 0
    for conteudo in arquivos.values():
        leituras, ruins = estacao3g.decodificar_arquivo(chave, conteudo)
        total_ok += len(leituras)
        total_ruins += ruins
    assert total_ok + total_ruins == 48
    assert 0 < total_ruins < 48
