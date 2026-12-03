"""Testes das peças puras do login e da proteção (rodam sem banco e sem servidor).
    pip install pytest && pytest
"""
import jwt
import pytest

from app import senhas
from app.limitador import LimitadorJanela, ip_cliente
from app.tokens import criar_token, ler_token

SEGREDO = "x" * 48


def test_senha_correta_e_errada():
    h = senhas.gerar_hash("uma-senha-boa-123")
    assert h.startswith("scrypt$")
    assert senhas.verificar("uma-senha-boa-123", h)
    assert not senhas.verificar("outra-senha-123", h)


def test_hashes_diferentes_para_a_mesma_senha():
    assert senhas.gerar_hash("uma-senha-boa-123") != senhas.gerar_hash("uma-senha-boa-123")


def test_sem_hash_ou_hash_invalido_nunca_autentica():
    assert not senhas.verificar("qualquer", None)
    assert not senhas.verificar("qualquer", "lixo")
    assert not senhas.verificar("qualquer", "scrypt$15$8$3$@@@$@@@")


def test_politica_de_senha():
    assert senhas.validar_nova_senha("curta") is not None
    assert senhas.validar_nova_senha("aaaaaaaaaaaa") is not None
    assert senhas.validar_nova_senha(" com espaco nas pontas ") is not None
    assert senhas.validar_nova_senha("uma-senha-boa-123") is None


def test_token_ida_e_volta():
    token, seg = criar_token(usuario_id=7, versao=2, segredo=SEGREDO, minutos=10)
    dados = ler_token(token, SEGREDO)
    assert dados["sub"] == "7" and dados["v"] == 2 and seg == 600


def test_token_com_outro_segredo_ou_expirado_ou_adulterado():
    token, _ = criar_token(usuario_id=7, versao=0, segredo=SEGREDO, minutos=10)
    with pytest.raises(jwt.InvalidTokenError):
        ler_token(token, "y" * 48)
    expirado, _ = criar_token(usuario_id=7, versao=0, segredo=SEGREDO, minutos=-1)
    with pytest.raises(jwt.ExpiredSignatureError):
        ler_token(expirado, SEGREDO)
    with pytest.raises(jwt.InvalidTokenError):
        ler_token(token[:-2] + "xx", SEGREDO)


def test_token_sem_assinatura_e_recusado():
    sem_assinatura = jwt.encode({"sub": "1", "v": 0, "iss": "crm-api", "exp": 9999999999}, key=None, algorithm="none")
    with pytest.raises(jwt.InvalidTokenError):
        ler_token(sem_assinatura, SEGREDO)


def test_limitador_bloqueia_e_libera_depois_da_janela():
    t = [0.0]
    lim = LimitadorJanela(relogio=lambda: t[0])
    assert all(lim.permitir("ip", 3, 60)[0] for _ in range(3))
    ok, espera = lim.permitir("ip", 3, 60)
    assert not ok and 1 <= espera <= 60
    assert lim.permitir("outro-ip", 3, 60)[0]      # cada chave tem a sua contagem
    t[0] = 61.0
    assert lim.permitir("ip", 3, 60)[0]


def test_limitador_limpa_chaves_antigas():
    t = [0.0]
    lim = LimitadorJanela(max_chaves=10, relogio=lambda: t[0])
    for i in range(10):
        lim.permitir(f"ip{i}", 1, 10)
    t[0] = 100.0
    lim.permitir("novo", 1, 10)
    lim.permitir("novo2", 1, 10)
    assert len(lim._acessos) < 10


def test_ip_cliente():
    assert ip_cliente("10.0.0.1", "1.2.3.4", 0) == "10.0.0.1"                     # sem proxy: ignora o header
    assert ip_cliente("10.0.0.1", "1.2.3.4", 1) == "1.2.3.4"
    assert ip_cliente("10.0.0.1", "9.9.9.9, 1.2.3.4", 1) == "1.2.3.4"             # começo da lista é forjável
    assert ip_cliente("10.0.0.1", "9.9.9.9, 1.2.3.4, 5.6.7.8", 2) == "1.2.3.4"
    assert ip_cliente("10.0.0.1", None, 1) == "10.0.0.1"
    assert ip_cliente(None, None, 0) == "desconhecido"


def test_assinaturas_basicas_de_arquivos():
    from app.files import _conteudo_compativel

    assert _conteudo_compativel("pdf", b"%PDF-1.7\n")
    assert _conteudo_compativel("jpg", b"\xff\xd8\xff\xe0")
    assert _conteudo_compativel("png", b"\x89PNG\r\n\x1a\n")
    assert _conteudo_compativel("docx", b"PK\x03\x04payload")
    assert _conteudo_compativel("txt", b"Texto simples")
    assert not _conteudo_compativel("pdf", b"MZ\x00\x00executavel")
    assert not _conteudo_compativel("png", b"<script>alert(1)</script>")
