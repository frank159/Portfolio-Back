"""Emissão de links de ativação e recuperação com tokens de uso único."""
import hashlib
import secrets
from sqlalchemy import text
from sqlalchemy.engine import Connection


def emitir(conn: Connection, usuario_id: int, finalidade: str, criado_por: int | None, validade_minutos: int) -> str:
    if finalidade not in {"ativacao", "redefinicao"}:
        raise ValueError("Finalidade de token inválida.")
    # Serializa emissões para a mesma conta: duas solicitações simultâneas não podem
    # deixar dois links válidos para a mesma finalidade.
    existe_usuario = conn.execute(text("SELECT id FROM usuarios WHERE id = :u FOR UPDATE"),
                                  {"u": usuario_id}).first()
    if not existe_usuario:
        raise ValueError("Usuário inexistente para emissão de token de acesso.")
    token = secrets.token_urlsafe(32)
    digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
    conn.execute(text("""UPDATE usuario_tokens_acesso SET usado_em = NOW()
                         WHERE usuario_id = :u AND finalidade = :f AND usado_em IS NULL"""),
                 {"u": usuario_id, "f": finalidade})
    conn.execute(text("""INSERT INTO usuario_tokens_acesso
        (usuario_id, finalidade, token_hash, expira_em, criado_por, criado_em)
        VALUES (:u, :f, :h, DATE_ADD(NOW(), INTERVAL :min MINUTE), :ator, NOW())"""),
        {"u": usuario_id, "f": finalidade, "h": digest, "min": validade_minutos, "ator": criado_por})
    return token
