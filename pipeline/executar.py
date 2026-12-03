"""Orquestração: extrai, decodifica, valida e carrega, registrando cada execução."""
from __future__ import annotations

import logging
from pathlib import Path

import pandas as pd
from sqlalchemy.engine import Engine

from . import banco, config, estacao3g, inmet
from .validacao import validar

log = logging.getLogger(__name__)


def _carregar(engine: Engine, execucao_id: int, df: pd.DataFrame) -> dict:
    resultado = validar(df)
    gravadas = banco.salvar_observacoes(engine, resultado.dados)
    banco.salvar_rejeicoes(engine, execucao_id, resultado.rejeicoes)
    return {
        "linhas_lidas": len(df),
        "linhas_gravadas": gravadas,
        "valores_rejeitados": len(resultado.rejeicoes),
        "linhas_vazias": resultado.linhas_vazias,
        "duplicadas": resultado.duplicadas,
    }


def processar_inmet(engine: Engine, ano: int, uf: str, arquivo_zip: Path | None = None,
                    atualizar: bool = False) -> dict:
    execucao_id = banco.iniciar_execucao(engine, f"INMET {uf} {ano}")
    try:
        caminho = arquivo_zip or inmet.baixar_ano(ano, atualizar=atualizar)
        estacoes = inmet.ler_uf(caminho, uf)
        if not estacoes:
            raise ValueError(f"nenhuma estação da UF {uf} no arquivo {caminho}")
        for estacao, _ in estacoes:
            banco.salvar_estacao(engine, estacao)
        contadores = _carregar(engine, execucao_id, pd.concat([df for _, df in estacoes], ignore_index=True))
    except Exception as erro:
        banco.finalizar_execucao(engine, execucao_id, "erro", erro=str(erro)[:500])
        raise
    banco.finalizar_execucao(engine, execucao_id, "sucesso", **contadores)
    log.info("INMET %s %s: %s", uf, ano, contadores)
    return contadores


def processar_3g(engine: Engine) -> dict:
    execucao_id = banco.iniciar_execucao(engine, "Estação 3G (FTP)")
    try:
        chave = config.chave_estacao_3g()
        ftp = estacao3g.conectar_ftp(config.FTP_HOST, config.FTP_PORTA, config.FTP_USUARIO, config.FTP_SENHA)
        try:
            resultado = estacao3g.coletar_do_ftp(ftp, chave, config.FTP_DIR_ENTRADA)
        finally:
            ftp.quit()

        codigos = set(resultado.leituras["estacao"])
        desconhecidas = codigos - estacao3g.ESTACOES_3G.keys()
        if desconhecidas:
            log.warning("Leituras de estações não cadastradas ignoradas: %s", desconhecidas)
        for codigo in codigos - desconhecidas:
            banco.salvar_estacao(engine, estacao3g.ESTACOES_3G[codigo])
        leituras = resultado.leituras[~resultado.leituras["estacao"].isin(desconhecidas)]

        contadores = _carregar(engine, execucao_id, leituras)
        contadores["mensagens_invalidas"] = resultado.mensagens_invalidas
    except Exception as erro:
        banco.finalizar_execucao(engine, execucao_id, "erro", erro=str(erro)[:500])
        raise
    banco.finalizar_execucao(engine, execucao_id, "sucesso", **contadores)
    log.info("Estação 3G: %d arquivo(s), %s", len(resultado.arquivos), contadores)
    return contadores
