"""Comandos de administração (rode dentro da pasta crm-api, com o .env configurado).

  python -m app.cli criar-usuario ana@empresa.com --nome "Ana Souza"   # cria já com senha
  python -m app.cli definir-senha ana@empresa.com                      # define/redefine a senha
  python -m app.cli bootstrap-admin admin@empresa.com                  # configura a primeira conta administrativa
  python -m app.cli promover-admin admin@empresa.com                   # concede perfil admin a uma conta ativa

A senha é pedida no terminal (não aparece na tela nem fica no histórico do shell).
Redefinir a senha também derruba as sessões abertas dessa pessoa.
"""
import argparse
import getpass
import sys

from sqlalchemy import text

from . import senhas
from .db import engine
from .auditoria import registrar
from .email_acesso import enviar_email_teste


def _pedir_senha() -> str:
    while True:
        s1 = getpass.getpass("Nova senha: ")
        erro = senhas.validar_nova_senha(s1)
        if erro:
            print(erro)
            continue
        if getpass.getpass("Repita a senha: ") != s1:
            print("As senhas não conferem.")
            continue
        return s1


def criar_usuario(email: str, nome: str) -> int:
    email = email.strip().lower()
    with engine.begin() as conn:
        if conn.execute(text("SELECT 1 FROM usuarios WHERE email = :e"), {"e": email}).first():
            print(f"Já existe usuário com {email}. Use: python -m app.cli definir-senha {email}")
            return 1
    senha = _pedir_senha()
    with engine.begin() as conn:
        res = conn.execute(
            text("INSERT INTO usuarios (nome, email, senha_hash, papel, ativo) VALUES (:n, :e, :h, 'atendente', TRUE)"),
            {"n": nome.strip(), "e": email, "h": senhas.gerar_hash(senha)},
        )
        registrar(conn, None, acao="cli_criar_usuario", entidade="usuario", entidade_id=res.lastrowid,
                  depois={"nome": nome.strip(), "email": email, "papel": "atendente"})
    print(f"Usuário {email} criado.")
    return 0


def definir_senha(email: str) -> int:
    email = email.strip().lower()
    with engine.begin() as conn:
        if not conn.execute(text("SELECT 1 FROM usuarios WHERE email = :e"), {"e": email}).first():
            print(f"Não há usuário com {email}. Para criar: python -m app.cli criar-usuario {email} --nome \"Nome\"")
            return 1
    senha = _pedir_senha()
    with engine.begin() as conn:
        usuario = conn.execute(text("SELECT id FROM usuarios WHERE email = :e"), {"e": email}).mappings().first()
        conn.execute(
            text(
                """UPDATE usuarios
                   SET senha_hash = :h, token_versao = token_versao + 1,
                       tentativas_login = 0, bloqueado_ate = NULL
                   WHERE email = :e"""
            ),
            {"h": senhas.gerar_hash(senha), "e": email},
        )
        # Uma senha definida manualmente invalida links de ativação/recuperação pendentes.
        conn.execute(text("UPDATE usuario_tokens_acesso SET usado_em = NOW() WHERE usuario_id = :i AND usado_em IS NULL"),
                     {"i": usuario["id"]})
        registrar(conn, None, acao="cli_definir_senha", entidade="usuario", entidade_id=usuario["id"],
                  depois={"senha_definida": True, "sessoes_anteriores_invalidas": True})
    print(f"Senha de {email} definida.")
    return 0


def promover_admin(email: str) -> int:
    email = email.strip().lower()
    with engine.begin() as conn:
        conn.execute(text("SELECT id FROM usuarios WHERE papel = 'admin' AND ativo = TRUE ORDER BY id FOR UPDATE")).all()
        usuario = conn.execute(text("SELECT id, papel, ativo, senha_hash FROM usuarios WHERE email = :e FOR UPDATE"),
                               {"e": email}).mappings().first()
        if not usuario:
            print("Usuário não encontrado. Crie a conta primeiro.")
            return 1
        if not usuario["ativo"] or not usuario["senha_hash"]:
            print("A conta precisa estar ativa e ter senha definida antes de receber o perfil administrador.")
            return 1
        conn.execute(text("UPDATE usuarios SET papel = 'admin', token_versao = token_versao + 1 WHERE id = :i"), {"i": usuario["id"]})
        registrar(conn, None, acao="cli_promover_admin", entidade="usuario", entidade_id=usuario["id"],
                  antes={"papel": usuario["papel"]}, depois={"papel": "admin"})
    print(f"{email} promovido a administrador. Faça login novamente para atualizar a sessão.")
    return 0


