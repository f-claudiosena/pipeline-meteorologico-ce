"""Testes de ponta a ponta: arquivo -> validação -> banco -> relatório."""
import pandas as pd
from sqlalchemy import select

from pipeline import banco, config, estacao3g, executar, relatorio, simulador


def test_carga_inmet_e_idempotente(engine, zip_inmet):
    primeira = executar.processar_inmet(engine, 2025, "CE", arquivo_zip=zip_inmet)
    assert primeira["linhas_gravadas"] == 5
    assert primeira["valores_rejeitados"] == 3
    assert banco.contar_observacoes(engine) == 5

    executar.processar_inmet(engine, 2025, "CE", arquivo_zip=zip_inmet)
    assert banco.contar_observacoes(engine) == 5        # rodar de novo não duplica

    with engine.connect() as conn:
        execs = conn.execute(select(banco.execucoes.c.status)).scalars().all()
        estacoes = conn.execute(select(banco.estacoes.c.codigo)).scalars().all()
    assert execs == ["sucesso", "sucesso"]
    assert estacoes == ["A999"]                          # a estação de PE foi ignorada


def test_falha_fica_registrada(engine, tmp_path):
    zip_vazio = tmp_path / "vazio.zip"
    import zipfile
    zipfile.ZipFile(zip_vazio, "w").close()
    try:
        executar.processar_inmet(engine, 2025, "CE", arquivo_zip=zip_vazio)
    except ValueError:
        pass
    with engine.connect() as conn:
        status, erro = conn.execute(select(banco.execucoes.c.status, banco.execucoes.c.erro)).one()
    assert status == "erro" and "nenhuma estação" in erro


def test_estacao_3g_via_ftp(engine, chave, servidor_ftp, monkeypatch):
    monkeypatch.setenv("CHAVE_ESTACAO_3G", chave.hex())
    monkeypatch.setattr(config, "FTP_HOST", servidor_ftp["host"])
    monkeypatch.setattr(config, "FTP_PORTA", servidor_ftp["porta"])
    monkeypatch.setattr(config, "FTP_USUARIO", servidor_ftp["usuario"])
    monkeypatch.setattr(config, "FTP_SENHA", servidor_ftp["senha"])

    base = pd.DataFrame({
        "estacao": "A332",
        "data_hora_utc": pd.date_range("2025-01-01", periods=72, freq="h"),
        **{v: 20.0 for v in estacao3g.VARIAVEIS},
    }).assign(umidade_pct=70.0, pressao_hpa=1000.0, vento_rajada_ms=25.0)
    arquivos = simulador.gerar_arquivos(base, chave, taxa_corrupcao=0.05, taxa_defeito=0.05, semente=7)
    ftp = estacao3g.conectar_ftp(**servidor_ftp)
    simulador.enviar(arquivos, ftp, config.FTP_DIR_ENTRADA)
    ftp.quit()

    resultado = executar.processar_3g(engine)
    assert resultado["mensagens_invalidas"] > 0
    assert resultado["linhas_gravadas"] + resultado["mensagens_invalidas"] == 72
    assert resultado["valores_rejeitados"] > 0           # leituras de 99,9 °C barradas

    # arquivos foram movidos: uma segunda coleta não encontra nada novo
    assert executar.processar_3g(engine)["linhas_lidas"] == 0


def test_chave_errada_nao_grava_nada(engine, chave, servidor_ftp, monkeypatch):
    monkeypatch.setenv("CHAVE_ESTACAO_3G", "ff" * 32)
    for nome, valor in [("FTP_HOST", "host"), ("FTP_PORTA", "porta"), ("FTP_USUARIO", "usuario"),
                        ("FTP_SENHA", "senha")]:
        monkeypatch.setattr(config, nome, servidor_ftp[valor])
    base = pd.DataFrame({"estacao": "A332", "data_hora_utc": pd.date_range("2025-01-01", periods=5, freq="h"),
                         **{v: 20.0 for v in estacao3g.VARIAVEIS}})
    ftp = estacao3g.conectar_ftp(**servidor_ftp)
    simulador.enviar(simulador.gerar_arquivos(base, chave, taxa_corrupcao=0), ftp, config.FTP_DIR_ENTRADA)
    ftp.quit()

    resultado = executar.processar_3g(engine)
    assert resultado["mensagens_invalidas"] == 5
    assert banco.contar_observacoes(engine) == 0


def test_relatorio(engine, zip_inmet, tmp_path):
    executar.processar_inmet(engine, 2025, "CE", arquivo_zip=zip_inmet)
    caminho = relatorio.gerar(engine, 2025, tmp_path)
    conteudo = caminho.read_text(encoding="utf-8")
    assert "Relatório Meteorológico — Ceará 2025" in conteudo
    assert "Teste" in conteudo and "data:image/png;base64," in conteudo
