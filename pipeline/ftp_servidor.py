"""Servidor FTP de desenvolvimento, que faz o papel do servidor onde a estação 3G
deposita os arquivos (no mundo real, mantido pela instituição parceira)."""
from __future__ import annotations

from pathlib import Path

from pyftpdlib.authorizers import DummyAuthorizer
from pyftpdlib.handlers import FTPHandler
from pyftpdlib.servers import FTPServer


def criar_servidor(pasta: Path, usuario: str, senha: str, host: str = "0.0.0.0",
                   porta: int = 2121) -> FTPServer:
    pasta.mkdir(parents=True, exist_ok=True)
    autorizador = DummyAuthorizer()
    autorizador.add_user(usuario, senha, str(pasta), perm="elradfmw")
    handler = type("Handler", (FTPHandler,), {"authorizer": autorizador, "passive_ports": range(30000, 30010)})
    return FTPServer((host, porta), handler)