def bootstrap_admin(email: str) -> int:
    """Define a senha e cria o primeiro administrador, somente se ainda não houver um ativo."""
    email = email.strip().lower()
    with engine.begin() as conn:
        conn.execute(text("SELECT id FROM usuarios WHERE papel = 'admin' AND ativo = TRUE ORDER BY id FOR UPDATE")).all()
        usuario = conn.execute(text("SELECT id, nome, papel, ativo FROM usuarios WHERE email = :e FOR UPDATE"),
                               {"e": email}).mappings().first()
        existe_admin = conn.execute(text("SELECT 1 FROM usuarios WHERE papel = 'admin' AND ativo = TRUE LIMIT 1")).first()
        if existe_admin:
            print("Já existe um administrador ativo. Use promover-admin somente conforme a política da empresa.")
            return 1
        if not usuario:
            print("Usuário não encontrado. Cadastre primeiro a conta inicial no sistema legado ou com criar-usuario.")
            return 1
        if not usuario["ativo"]:
            print("A conta está inativa. Ative-a antes de configurar o primeiro administrador.")
            return 1

    senha = _pedir_senha()
    with engine.begin() as conn:
        conn.execute(text("SELECT id FROM usuarios WHERE papel = 'admin' AND ativo = TRUE ORDER BY id FOR UPDATE")).all()
        existe_admin = conn.execute(text("SELECT 1 FROM usuarios WHERE papel = 'admin' AND ativo = TRUE LIMIT 1")).first()
        if existe_admin:
            print("Outro administrador foi configurado durante a operação. Nenhuma alteração foi feita.")
            return 1
        usuario = conn.execute(text("SELECT id, papel, ativo FROM usuarios WHERE email = :e FOR UPDATE"),
                               {"e": email}).mappings().first()
        if not usuario or not usuario["ativo"]:
            print("A conta deixou de estar disponível/ativa. Nenhuma alteração foi feita.")
            return 1
        conn.execute(text("""UPDATE usuarios SET senha_hash = :h, papel = 'admin',
                          token_versao = token_versao + 1, tentativas_login = 0, bloqueado_ate = NULL
                          WHERE id = :i"""), {"h": senhas.gerar_hash(senha), "i": usuario["id"]})
        conn.execute(text("UPDATE usuario_tokens_acesso SET usado_em = NOW() WHERE usuario_id = :i AND usado_em IS NULL"),
                     {"i": usuario["id"]})
        registrar(conn, None, acao="cli_bootstrap_admin", entidade="usuario", entidade_id=usuario["id"],
                  antes={"papel": usuario["papel"]}, depois={"papel": "admin", "senha_definida": True})
    print(f"Primeiro administrador configurado: {email}. Faça login com a nova senha.")
    return 0


def testar_smtp(destinatario: str) -> int:
    try:
        enviar_email_teste(destinatario.strip())
    except Exception as exc:
        print(f"Falha no teste SMTP: {exc}")
        return 1
    print(f"E-mail de teste enviado para {destinatario.strip()}.")
    return 0


def main() -> int:
    p = argparse.ArgumentParser(prog="python -m app.cli", description="Administração do CRM")
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("criar-usuario", help="Cria um usuário com senha")
    c.add_argument("email")
    c.add_argument("--nome", required=True)
    d = sub.add_parser("definir-senha", help="Define ou redefine a senha de um usuário existente")
    d.add_argument("email")
    b = sub.add_parser("bootstrap-admin", help="Configura a primeira conta administrativa e sua senha")
    b.add_argument("email")
    m = sub.add_parser("promover-admin", help="Concede perfil admin a uma conta ativa com senha")
    m.add_argument("email")
    t = sub.add_parser("testar-smtp", help="Envia um e-mail para testar a configuração SMTP")
    t.add_argument("destinatario")
    a = p.parse_args()
    if a.cmd == "criar-usuario": return criar_usuario(a.email, a.nome)
    if a.cmd == "definir-senha": return definir_senha(a.email)
    if a.cmd == "bootstrap-admin": return bootstrap_admin(a.email)
    if a.cmd == "testar-smtp": return testar_smtp(a.destinatario)
    return promover_admin(a.email)


if __name__ == "__main__":
    sys.exit(main())
