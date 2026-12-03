"""Login individual: e-mail + senha → JWT."""
import hashlib

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.engine import Connection

from .. import senhas
from ..config import get_settings
from ..db import get_conn
from ..security import Sessao, exigir_login
from ..tokens import criar_token
from ..tokens_acesso import emitir
from ..email_acesso import enviar_link_acesso, smtp_configurado
from ..auditoria import registrar
from ..utils import uma

router = APIRouter(prefix="/auth", tags=["Autenticação"])


class LoginIn(BaseModel):
    # str simples (não EmailStr): o login não deve rejeitar e-mails que o cadastro aceitou.
    email: str = Field(min_length=3, max_length=254)
    senha: str = Field(min_length=1, max_length=256)


class SolicitarRedefinicaoIn(BaseModel):
    email: str = Field(min_length=3, max_length=254)


class AcessoTokenIn(BaseModel):
    token: str = Field(min_length=20, max_length=256)
    nova_senha: str = Field(min_length=1, max_length=128)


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
        "usuario": {"id": usuario["id"], "nome": usuario["nome"], "email": usuario["email"], "papel": usuario.get("papel", "atendente")},
    }


@router.post("/login", summary="Entrar com e-mail e senha")
def login(dados: LoginIn, conn: Connection = Depends(get_conn)):
    cfg = get_settings()
    email = dados.email.strip().lower()
    fingerprint = hashlib.sha256(email.encode("utf-8")).hexdigest()[:20]
    u = uma(conn.execute(
        text(
            """SELECT id, nome, email, senha_hash, ativo, token_versao, papel,
                      COALESCE(GREATEST(TIMESTAMPDIFF(SECOND, NOW(), bloqueado_ate), 0), 0) AS bloqueio_s
               FROM usuarios WHERE email = :e"""
        ),
        {"e": email},
    ))

    if u and u["bloqueio_s"] > 0:
        registrar(conn, None, acao="login_bloqueado", entidade="autenticacao",
                  depois={"email_fingerprint": fingerprint, "resultado": "bloqueado"})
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
        # Registra tentativa sem guardar senha nem expor o e-mail em texto puro.
        registrar(conn, None, acao="login_falha", entidade="autenticacao",
                  entidade_id=u["id"] if u else None,
                  depois={"email_fingerprint": fingerprint, "resultado": "credenciais_invalidas"})
        # Mesma mensagem para e-mail inexistente, senha errada ou usuário inativo.
        return _erro(401, "E-mail ou senha incorretos.")

    conn.execute(
        text("UPDATE usuarios SET tentativas_login = 0, bloqueado_ate = NULL, ultimo_login_em = NOW() WHERE id = :i"),
        {"i": u["id"]},
    )
    registrar(conn, Sessao("jwt", u["id"], u["nome"], u["email"], u["papel"]),
              acao="login_sucesso", entidade="usuario", entidade_id=u["id"])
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
    return {"metodo": "jwt", "usuario": {"id": sessao.usuario_id, "nome": sessao.nome, "email": sessao.email, "papel": sessao.papel}}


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
    # Uma troca voluntária também invalida links de ativação/recuperação ainda pendentes.
    conn.execute(text("UPDATE usuario_tokens_acesso SET usado_em = NOW() WHERE usuario_id = :i AND usado_em IS NULL"),
                 {"i": sessao.usuario_id})
    registrar(conn, sessao, acao="trocar_senha", entidade="usuario", entidade_id=sessao.usuario_id,
              depois={"senha_alterada": True, "sessoes_anteriores_invalidas": True})
    versao = conn.execute(text("SELECT token_versao FROM usuarios WHERE id = :i"), {"i": sessao.usuario_id}).scalar_one()
    return _resposta_token({"id": sessao.usuario_id, "nome": sessao.nome, "email": sessao.email, "papel": sessao.papel}, versao)


