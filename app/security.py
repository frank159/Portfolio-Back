"""Autenticação do painel (login individual com JWT) e chave pública do site.

Como o painel se identifica:
  1. `Authorization: Bearer <jwt>`  → login individual (POST /auth/login). É o caminho normal.
  2. `X-API-Key: <ADMIN_API_KEY>`   → modo legado de integração, sem permissões administrativas.
                                      O painel deve usar JWT individual; mantenha PERMITIR_API_KEY=false.
"""
import secrets
from dataclasses import dataclass
from typing import Literal

import jwt
from fastapi import Depends, Header, HTTPException, status
from fastapi.security import APIKeyHeader, HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import text
from sqlalchemy.engine import Connection

from .config import get_settings
from .db import get_conn
from .tokens import ler_token
from .utils import uma

_bearer = HTTPBearer(auto_error=False, description="Token devolvido por POST /auth/login")
_chave_admin = APIKeyHeader(name="X-API-Key", auto_error=False, description="Chave única do sistema (legado)")


@dataclass(frozen=True)
class Sessao:
    metodo: Literal["jwt", "api_key"]
    usuario_id: int | None = None
    nome: str | None = None
    email: str | None = None
    papel: str = "atendente"


def _igual(a: str, b: str) -> bool:
    return secrets.compare_digest(a.encode(), b.encode())


def _nao_autorizado(msg: str) -> HTTPException:
    return HTTPException(status.HTTP_401_UNAUTHORIZED, msg, headers={"WWW-Authenticate": "Bearer"})


def autenticar(
    cred: HTTPAuthorizationCredentials | None = Depends(_bearer),
    x_api_key: str | None = Depends(_chave_admin),
    conn: Connection = Depends(get_conn),
) -> Sessao:
    cfg = get_settings()

    if cred is not None:
        try:
            dados = ler_token(cred.credentials, cfg.jwt_secret)
        except jwt.ExpiredSignatureError:
            raise _nao_autorizado("Sessão expirada. Entre novamente.")
        except jwt.InvalidTokenError:
            raise _nao_autorizado("Token inválido.")
        try:
            usuario_id = int(dados["sub"])
        except (TypeError, ValueError):
            raise _nao_autorizado("Token inválido.")
        # Confere no banco a cada requisição: desativar o usuário ou trocar a senha derruba o token.
        u = uma(conn.execute(
            text("SELECT id, nome, email, ativo, token_versao, papel FROM usuarios WHERE id = :i"),
            {"i": usuario_id},
        ))
        if not u or not u["ativo"] or u["token_versao"] != dados["v"]:
            raise _nao_autorizado("Sessão encerrada. Entre novamente.")
        return Sessao("jwt", u["id"], u["nome"], u["email"], u["papel"])

    if x_api_key and cfg.permitir_api_key and _igual(x_api_key, cfg.admin_api_key):
        # Chave legada não é uma identidade humana e nunca herda privilégios administrativos.
        # Como "integracao" não existe na matriz RBAC, não acessa endpoints privados de negócio.
        return Sessao("api_key", papel="integracao")

    raise _nao_autorizado("Faça login para continuar.")


def exigir_login(sessao: Sessao = Depends(autenticar)) -> Sessao:
    """Protege todos os endpoints do painel."""
    return sessao


def exigir_chave_publica(x_public_key: str | None = Header(default=None)) -> None:
    """Protege /public/* somente se PUBLIC_API_KEY estiver definida."""
    esperado = get_settings().public_api_key
    if not esperado:
        return
    if not x_public_key or not _igual(x_public_key, esperado):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Chave pública ausente ou inválida.")


def usuario_atual(
    sessao: Sessao = Depends(autenticar),
    x_usuario_id: int | None = Header(default=None),
    conn: Connection = Depends(get_conn),
) -> int | None:
    """Quem está agindo. Vai para o histórico de etapas e para as interações.

    Com login (JWT) é sempre o dono do token; X-Usuario-Id é ignorado, para ninguém agir em nome
    de outra pessoa. Com a chave única (legado) continua valendo X-Usuario-Id.
    """
    if sessao.metodo == "jwt":
        return sessao.usuario_id
    if x_usuario_id is None:
        return None
    ok = conn.execute(
        text("SELECT 1 FROM usuarios WHERE id = :i AND ativo = TRUE"), {"i": x_usuario_id}
    ).first()
    if not ok:
        raise HTTPException(400, "X-Usuario-Id inválido ou usuário inativo.")
    return x_usuario_id
