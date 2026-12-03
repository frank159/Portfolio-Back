"""Regras compartilhadas entre o formulário público e o painel."""
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.engine import Connection


def definir_usuario(conn: Connection, usuario_id: int | None) -> None:
    """Informa ao trigger trg_lead_historico quem mudou a etapa (variável de sessão @usuario_id).

    Sempre definimos (inclusive como NULL): conexões do pool são reaproveitadas e a variável
    de sessão de uma requisição anterior não pode "vazar" para outro usuário.
    """
    conn.execute(text("SET @usuario_id = :u"), {"u": usuario_id})


def validar_referencias(conn: Connection, *, motivo_id=None, origem_id=None,
                        responsavel_id=None, sessao_id=None) -> None:
    checagens = [
        (motivo_id, "SELECT 1 FROM motivos_contato WHERE id = :i AND ativo = TRUE", "motivo_id inválido ou inativo."),
        (origem_id, "SELECT 1 FROM origens WHERE id = :i AND ativo = TRUE", "origem_id inválido ou inativo."),
        (responsavel_id, "SELECT 1 FROM usuarios WHERE id = :i AND ativo = TRUE", "responsavel_id inválido ou inativo."),
        (sessao_id, "SELECT 1 FROM sessoes WHERE id = :i", "sessao_id inexistente."),
    ]
    for valor, sql, msg in checagens:
        if valor is not None and not conn.execute(text(sql), {"i": valor}).first():
            raise HTTPException(422, msg)


def registrar_lead(conn: Connection, *, nome: str, email: str, telefone: str, motivo_id: int,
                   origem_id: int, descricao: str | None, sessao_id: int | None,
                   consentimento: bool) -> int:
    """Chama a procedure sp_registrar_lead (cria/atualiza contato, cria lead, grava o evento)."""
    conn.execute(
        text(
            "CALL sp_registrar_lead(:nome, :email, :telefone, :motivo, :origem, "
            ":descricao, :sessao, :cons, @p_lead_id)"
        ),
        {"nome": nome, "email": email, "telefone": telefone, "motivo": motivo_id,
         "origem": origem_id, "descricao": descricao, "sessao": sessao_id, "cons": consentimento},
    )
    return int(conn.execute(text("SELECT @p_lead_id")).scalar_one())