@router.post("/encerrar-sessoes", status_code=204, summary="Sair de todos os dispositivos")
def encerrar_sessoes(sessao: Sessao = Depends(exigir_login), conn: Connection = Depends(get_conn)):
    if sessao.metodo != "jwt":
        raise HTTPException(403, "Entre com seu usuário para encerrar sessões.")
    conn.execute(text("UPDATE usuarios SET token_versao = token_versao + 1 WHERE id = :i"), {"i": sessao.usuario_id})
    registrar(conn, sessao, acao="encerrar_sessoes", entidade="usuario", entidade_id=sessao.usuario_id,
              depois={"todas_sessoes_anteriores_invalidas": True})


@router.post("/esqueci-senha", status_code=202, summary="Solicitar link de redefinição de senha")
def esqueci_senha(dados: SolicitarRedefinicaoIn, tarefas: BackgroundTasks, conn: Connection = Depends(get_conn)):
    """Resposta neutra para não revelar se um endereço existe no CRM."""
    cfg = get_settings()
    if not smtp_configurado():
        raise HTTPException(503, "O envio de e-mail ainda não está configurado. Procure o administrador.")
    email = dados.email.strip().lower()
    fingerprint = hashlib.sha256(email.encode("utf-8")).hexdigest()[:20]
    u = uma(conn.execute(
        text("SELECT id, nome, email, ativo, senha_hash FROM usuarios WHERE email = :e"), {"e": email}
    ))
    if u and u["ativo"] and u["senha_hash"]:
        token = emitir(conn, u["id"], "redefinicao", None, cfg.redefinicao_expira_minutos)
        link = f"{cfg.app_public_url.rstrip('/')}/redefinir-senha?token={token}"
        tarefas.add_task(enviar_link_acesso, u["email"], u["nome"], link, "redefinicao")
    registrar(conn, None, acao="solicitar_redefinicao", entidade="autenticacao",
              depois={"email_fingerprint": fingerprint, "solicitacao_processada": True})
    return {"mensagem": "Se o endereço estiver cadastrado e ativo, enviaremos um link de redefinição."}


def _consumir_token(conn: Connection, token: str, finalidade: str, nova_senha: str):
    erro = senhas.validar_nova_senha(nova_senha)
    if erro:
        raise HTTPException(422, erro)
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    registro = uma(conn.execute(text("""SELECT t.id AS token_id, t.usuario_id, t.expira_em, t.usado_em,
                    u.nome, u.email, u.ativo
             FROM usuario_tokens_acesso t JOIN usuarios u ON u.id = t.usuario_id
             WHERE t.token_hash = :h AND t.finalidade = :f AND t.expira_em > NOW() FOR UPDATE"""),
             {"h": token_hash, "f": finalidade}))
    if not registro or registro["usado_em"] is not None or not registro["ativo"]:
        raise HTTPException(400, "Link inválido, já utilizado ou expirado. Solicite um novo link.")
    conn.execute(text("""UPDATE usuarios SET senha_hash = :h, token_versao = token_versao + 1,
                       tentativas_login = 0, bloqueado_ate = NULL WHERE id = :u"""),
                 {"h": senhas.gerar_hash(nova_senha), "u": registro["usuario_id"]})
    conn.execute(text("UPDATE usuario_tokens_acesso SET usado_em = NOW() WHERE id = :i"), {"i": registro["token_id"]})
    conn.execute(text("""UPDATE usuario_tokens_acesso SET usado_em = NOW()
                         WHERE usuario_id = :u AND usado_em IS NULL"""), {"u": registro["usuario_id"]})
    registrar(conn, None, acao="senha_definida_por_link" if finalidade == "ativacao" else "senha_redefinida",
              entidade="usuario", entidade_id=registro["usuario_id"],
              depois={"email": registro["email"], "finalidade": finalidade})


@router.post("/ativar", status_code=204, summary="Ativar conta e definir a senha inicial")
def ativar_conta(dados: AcessoTokenIn, conn: Connection = Depends(get_conn)):
    _consumir_token(conn, dados.token, "ativacao", dados.nova_senha)
    return Response(status_code=204)


@router.post("/redefinir-senha", status_code=204, summary="Redefinir senha por link temporário")
def redefinir_senha(dados: AcessoTokenIn, conn: Connection = Depends(get_conn)):
    _consumir_token(conn, dados.token, "redefinicao", dados.nova_senha)
    return Response(status_code=204)
