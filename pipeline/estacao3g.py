"""Estação 3G: mensagens binárias criptografadas, depositadas num servidor FTP.

Formato de cada leitura (antes de criptografar), em big-endian:
    código da estação  4 bytes ASCII
    data/hora UTC      uint32 (segundos desde 1970)
    9 medições         int16 cada, com escala fixa; -32768 = ausente

Cada leitura é criptografada com AES-256-GCM (nonce aleatório de 12 bytes). O GCM é
"autenticado": se um único byte for corrompido na transmissão, a descriptografia
falha em vez de gerar um valor errado silenciosamente.

No arquivo, as mensagens ficam em sequência: [tamanho uint16][nonce][cifrado+tag].

Observação: o formato e o algoritmo são uma simulação didática, não o protocolo
de nenhuma estação real.
"""
from __future__ import annotations

import ftplib
import io
import logging
import math
import os
import struct
from dataclasses import dataclass, field
from datetime import datetime, timezone

import pandas as pd
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .inmet import VARIAVEIS, Estacao

log = logging.getLogger(__name__)

# Cadastro das estações 3G conhecidas (os metadados não viajam na mensagem).
ESTACOES_3G = {
    "S3G1": Estacao(codigo="S3G1", nome="Estação 3G (simulada)", uf="CE",
                    latitude=-5.1, longitude=-38.4, altitude=None, fonte="3G"),
}

FORMATO = struct.Struct(">4sI9h")
DADOS_ASSOCIADOS = b"EST3G-v1"  # versão do protocolo, autenticada junto com a mensagem
AUSENTE = -32768
TAMANHO_NONCE = 12

# Escala de cada variável no int16 (valor real = inteiro / escala), na ordem de VARIAVEIS.
ESCALAS = {
    "precipitacao_mm": 10,
    "pressao_hpa": 10,
    "radiacao_kjm2": 1,
    "temperatura_c": 10,
    "orvalho_c": 10,
    "umidade_pct": 10,
    "vento_direcao_graus": 1,
    "vento_rajada_ms": 10,
    "vento_velocidade_ms": 10,
}


@dataclass
class ResultadoLeitura:
    leituras: pd.DataFrame
    mensagens_invalidas: int = 0
    arquivos: list[str] = field(default_factory=list)


# ---------- empacotamento ----------

def empacotar(codigo: str, data_hora_utc: datetime, valores: dict[str, float]) -> bytes:
    inteiros = []
    for variavel in VARIAVEIS:
        valor = valores.get(variavel)
        if valor is None or (isinstance(valor, float) and math.isnan(valor)):
            inteiros.append(AUSENTE)
        else:
            inteiros.append(max(-32767, min(32767, round(valor * ESCALAS[variavel]))))
    segundos = int(data_hora_utc.replace(tzinfo=timezone.utc).timestamp())
    return FORMATO.pack(codigo.encode("ascii"), segundos, *inteiros)


def desempacotar(dados: bytes) -> dict:
    codigo, segundos, *inteiros = FORMATO.unpack(dados)
    leitura = {
        "estacao": codigo.decode("ascii"),
        "data_hora_utc": datetime.fromtimestamp(segundos, tz=timezone.utc).replace(tzinfo=None),
    }
    for variavel, inteiro in zip(VARIAVEIS, inteiros):
        leitura[variavel] = float("nan") if inteiro == AUSENTE else inteiro / ESCALAS[variavel]
    return leitura


# ---------- criptografia ----------

def criptografar(chave: bytes, mensagem: bytes) -> bytes:
    nonce = os.urandom(TAMANHO_NONCE)
    return nonce + AESGCM(chave).encrypt(nonce, mensagem, DADOS_ASSOCIADOS)


def descriptografar(chave: bytes, quadro: bytes) -> bytes:
    nonce, cifrado = quadro[:TAMANHO_NONCE], quadro[TAMANHO_NONCE:]
    return AESGCM(chave).decrypt(nonce, cifrado, DADOS_ASSOCIADOS)


def montar_arquivo(quadros: list[bytes]) -> bytes:
    return b"".join(struct.pack(">H", len(q)) + q for q in quadros)


def separar_quadros(conteudo: bytes) -> list[bytes]:
    quadros, posicao = [], 0
    while posicao + 2 <= len(conteudo):
        (tamanho,) = struct.unpack_from(">H", conteudo, posicao)
        posicao += 2
        quadros.append(conteudo[posicao:posicao + tamanho])
        posicao += tamanho
    return quadros


def decodificar_arquivo(chave: bytes, conteudo: bytes) -> tuple[list[dict], int]:
    """Descriptografa e desempacota um arquivo. Retorna (leituras, mensagens inválidas)."""
    leituras, invalidas = [], 0
    for quadro in separar_quadros(conteudo):
        try:
            leituras.append(desempacotar(descriptografar(chave, quadro)))
        except (InvalidTag, struct.error, ValueError, UnicodeDecodeError):
            invalidas += 1  # corrompida na transmissão, adulterada ou chave errada
    return leituras, invalidas


# ---------- FTP ----------

def conectar_ftp(host: str, porta: int, usuario: str, senha: str) -> ftplib.FTP:
    ftp = ftplib.FTP()
    ftp.connect(host, porta, timeout=30)
    ftp.login(usuario, senha)
    return ftp


def _garantir_pasta(ftp: ftplib.FTP, pasta: str) -> None:
    try:
        ftp.mkd(pasta)
    except ftplib.error_perm:
        pass  # já existe


def enviar_arquivo(ftp: ftplib.FTP, pasta: str, nome: str, conteudo: bytes) -> None:
    _garantir_pasta(ftp, pasta)
    ftp.storbinary(f"STOR {pasta}/{nome}", io.BytesIO(conteudo))


def coletar_do_ftp(ftp: ftplib.FTP, chave: bytes, pasta_entrada: str) -> ResultadoLeitura:
    """Baixa os arquivos novos, descriptografa e move cada um para a pasta de processados."""
    pasta_processados = pasta_entrada.rstrip("/") + "_processados"
    _garantir_pasta(ftp, pasta_entrada)
    _garantir_pasta(ftp, pasta_processados)

    todas, invalidas, arquivos = [], 0, []
    for caminho in sorted(ftp.nlst(pasta_entrada)):
        nome = caminho.rsplit("/", 1)[-1]
        if not nome.endswith(".bin"):
            continue
        buffer = io.BytesIO()
        ftp.retrbinary(f"RETR {pasta_entrada}/{nome}", buffer.write)
        leituras, ruins = decodificar_arquivo(chave, buffer.getvalue())
        todas.extend(leituras)
        invalidas += ruins
        arquivos.append(nome)
        ftp.rename(f"{pasta_entrada}/{nome}", f"{pasta_processados}/{nome}")
        log.info("%s: %d leituras, %d mensagens inválidas", nome, len(leituras), ruins)

    colunas = ["estacao", "data_hora_utc", *VARIAVEIS]
    return ResultadoLeitura(pd.DataFrame(todas, columns=colunas), invalidas, arquivos)
