"""Linha de comando do pipeline.

Exemplos:
    python -m pipeline inmet --ano 2025              # baixa, valida e carrega as estações do CE
    python -m pipeline ftp-servidor                   # sobe o FTP de desenvolvimento
    python -m pipeline simular-3g --ano 2025          # estação 3G envia mensagens criptografadas
    python -m pipeline estacao-3g                     # coleta do FTP, descriptografa e carrega
    python -m pipeline relatorio --ano 2025           # gera o relatório HTML
    python -m pipeline site --anos 2025 2026         # relatórios + página inicial (GitHub Pages)
    python -m pipeline agendar --ano 2025 --a-cada-horas 24   # roda tudo periodicamente
"""
from __future__ import annotations

import argparse
import logging
import sys
import time
from datetime import date
from pathlib import Path

import pandas as pd

from . import banco, config, estacao3g, executar, inmet, relatorio, simulador

log = logging.getLogger("pipeline")


def _cmd_inmet(args) -> None:
    engine = banco.conectar(config.DATABASE_URL)
    executar.processar_inmet(engine, args.ano, args.uf, args.arquivo_zip, atualizar=args.atualizar)


def _cmd_ftp_servidor(args) -> None:
    from .ftp_servidor import criar_servidor

    servidor = criar_servidor(args.pasta, config.FTP_USUARIO, config.FTP_SENHA, porta=config.FTP_PORTA)
    log.info("FTP ouvindo na porta %d, pasta %s", config.FTP_PORTA, args.pasta)
    servidor.serve_forever()


def _cmd_simular_3g(args) -> None:
    caminho = args.arquivo_zip or inmet.baixar_ano(args.ano)
    base = next((df for est, df in inmet.ler_uf(caminho, args.uf) if est.codigo == args.base), None)
    if base is None:
        sys.exit(f"Estação base {args.base} não encontrada no arquivo.")
    if args.dias:
        base = base[base["data_hora_utc"] < base["data_hora_utc"].min() + pd.Timedelta(days=args.dias)]
    arquivos = simulador.gerar_arquivos(base, config.chave_estacao_3g())
    ftp = estacao3g.conectar_ftp(config.FTP_HOST, config.FTP_PORTA, config.FTP_USUARIO, config.FTP_SENHA)
    try:
        simulador.enviar(arquivos, ftp, config.FTP_DIR_ENTRADA)
    finally:
        ftp.quit()


def _cmd_estacao_3g(args) -> None:
    executar.processar_3g(banco.conectar(config.DATABASE_URL))


def _cmd_relatorio(args) -> None:
    caminho = relatorio.gerar(banco.conectar(config.DATABASE_URL), args.ano, config.DIR_RELATORIOS)
    log.info("Relatório gerado: %s", caminho)


def _cmd_site(args) -> None:
    from datetime import datetime, timezone

    engine = banco.conectar(config.DATABASE_URL)
    for ano in args.anos:
        relatorio.gerar(engine, ano, config.DIR_RELATORIOS)
    agora = datetime.now(timezone.utc).strftime("%d/%m/%Y %H:%M")
    log.info("Site gerado: %s", relatorio.gerar_indice(args.anos, config.DIR_RELATORIOS, agora))


def _cmd_agendar(args) -> None:
    engine = banco.conectar(config.DATABASE_URL)
    while True:
        log.info("Iniciando ciclo do pipeline")
        for etapa, funcao in [
            ("INMET", lambda: executar.processar_inmet(engine, args.ano, args.uf, atualizar=True)),
            ("Estação 3G", lambda: executar.processar_3g(engine)),
            ("Relatório", lambda: relatorio.gerar(engine, args.ano, config.DIR_RELATORIOS)),
        ]:
            try:
                funcao()
            except Exception:  # uma etapa com falha não impede as outras; fica registrada no log e no banco
                log.exception("Falha na etapa %s", etapa)
        if args.uma_vez:
            return
        log.info("Próximo ciclo em %s hora(s)", args.a_cada_horas)
        time.sleep(args.a_cada_horas * 3600)


def main(argv: list[str] | None = None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    parser = argparse.ArgumentParser(prog="pipeline", description="Pipeline de dados meteorológicos do Ceará")
    sub = parser.add_subparsers(dest="comando", required=True)

    def com_ano(p):
        p.add_argument("--ano", type=int, default=date.today().year)
        p.add_argument("--uf", default=config.UF_PADRAO)
        return p

    p = com_ano(sub.add_parser("inmet", help="carrega as estações do INMET"))
    p.add_argument("--arquivo-zip", type=Path, help="usar um ZIP local em vez de baixar")
    p.add_argument("--atualizar", action="store_true", help="baixar de novo mesmo com cache")
    p.set_defaults(func=_cmd_inmet)

    p = sub.add_parser("ftp-servidor", help="servidor FTP de desenvolvimento")
    p.add_argument("--pasta", type=Path, default=Path("dados/ftp"))
    p.set_defaults(func=_cmd_ftp_servidor)

    p = com_ano(sub.add_parser("simular-3g", help="estação 3G envia dados criptografados ao FTP"))
    p.add_argument("--base", default="A332", help="estação do INMET usada como base das leituras")
    p.add_argument("--dias", type=int, help="limitar aos N primeiros dias")
    p.add_argument("--arquivo-zip", type=Path)
    p.set_defaults(func=_cmd_simular_3g)

    sub.add_parser("estacao-3g", help="coleta e carrega os dados da estação 3G").set_defaults(func=_cmd_estacao_3g)

    com_ano(sub.add_parser("relatorio", help="gera o relatório HTML")).set_defaults(func=_cmd_relatorio)

    p = sub.add_parser("site", help="gera os relatórios de vários anos e a página inicial")
    p.add_argument("--anos", type=int, nargs="+", required=True)
    p.set_defaults(func=_cmd_site)

    p = com_ano(sub.add_parser("agendar", help="executa o pipeline completo periodicamente"))
    p.add_argument("--a-cada-horas", type=float, default=24)
    p.add_argument("--uma-vez", action="store_true")
    p.set_defaults(func=_cmd_agendar)

    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
