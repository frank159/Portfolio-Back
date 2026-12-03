"""JWT de sessão (HS256). Funções puras: o segredo é sempre passado por quem chama."""
import uuid
from datetime import datetime, timedelta, timezone

import jwt

ISSUER = "crm-api"
ALGORITMO = "HS256"


def criar_token(*, usuario_id: int, versao: int, segredo: str, minutos: int) -> tuple[str, int]:
    """Devolve (token, segundos_de_validade). `v` é a `token_versao` do usuário no banco."""
    agora = datetime.now(timezone.utc)
    claims = {
        "sub": str(usuario_id),
        "v": versao,
        "iss": ISSUER,
        "iat": agora,
        "exp": agora + timedelta(minutes=minutos),
        "jti": uuid.uuid4().hex,
    }
    return jwt.encode(claims, segredo, algorithm=ALGORITMO), minutos * 60


def ler_token(token: str, segredo: str) -> dict:
    """Valida assinatura, emissor e validade. Levanta `jwt.InvalidTokenError` (ou subclasse)."""
    return jwt.decode(
        token, segredo, algorithms=[ALGORITMO], issuer=ISSUER,
        options={"require": ["exp", "sub", "iss", "v"]},
    )
