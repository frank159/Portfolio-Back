import pytest
from fastapi import HTTPException

from app.permissoes import PERMISSOES_POR_PAPEL, exigir_acesso_lead, possui
from app.security import Sessao


def sessao(papel: str, usuario_id: int = 7) -> Sessao:
    return Sessao("jwt", usuario_id, "Teste", "teste@empresa.com", papel)


def test_papeis_conhecidos_e_matriz_minimo_privilegio():
    assert set(PERMISSOES_POR_PAPEL) == {"admin", "coordenador", "marketing", "atendente"}
    assert possui(sessao("admin"), "qualquer:permissao")
    assert possui(sessao("coordenador"), "audit:read")
    assert not possui(sessao("coordenador"), "users:manage")
    assert possui(sessao("marketing"), "marketing:write")
    assert not possui(sessao("marketing"), "leads:read_all")
    assert possui(sessao("atendente"), "leads:read_assigned")
    assert not possui(sessao("atendente"), "leads:read_all")
    assert not possui(sessao("atendente"), "leads:delete")


def test_papel_desconhecido_nao_recebe_permissao():
    assert not possui(sessao("integracao"), "leads:read_all")
    assert not possui(sessao("invalido"), "*")


def test_atendente_so_acessa_a_propria_carteira():
    exigir_acesso_lead(sessao("atendente", 7), 7)
    with pytest.raises(HTTPException) as erro:
        exigir_acesso_lead(sessao("atendente", 7), 8)
    assert erro.value.status_code == 404
    with pytest.raises(HTTPException) as erro_sem_dono:
        exigir_acesso_lead(sessao("atendente", 7), None)
    assert erro_sem_dono.value.status_code == 404


def test_coordenador_nao_fica_restrito_a_carteira():
    exigir_acesso_lead(sessao("coordenador", 7), 8)
    exigir_acesso_lead(sessao("coordenador", 7), None)


def test_matriz_por_funcao_impede_acesso_cruzado():
    assert possui(sessao("coordenador"), "origins:read")  # Configurações precisa listar origens
    assert possui(sessao("coordenador"), "origins:manage")
    assert possui(sessao("coordenador"), "users:responsibles")
    assert possui(sessao("coordenador"), "users:list")
    assert not possui(sessao("coordenador"), "interactions:delete_all")
    assert not possui(sessao("coordenador"), "files:delete_all")
    assert not possui(sessao("coordenador"), "users:manage")
    assert not possui(sessao("marketing"), "contacts:read_all")
    assert possui(sessao("marketing"), "origins:read")
    assert not possui(sessao("marketing"), "origins:manage")
    assert possui(sessao("marketing"), "marketing:write")
    assert possui(sessao("atendente"), "agenda:read_assigned")
    assert not possui(sessao("atendente"), "interactions:delete_all")
    assert not possui(sessao("integracao"), "audit:read")


def test_auditoria_redige_credenciais_e_mascara_contato():
    from app.auditoria import _json_seguro
    import json

    registro = json.loads(_json_seguro({
        "email": "cliente@exemplo.com",
        "telefone": "+55 11 99999-1234",
        "nome_completo": "Maria Souza",
        "senha_hash": "nao-pode-sair",
        "responsavel_id": 8,
    }))
    assert registro["email"] == "c***@exemplo.com"
    assert registro["telefone"] == "***1234"
    assert registro["nome_completo"] == "M*** S***"
    assert "senha_hash" not in registro
    assert registro["responsavel_id"] == 8
