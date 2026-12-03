import math

import pandas as pd

from pipeline import inmet
from pipeline.validacao import validar


def test_decodifica_metadados_e_tipos(csv_valido):
    estacao, df = inmet.decodificar_csv(csv_valido)
    assert estacao.codigo == "A999"
    assert estacao.nome == "Teste"
    assert math.isclose(estacao.latitude, -5.1)
    assert df["data_hora_utc"].iloc[1] == pd.Timestamp("2025-01-01 01:00")
    assert df["temperatura_c"].iloc[1] == 26.9          # vírgula decimal convertida
    assert df["precipitacao_mm"].iloc[1] == 2.4
    assert math.isnan(df["precipitacao_mm"].iloc[0])     # vazio vira ausente
    assert list(df.columns) == ["estacao", "data_hora_utc", *inmet.VARIAVEIS]


def test_formato_antigo_com_9999():
    cabecalho = ("DATA (YYYY-MM-DD);HORA (UTC);PRECIPITAÇÃO TOTAL, HORÁRIO (mm);"
                 "TEMPERATURA DO AR - BULBO SECO, HORARIA (°C);UMIDADE RELATIVA DO AR, HORARIA (%);")
    meta = ["REGIAO:;NE", "UF:;CE", "ESTACAO:;ANTIGA", "CODIGO (WMO):;A888", "LATITUDE:;-3,8",
            "LONGITUDE:;-38,5", "ALTITUDE:;29", "DATA DE FUNDACAO (YYYY-MM-DD):;2003-02-18"]
    conteudo = "\n".join(meta + [cabecalho, "2018-03-01;15:00;-9999;30,1;-9999;"]).encode("latin-1")
    _, df = inmet.decodificar_csv(conteudo)
    assert df["data_hora_utc"].iloc[0] == pd.Timestamp("2018-03-01 15:00")
    assert df["temperatura_c"].iloc[0] == 30.1
    assert math.isnan(df["umidade_pct"].iloc[0])
    assert math.isnan(df["precipitacao_mm"].iloc[0])
    assert math.isnan(df["pressao_hpa"].iloc[0])         # coluna inexistente no arquivo


def test_filtra_somente_a_uf(zip_inmet):
    nomes = inmet.arquivos_da_uf(zip_inmet, "CE")
    assert len(nomes) == 1 and "_CE_A999_" in nomes[0]


def test_validacao(csv_valido):
    _, df = inmet.decodificar_csv(csv_valido)
    r = validar(df)

    assert r.duplicadas == 1
    assert r.linhas_vazias == 1
    assert len(r.dados) == 5

    # o reenvio da 01:00 substitui o primeiro
    assert r.dados.set_index("data_hora_utc").loc["2025-01-01 01:00", "temperatura_c"] == 27.0

    motivos = set(zip(r.rejeicoes["variavel"], r.rejeicoes["motivo"].str.split(" ").str[0]))
    assert ("temperatura_c", "fora") in motivos
    assert ("umidade_pct", "fora") in motivos
    assert ("orvalho_c", "ponto") in motivos

    linha_80 = r.dados.set_index("data_hora_utc").loc["2025-01-01 02:00"]
    assert math.isnan(linha_80["temperatura_c"])        # valor impossível vira ausente...
    assert linha_80["umidade_pct"] == 70                # ...sem perder as outras medições
