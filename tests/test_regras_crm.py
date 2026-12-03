import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, text

from app.services import recalcular_primeira_resposta, validar_referencias


def _banco():
    engine = create_engine("sqlite:///:memory:")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE leads (id INTEGER PRIMARY KEY, primeira_resposta_em TEXT NULL)"))
        conn.execute(text("""CREATE TABLE interacoes (
            id INTEGER PRIMARY KEY, lead_id INTEGER, tipo TEXT, direcao TEXT, ocorrido_em TEXT
        )"""))
        conn.execute(text("INSERT INTO leads (id, primeira_resposta_em) VALUES (1, NULL)"))
    return engine


def test_primeira_resposta_ignora_entrada_e_nota_e_pega_saida_mais_antiga():
    engine = _banco()
    with engine.begin() as conn:
        conn.execute(text("""INSERT INTO interacoes VALUES
            (1, 1, 'whatsapp', 'entrada', '2026-12-03 09:00:00'),
            (2, 1, 'nota', 'saida', '2026-12-03 09:05:00'),
            (3, 1, 'telefone', 'saida', '2026-12-03 09:10:00'),
            (4, 1, 'email', 'saida', '2026-12-03 09:20:00')"""))
        recalcular_primeira_resposta(conn, 1)
        valor = conn.execute(text("SELECT primeira_resposta_em FROM leads WHERE id = 1")).scalar_one()
    assert valor == "2026-12-03 09:10:00"


def test_excluir_a_primeira_saida_recalcula_para_proxima_ou_null():
    engine = _banco()
    with engine.begin() as conn:
        conn.execute(text("""INSERT INTO interacoes VALUES
            (1, 1, 'whatsapp', 'saida', '2026-12-03 09:10:00'),
            (2, 1, 'email', 'saida', '2026-12-03 09:20:00')"""))
        recalcular_primeira_resposta(conn, 1)
        conn.execute(text("DELETE FROM interacoes WHERE id = 1"))
        recalcular_primeira_resposta(conn, 1)
        valor = conn.execute(text("SELECT primeira_resposta_em FROM leads WHERE id = 1")).scalar_one()
        conn.execute(text("DELETE FROM interacoes WHERE id = 2"))
        recalcular_primeira_resposta(conn, 1)
        vazio = conn.execute(text("SELECT primeira_resposta_em FROM leads WHERE id = 1")).scalar_one()
    assert valor == "2026-12-03 09:20:00"
    assert vazio is None


def _banco_usuarios():
    engine = create_engine("sqlite:///:memory:")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE usuarios (id INTEGER PRIMARY KEY, ativo BOOLEAN, senha_hash TEXT, papel TEXT)"))
        conn.execute(text("INSERT INTO usuarios VALUES (1, TRUE, 'hash', 'atendente'), (2, TRUE, 'hash', 'coordenador'), (3, TRUE, 'hash', 'admin'), (4, TRUE, 'hash', 'marketing'), (5, FALSE, 'hash', 'atendente'), (6, TRUE, NULL, 'atendente')"))
    return engine


def test_responsavel_precisa_ser_usuario_ativo_ativado_e_de_perfil_operacional():
    engine = _banco_usuarios()
    with engine.begin() as conn:
        for usuario_id in (1, 2, 3):
            validar_referencias(conn, responsavel_id=usuario_id)
        with pytest.raises(HTTPException) as marketing:
            validar_referencias(conn, responsavel_id=4)
        assert marketing.value.status_code == 422
        with pytest.raises(HTTPException):
            validar_referencias(conn, responsavel_id=5)
        with pytest.raises(HTTPException):
            validar_referencias(conn, responsavel_id=6)


def test_referencia_null_continua_permitindo_fila_sem_responsavel():
    engine = _banco_usuarios()
    with engine.begin() as conn:
        validar_referencias(conn, responsavel_id=None)
