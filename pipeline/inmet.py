"""Extração e decodificação dos arquivos de estações automáticas do INMET.

Cada arquivo anual (ZIP) traz um CSV por estação, com:
- 8 linhas de metadados ("CHAVE:;VALOR"), como código, nome e coordenadas;
- cabeçalho e dados separados por ";", decimal com vírgula, codificação latin-1;
- valores ausentes em branco ou como -9999 (anos mais antigos);
- data/hora em UTC, em formatos que mudaram ao longo dos anos.
"""
from __future__ import annotations

import io
import logging
import re
import time
import unicodedata
import zipfile
from dataclasses import dataclass
from pathlib import Path

import pandas as pd
import requests

from . import config

log = logging.getLogger(__name__)

# Colunas que interessam, identificadas por trechos do nome (sem acento, maiúsculo).
# A ordem importa: "VENTO, DIRECAO" precisa vir antes de qualquer regra mais genérica.
MAPA_COLUNAS = [
    ("PRECIPITACAO TOTAL", "precipitacao_mm"),
    ("PRESSAO ATMOSFERICA AO NIVEL DA ESTACAO", "pressao_hpa"),
    ("RADIACAO GLOBAL", "radiacao_kjm2"),
    ("BULBO SECO", "temperatura_c"),
    ("TEMPERATURA DO PONTO DE ORVALHO", "orvalho_c"),
    ("UMIDADE RELATIVA DO AR", "umidade_pct"),
    ("VENTO, DIRECAO", "vento_direcao_graus"),
    ("VENTO, RAJADA", "vento_rajada_ms"),
    ("VENTO, VELOCIDADE", "vento_velocidade_ms"),
]
VARIAVEIS = [destino for _, destino in MAPA_COLUNAS]
TENTATIVAS = 3


@dataclass
class Estacao:
    codigo: str
    nome: str
    uf: str
    latitude: float | None
    longitude: float | None
    altitude: float | None
    fonte: str = "INMET"


def _normalizar(texto: str) -> str:
    sem_acento = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", sem_acento).strip().upper()


def _numero(texto: str) -> float | None:
    try:
        return float(texto.replace(",", "."))
    except (AttributeError, ValueError):
        return None


def baixar_ano(ano: int, destino: Path | None = None, atualizar: bool = False) -> Path:
    """Baixa o ZIP anual do INMET. Usa o cache local, a menos que `atualizar` seja True
    (necessário para o ano corrente, cujo arquivo o INMET atualiza periodicamente)."""
    destino = destino or config.DIR_DADOS_BRUTOS
    destino.mkdir(parents=True, exist_ok=True)
    caminho = destino / f"inmet_{ano}.zip"
    if caminho.exists() and not atualizar:
        log.info("Usando arquivo em cache: %s", caminho)
        return caminho

    url = config.URL_INMET.format(ano=ano)
    temporario = caminho.with_suffix(".part")
    for tentativa in range(1, TENTATIVAS + 1):
        try:
            log.info("Baixando %s (tentativa %d)", url, tentativa)
            with requests.get(url, stream=True, timeout=120,
                              headers={"User-Agent": "Mozilla/5.0 (pipeline-meteorologico-ce)"}) as resposta:
                resposta.raise_for_status()
                with open(temporario, "wb") as arquivo:
                    for bloco in resposta.iter_content(chunk_size=1 << 20):
                        arquivo.write(bloco)
            break
        except requests.RequestException:
            if tentativa == TENTATIVAS:
                raise
            log.warning("Falha no download; nova tentativa em %d s", 10 * tentativa)
            time.sleep(10 * tentativa)  # o servidor do INMET às vezes derruba a conexão
    temporario.replace(caminho)  # só aparece com o nome final se o download terminou
    return caminho


def arquivos_da_uf(caminho_zip: Path, uf: str) -> list[str]:
    """Lista os CSVs de estações de uma UF dentro do ZIP anual."""
    padrao = re.compile(rf"INMET_[A-Z]+_{uf.upper()}_", re.IGNORECASE)
    with zipfile.ZipFile(caminho_zip) as zf:
        return sorted(n for n in zf.namelist() if padrao.search(n) and n.upper().endswith(".CSV"))


def decodificar_csv(conteudo: bytes) -> tuple[Estacao, pd.DataFrame]:
    """Converte um CSV bruto do INMET em (metadados da estação, DataFrame padronizado).

    O DataFrame resultante tem as colunas: estacao, data_hora_utc e as VARIAVEIS (float).
    """
    texto = conteudo.decode("latin-1")
    linhas = texto.splitlines()

    meta = {}
    for linha in linhas[:8]:
        chave, _, valor = linha.partition(":;")
        meta[_normalizar(chave)] = valor.strip()

    codigo = next(v for k, v in meta.items() if k.startswith("CODIGO"))
    estacao = Estacao(
        codigo=codigo,
        nome=meta.get("ESTACAO", codigo).title(),
        uf=meta.get("UF", ""),
        latitude=_numero(meta.get("LATITUDE", "")),
        longitude=_numero(meta.get("LONGITUDE", "")),
        altitude=_numero(meta.get("ALTITUDE", "")),
    )

    bruto = pd.read_csv(io.StringIO("\n".join(linhas[8:])), sep=";", dtype=str)
    bruto = bruto.loc[:, ~bruto.columns.str.startswith("Unnamed")]  # ";" no fim de cada linha

    colunas = {}
    for original in bruto.columns[2:]:
        nome = _normalizar(original)
        for trecho, destino in MAPA_COLUNAS:
            if trecho in nome and destino not in colunas.values():
                colunas[original] = destino
                break

    df = pd.DataFrame(index=bruto.index)
    df["estacao"] = codigo
    df["data_hora_utc"] = _converter_data_hora(bruto.iloc[:, 0], bruto.iloc[:, 1])
    for original, destino in colunas.items():
        valores = pd.to_numeric(bruto[original].str.replace(",", ".", regex=False), errors="coerce")
        df[destino] = valores.mask(valores <= -9999)  # -9999 = ausente nos anos antigos
    for variavel in VARIAVEIS:
        if variavel not in df:
            df[variavel] = float("nan")

    return estacao, df[["estacao", "data_hora_utc", *VARIAVEIS]]


def _converter_data_hora(datas: pd.Series, horas: pd.Series) -> pd.Series:
    """Aceita '2025/01/31' ou '2019-01-31' e '0300 UTC' ou '03:00'."""
    datas = datas.str.replace("-", "/", regex=False)
    horas = horas.str.replace(" UTC", "", regex=False).str.replace(":", "", regex=False).str.zfill(4)
    return pd.to_datetime(datas + " " + horas, format="%Y/%m/%d %H%M", errors="coerce")


def ler_uf(caminho_zip: Path, uf: str) -> list[tuple[Estacao, pd.DataFrame]]:
    """Decodifica todas as estações de uma UF de um ZIP anual."""
    resultado = []
    with zipfile.ZipFile(caminho_zip) as zf:
        for nome in arquivos_da_uf(caminho_zip, uf):
            estacao, df = decodificar_csv(zf.read(nome))
            log.info("%s (%s): %d linhas", estacao.nome, estacao.codigo, len(df))
            resultado.append((estacao, df))
    return resultado
