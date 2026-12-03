"""Comandos de administração (rode dentro da pasta crm-api, com o .env configurado).

  python -m app.cli criar-usuario ana@empresa.com --nome "Ana Souza"   # cria já com senha
  python -m app.cli definir-senha ana@empresa.com                      # define/redefine a senha

A senha é pedida no terminal (não aparece na tela nem fica no histórico do shell).
Redefinir a senha também derruba as sessões abertas dessa pessoa.
"""
import argparse
import getpass
import sys

from sqlalchemy import text

from . import senhas
from .db import engine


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
        conn.execute(
            text("INSERT INTO usuarios (nome, email, senha_hash, ativo) VALUES (:n, :e, :h, TRUE)"),
            {"n": nome.strip(), "e": email, "h": senhas.gerar_hash(senha)},
        )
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
        conn.execute(
            text(
                """UPDATE usuarios
                   SET senha_hash = :h, token_versao = token_versao + 1,
                       tentativas_login = 0, bloqueado_ate = NULL
                   WHERE email = :e"""
            ),
            {"h": senhas.gerar_hash(senha), "e": email},
        )
    print(f"Senha de {email} definida.")
    return 0


def main() -> int:
    p = argparse.ArgumentParser(prog="python -m app.cli", description="Administração do CRM")
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("criar-usuario", help="Cria um usuário com senha")
    c.add_argument("email")
    c.add_argument("--nome", required=True)
    d = sub.add_parser("definir-senha", help="Define ou redefine a senha de um usuário existente")
    d.add_argument("email")
    a = p.parse_args()
    return criar_usuario(a.email, a.nome) if a.cmd == "criar-usuario" else definir_senha(a.email)


if __name__ == "__main__":
    sys.exit(main())
