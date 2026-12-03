"""Login individual: e-mail + senha → JWT."""
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.engine import Connection

from .. import senhas
from ..config import get_settings
from ..db import get_conn
from ..security import Sessao, exigir_login
from ..tokens import criar_token
from ..utils import uma

router = APIRouter(prefix="/auth", tags=["Autenticação"])


class LoginIn(BaseModel):
    # str simples (não EmailStr): o login não deve rejeitar e-mails que o cadastro aceitou.
    email: str = Field(min_length=3, max_length=254)
    senha: str = Field(min_length=1, max_length=256)


class TrocarSenhaIn(BaseModel):
    senha_atual: str = Field(min_length=1, max_length=256)
    nova_senha: str = Field(min_length=1, max_length=256)


def _erro(status: int, mensagem: str, **headers) -> JSONResponse:
    # Devolvemos a resposta (em vez de levantar HTTPException) de propósito: get_conn faz
    # ROLLBACK quando há exceção, e o contador de falhas de login precisa ser gravado.
    return JSONResponse(status_code=status, content={"detail": mensagem}, headers={k.replace("_", "-"): str(v) for k, v in headers.items()})


def _resposta_token(usuario: dict, versao: int) -> dict:
    cfg = get_settings()
    token, expira_em = criar_token(
        usuario_id=usuario["id"], versao=versao, segredo=cfg.jwt_secret, minutos=cfg.jwt_expira_minutos
    )
    return {
        "access_token": token,
        "token_type": "bearer",
        "expires_in": expira_em,
        "usuario": {"id": usuario["id"], "nome": usuario["nome"], "email": usuario["email"]},
    }


@router.post("/login", summary="Entrar com e-mail e senha")
def login(dados: LoginIn, conn: Connection = Depends(get_conn)):
    cfg = get_settings()
    email = dados.email.strip().lower()
    u = uma(conn.execute(
        text(
            """SELECT id, nome, email, senha_hash, ativo, token_versao,
                      COALESCE(GREATEST(TIMESTAMPDIFF(SECOND, NOW(), bloqueado_ate), 0), 0) AS bloqueio_s
               FROM usuarios WHERE email = :e"""
        ),
        {"e": email},
    ))

    if u and u["bloqueio_s"] > 0:
        minutos = -(-u["bloqueio_s"] // 60)
        return _erro(429, f"Muitas tentativas. Tente de novo em {minutos} min.", Retry_After=u["bloqueio_s"])

    hash_guardado = u["senha_hash"] if u else None
    senha_ok = senhas.verificar(dados.senha, hash_guardado)  # gasta o mesmo tempo se o e-mail não existe

    if not (u and u["ativo"] and senha_ok):
        if u:
            # MySQL aplica os SET da esquerda para a direita: no IF abaixo, tentativas_login já está somado.
            conn.execute(
                text(
                    """UPDATE usuarios
                       SET tentativas_login = LEAST(tentativas_login + 1, 250),
                           bloqueado_ate = IF(tentativas_login >= :max,
                                              NOW() + INTERVAL :min MINUTE, bloqueado_ate)
                       WHERE id = :i"""
                ),
                {"i": u["id"], "max": cfg.login_max_tentativas, "min": cfg.login_bloqueio_minutos},
            )
        # Mesma mensagem para e-mail inexistente, senha errada ou usuário inativo.
        return _erro(401, "E-mail ou senha incorretos.")

    conn.execute(
        text("UPDATE usuarios SET tentativas_login = 0, bloqueado_ate = NULL, ultimo_login_em = NOW() WHERE id = :i"),
        {"i": u["id"]},
    )
    if senhas.precisa_rehash(hash_guardado):
        conn.execute(
            text("UPDATE usuarios SET senha_hash = :h WHERE id = :i"),
            {"h": senhas.gerar_hash(dados.senha), "i": u["id"]},
        )
    return _resposta_token(u, u["token_versao"])


@router.get("/eu", summary="Quem está logado")
def eu(sessao: Sessao = Depends(exigir_login)):
    if sessao.metodo != "jwt":
        return {"metodo": "api_key", "usuario": None}
    return {"metodo": "jwt", "usuario": {"id": sessao.usuario_id, "nome": sessao.nome, "email": sessao.email}}


@router.post("/senha", summary="Trocar a própria senha (encerra as outras sessões)")
def trocar_senha(dados: TrocarSenhaIn, sessao: Sessao = Depends(exigir_login), conn: Connection = Depends(get_conn)):
    if sessao.metodo != "jwt":
        raise HTTPException(403, "Entre com seu usuário para trocar a senha.")
    atual = uma(conn.execute(text("SELECT senha_hash FROM usuarios WHERE id = :i"), {"i": sessao.usuario_id}))
    if not atual or not senhas.verificar(dados.senha_atual, atual["senha_hash"]):
        raise HTTPException(401, "Senha atual incorreta.")
    erro = senhas.validar_nova_senha(dados.nova_senha)
    if erro:
        raise HTTPException(422, erro)
    if dados.nova_senha == dados.senha_atual:
        raise HTTPException(422, "A nova senha precisa ser diferente da atual.")
    conn.execute(
        text("UPDATE usuarios SET senha_hash = :h, token_versao = token_versao + 1 WHERE id = :i"),
        {"h": senhas.gerar_hash(dados.nova_senha), "i": sessao.usuario_id},
    )
    versao = conn.execute(text("SELECT token_versao FROM usuarios WHERE id = :i"), {"i": sessao.usuario_id}).scalar_one()
    return _resposta_token({"id": sessao.usuario_id, "nome": sessao.nome, "email": sessao.email}, versao)


@router.post("/encerrar-sessoes", status_code=204, summary="Sair de todos os dispositivos")
def encerrar_sessoes(sessao: Sessao = Depends(exigir_login), conn: Connection = Depends(get_conn)):
    if sessao.metodo != "jwt":
        raise HTTPException(403, "Entre com seu usuário para encerrar sessões.")
    conn.execute(text("UPDATE usuarios SET token_versao = token_versao + 1 WHERE id = :i"), {"i": sessao.usuario_id})
