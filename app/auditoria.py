"""Trilha de auditoria imutável por aplicação para ações sensíveis do CRM."""
import json
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Connection

from .security import Sessao


def _mascarar_email(valor: Any) -> Any:
    if not isinstance(valor, str) or "@" not in valor:
        return "[redigido]"
    usuario, dominio = valor.split("@", 1)
    prefixo = usuario[:1] if usuario else "*"
    return f"{prefixo}***@{dominio}"


def _mascarar_telefone(valor: Any) -> Any:
    digitos = "".join(caractere for caractere in str(valor) if caractere.isdigit())
    return f"***{digitos[-4:]}" if digitos else "[redigido]"


def _mascarar_nome(valor: Any) -> Any:
    if not isinstance(valor, str) or not valor.strip():
        return "[redigido]"
    partes = valor.strip().split()
    return " ".join(f"{parte[:1]}***" for parte in partes)


def _redigir(valor: Any) -> Any:
    """Minimiza PII e segredos na trilha sem apagar o contexto da alteração."""
    if isinstance(valor, dict):
        saida = {}
        for chave, item in valor.items():
            nome = str(chave).lower()
            if nome in {"senha", "senha_hash", "password", "token", "access_token", "refresh_token", "token_hash"}:
                continue
            if nome in {"email", "e_mail"}:
                saida[chave] = _mascarar_email(item)
            elif nome in {"telefone", "phone", "celular"}:
                saida[chave] = _mascarar_telefone(item)
            elif nome in {"nome_completo", "nome_cliente"}:
                saida[chave] = _mascarar_nome(item)
            else:
                saida[chave] = _redigir(item)
        return saida
    if isinstance(valor, (list, tuple)):
        return [_redigir(item) for item in valor]
    return valor


def _json_seguro(valor: Any) -> str | None:
    if valor is None:
        return None
    return json.dumps(_redigir(valor), ensure_ascii=False,
                      default=lambda item: item.isoformat() if isinstance(item, (date, datetime)) else str(item))


def registrar(
    conn: Connection,
    sessao: Sessao | None,
    *,
    acao: str,
    entidade: str,
    entidade_id: int | str | None = None,
    antes: Any = None,
    depois: Any = None,
    justificativa: str | None = None,
) -> None:
    """Registra apenas metadados e campos relevantes; nunca registra senhas, tokens ou arquivos."""
    conn.execute(
        text("""INSERT INTO auditoria_crm
            (ator_id, ator_nome, ator_papel, acao, entidade, entidade_id,
             antes_json, depois_json, justificativa, criado_em)
            VALUES (:ator_id, :ator_nome, :ator_papel, :acao, :entidade, :entidade_id,
                    :antes, :depois, :justificativa, NOW())"""),
        {
            "ator_id": sessao.usuario_id if sessao else None,
            "ator_nome": sessao.nome if sessao else "Sistema",
            "ator_papel": sessao.papel if sessao else "sistema",
            "acao": acao,
            "entidade": entidade,
            "entidade_id": str(entidade_id) if entidade_id is not None else None,
            "antes": _json_seguro(antes),
            "depois": _json_seguro(depois),
            "justificativa": justificativa.strip()[:500] if justificativa else None,
        },
    )


def normalizar_linha(linha: dict) -> dict:
    for campo in ("antes_json", "depois_json"):
        valor = linha.get(campo)
        if isinstance(valor, str):
            try:
                linha[campo] = json.loads(valor)
            except (ValueError, TypeError):
                pass
    return linha
