"""Configurações do pipeline, lidas de variáveis de ambiente."""
import os
from pathlib import Path

# PostgreSQL em produção (Docker); SQLite por padrão para rodar localmente sem nada instalado.
DATABASE_URL = os.environ.get("DATABASE_URL", "sqlite:///dados/meteo.db")

# Cache dos arquivos baixados e saída dos relatórios.
DIR_DADOS_BRUTOS = Path(os.environ.get("DIR_DADOS_BRUTOS", "dados/brutos"))
DIR_RELATORIOS = Path(os.environ.get("DIR_RELATORIOS", "relatorios"))

# Arquivos anuais das estações automáticas do INMET.
URL_INMET = "https://portal.inmet.gov.br/uploads/dadoshistoricos/{ano}.zip"
UF_PADRAO = os.environ.get("UF", "CE")

# Estação 3G: servidor FTP onde a estação deposita as mensagens criptografadas.
FTP_HOST = os.environ.get("FTP_HOST", "localhost")
FTP_PORTA = int(os.environ.get("FTP_PORTA", "2121"))
FTP_USUARIO = os.environ.get("FTP_USUARIO", "estacao")
FTP_SENHA = os.environ.get("FTP_SENHA", "estacao")
FTP_DIR_ENTRADA = os.environ.get("FTP_DIR_ENTRADA", "/entrada")


def chave_estacao_3g() -> bytes:
    """Chave AES-256 da estação 3G, em hexadecimal (64 caracteres), vinda do ambiente.

    Nunca fica no código: em produção vem de um cofre de segredos ou de variável de ambiente.
    """
    valor = os.environ.get("CHAVE_ESTACAO_3G", "")
    try:
        chave = bytes.fromhex(valor)
    except ValueError as erro:
        raise RuntimeError("CHAVE_ESTACAO_3G não é um hexadecimal válido") from erro
    if len(chave) != 32:
        raise RuntimeError("CHAVE_ESTACAO_3G deve ter 64 caracteres hexadecimais (AES-256)")
    return chave
