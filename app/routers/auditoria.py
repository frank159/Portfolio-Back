from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import text
from sqlalchemy.engine import Connection

from ..db import get_conn
from ..permissoes import exigir_permissao
from ..auditoria import normalizar_linha
from ..utils import todas

router = APIRouter(prefix="/auditoria", tags=["Auditoria"], dependencies=[Depends(exigir_permissao("audit:read"))])


@router.get("", summary="Consultar trilha de auditoria do CRM")
def listar(
    entidade: str | None = Query(None, max_length=60),
    entidade_id: str | None = Query(None, max_length=80),
    ator_id: int | None = Query(None, ge=1),
    acao: str | None = Query(None, max_length=60),
    de: date | None = None,
    ate: date | None = None,
    page: int = Query(1, ge=1),
    per_page: int = Query(50, ge=1, le=100),
    conn: Connection = Depends(get_conn),
):
    if de and ate and de > ate:
        raise HTTPException(422, "A data inicial não pode ser posterior à data final.")
    filtros, params = [], {}
    for coluna, valor, nome in (("entidade", entidade, "entidade"), ("entidade_id", entidade_id, "entidade_id"),
                                ("ator_id", ator_id, "ator_id"), ("acao", acao, "acao")):
        if valor is not None and valor != "":
            filtros.append(f"{coluna} = :{nome}")
            params[nome] = valor
    if de:
        filtros.append("criado_em >= :de")
        params["de"] = de
    if ate:
        filtros.append("criado_em < DATE_ADD(:ate, INTERVAL 1 DAY)")
        params["ate"] = ate
    where = f"WHERE {' AND '.join(filtros)}" if filtros else ""
    total = conn.execute(text(f"SELECT COUNT(*) FROM auditoria_crm {where}"), params).scalar_one()
    params_pagina = {**params, "limite": per_page, "offset": (page - 1) * per_page}
    linhas = todas(conn.execute(text(f"""SELECT id, ator_id, ator_nome, ator_papel, acao, entidade, entidade_id,
                         antes_json, depois_json, justificativa, criado_em
                  FROM auditoria_crm {where} ORDER BY id DESC LIMIT :limite OFFSET :offset"""), params_pagina))
    return {
        "items": [normalizar_linha(linha) for linha in linhas],
        "total": total,
        "page": page,
        "per_page": per_page,
        "pages": max(1, (total + per_page - 1) // per_page),
    }
