import os
import socket
import threading
import zipfile
from pathlib import Path

import pytest

from pipeline import banco
from pipeline.ftp_servidor import criar_servidor

CABECALHO = (
    "Data;Hora UTC;PRECIPITAÇÃO TOTAL, HORÁRIO (mm);PRESSAO ATMOSFERICA AO NIVEL DA ESTACAO, HORARIA (mB);"
    "PRESSÃO ATMOSFERICA MAX.NA HORA ANT. (AUT) (mB);PRESSÃO ATMOSFERICA MIN. NA HORA ANT. (AUT) (mB);"
    "RADIACAO GLOBAL (Kj/m²);TEMPERATURA DO AR - BULBO SECO, HORARIA (°C);TEMPERATURA DO PONTO DE ORVALHO (°C);"
    "TEMPERATURA MÁXIMA NA HORA ANT. (AUT) (°C);TEMPERATURA MÍNIMA NA HORA ANT. (AUT) (°C);"
    "TEMPERATURA ORVALHO MAX. NA HORA ANT. (AUT) (°C);TEMPERATURA ORVALHO MIN. NA HORA ANT. (AUT) (°C);"
    "UMIDADE REL. MAX. NA HORA ANT. (AUT) (%);UMIDADE REL. MIN. NA HORA ANT. (AUT) (%);"
    "UMIDADE RELATIVA DO AR, HORARIA (%);VENTO, DIREÇÃO HORARIA (gr) (° (gr));VENTO, RAJADA MAXIMA (m/s);"
    "VENTO, VELOCIDADE HORARIA (m/s);"
)


def csv_inmet(codigo: str, nome: str, linhas: list[str]) -> bytes:
    """Monta um CSV no formato real do INMET (latin-1, ';', vírgula decimal)."""
    meta = [
        "REGIAO:;NE", "UF:;CE", f"ESTACAO:;{nome}", f"CODIGO (WMO):;{codigo}",
        "LATITUDE:;-5,1", "LONGITUDE:;-38,37", "ALTITUDE:;72,5", "DATA DE FUNDACAO:;20/07/07",
    ]
    return "\n".join(meta + [CABECALHO] + linhas).encode("latin-1")


def linha(data: str, hora: str, chuva="", pressao="1000,2", temp="27,5", orvalho="21,3",
          umidade="70", direcao="90", rajada="6,1", vento="3,2", radiacao="1500") -> str:
    return (f"{data};{hora};{chuva};{pressao};;;{radiacao};{temp};{orvalho};;;;;;;"
            f"{umidade};{direcao};{rajada};{vento};")


@pytest.fixture
def csv_valido() -> bytes:
    return csv_inmet("A999", "TESTE", [
        linha("2025/01/01", "0000 UTC"),
        linha("2025/01/01", "0100 UTC", chuva="2,4", temp="26,9"),
        linha("2025/01/01", "0200 UTC", temp="80"),                      # sensor com defeito
        linha("2025/01/01", "0300 UTC", umidade="120"),                  # umidade impossível
        linha("2025/01/01", "0400 UTC", orvalho="30", temp="25"),        # orvalho > temperatura
        "2025/01/01;0500 UTC;;;;;;;;;;;;;;;;;;",                         # estação fora do ar
        linha("2025/01/01", "0100 UTC", chuva="2,6", temp="27,0"),       # duplicada (reenvio)
    ])


@pytest.fixture
def zip_inmet(tmp_path: Path, csv_valido: bytes) -> Path:
    caminho = tmp_path / "inmet_2025.zip"
    with zipfile.ZipFile(caminho, "w") as zf:
        zf.writestr("2025/INMET_NE_CE_A999_TESTE_01-01-2025_A_31-12-2025.CSV", csv_valido)
        zf.writestr("2025/INMET_NE_PE_A301_RECIFE_01-01-2025_A_31-12-2025.CSV",
                    csv_inmet("A301", "RECIFE", [linha("2025/01/01", "0000 UTC")]))
    return caminho


@pytest.fixture
def engine(tmp_path: Path):
    """SQLite por padrão; no CI, TEST_DATABASE_URL aponta para um PostgreSQL de verdade."""
    url = os.environ.get("TEST_DATABASE_URL") or f"sqlite:///{tmp_path / 'teste.db'}"
    engine = banco.conectar(url)
    yield engine
    banco.metadata.drop_all(engine)
    engine.dispose()


@pytest.fixture
def chave() -> bytes:
    return bytes.fromhex("00112233445566778899aabbccddeeff00112233445566778899aabbccddeeff")


@pytest.fixture
def servidor_ftp(tmp_path: Path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        porta = s.getsockname()[1]
    servidor = criar_servidor(tmp_path / "ftp", "estacao", "senha", host="127.0.0.1", porta=porta)
    thread = threading.Thread(target=servidor.serve_forever, kwargs={"timeout": 0.1}, daemon=True)
    thread.start()
    yield {"host": "127.0.0.1", "porta": porta, "usuario": "estacao", "senha": "senha"}
    servidor.close_all()
