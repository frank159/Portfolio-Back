"""Auxiliares: conversão de resultados, paginação, UPDATE dinâmico, telefone, datas."""
import re
from datetime import date, timedelta

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.engine import Connection, Result

CAMPOS_BOOL = ("ativo", "consentimento_lgpd")  # o MySQL devolve 0/1; aqui viram true/false


def _normalizar(linha: dict) -> dict:
    for campo in CAMPOS_BOOL:
        if linha.get(campo) is not None:
            linha[campo] = bool(linha[campo])
    return linha


def todas(res: Result) -> list[dict]:
    return [_normalizar(dict(r)) for r in res.mappings()]


def uma(res: Result) -> dict | None:
    r = res.mappings().first()
    return _normalizar(dict(r)) if r else None


def paginar(conn: Connection, *, colunas: str, origem: str, onde: list[str],
            params: dict, ordem: str, page: int, per_page: int) -> dict:
    """`colunas`, `origem` e `ordem` são sempre constantes do código (nunca texto do usuário)."""
    clausula = f"WHERE {' AND '.join(onde)}" if onde else ""
    total = conn.execute(text(f"SELECT COUNT(*) {origem} {clausula}"), params).scalar_one()
    res = conn.execute(
        text(f"SELECT {colunas} {origem} {clausula} ORDER BY {ordem} LIMIT :_lim OFFSET :_off"),
        {**params, "_lim": per_page, "_off": (page - 1) * per_page},
    )
    return {
        "items": todas(res),
        "total": total,
        "page": page,
        "per_page": per_page,
        "pages": -(-total // per_page),
    }


def atualizar(conn: Connection, tabela: str, registro_id: int, campos: dict, pk: str = "id") -> None:
    """UPDATE parcial. Os nomes das colunas vêm dos campos dos schemas Pydantic (lista fechada)."""
    if not campos:
        raise HTTPException(400, "Nenhum campo informado para atualização.")
    if not conn.execute(text(f"SELECT 1 FROM {tabela} WHERE {pk} = :_id"), {"_id": registro_id}).first():
        raise HTTPException(404, "Registro não encontrado.")
    sets = ", ".join(f"{c} = :{c}" for c in campos)
    conn.execute(text(f"UPDATE {tabela} SET {sets} WHERE {pk} = :_id"), {**campos, "_id": registro_id})


def like(valor: str) -> str:
    """Escapa % e _ para a busca LIKE não ser afetada por caracteres do usuário."""
    esc = valor.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{esc}%"


def limpar_telefone(valor: str) -> str:
    limpo = re.sub(r"[\s().\-]", "", valor.strip())
    if not re.fullmatch(r"\+?\d{8,15}", limpo):
        raise ValueError("Telefone inválido: use DDD + número (ex.: 41 99999-9999) ou +5541999999999.")
    return limpo


def periodo_padrao(de: date | None, ate: date | None, dias: int = 30) -> tuple[date, date]:
    ate = ate or date.today()
    de = de or ate - timedelta(days=dias)
    return de, ate
