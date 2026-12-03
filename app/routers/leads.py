from datetime import date
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Response
from sqlalchemy import text
from sqlalchemy.engine import Connection

from ..db import get_conn
from ..files import remover
from ..queries import LEAD_COLUNAS, LEAD_FROM, lead_resumo
from ..schemas import LeadAtualizar, LeadCriar, MoverEtapa
from ..security import exigir_login, usuario_atual
from ..services import definir_usuario, registrar_lead, validar_referencias
from ..utils import atualizar, like, paginar, todas, uma

router = APIRouter(prefix="/leads", tags=["Leads"], dependencies=[Depends(exigir_login)])

ORDENACAO = {
    "criado_em": "l.criado_em",
    "valor_estimado": "l.valor_estimado",
    "nome": "c.nome_completo",
    "etapa": "e.ordem",
}


@router.get("", summary="Listar leads (filtros, busca e paginação)")
def listar(
    q: str | None = Query(None, description="Busca por nome, e-mail ou telefone"),
    etapa_id: int | None = None,
    tipo_etapa: Literal["aberto", "ganho", "perdido"] | None = None,
    responsavel_id: int | None = None,
    sem_responsavel: bool = False,
    origem_id: int | None = None,
    motivo_id: int | None = None,
    sem_resposta: bool = Query(False, description="Só leads abertos que ainda não foram respondidos"),
    de: date | None = Query(None, description="Criados a partir de (YYYY-MM-DD)"),
    ate: date | None = Query(None, description="Criados até (inclusive)"),
    ordenar: Literal["criado_em", "valor_estimado", "nome", "etapa"] = "criado_em",
    direcao: Literal["asc", "desc"] = "desc",
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    conn: Connection = Depends(get_conn),
):
    onde: list[str] = []
    p: dict = {}
    if q:
        onde.append("(c.nome_completo LIKE :q OR c.email LIKE :q OR c.telefone LIKE :q)")
        p["q"] = like(q)
    for coluna, valor, nome in [
        ("l.etapa_id", etapa_id, "etapa_id"),
        ("e.tipo", tipo_etapa, "tipo_etapa"),
        ("l.responsavel_id", responsavel_id, "responsavel_id"),
        ("l.origem_id", origem_id, "origem_id"),
        ("l.motivo_id", motivo_id, "motivo_id"),
    ]:
        if valor is not None:
            onde.append(f"{coluna} = :{nome}")
            p[nome] = valor
    if sem_responsavel:
        onde.append("l.responsavel_id IS NULL")
    if sem_resposta:
        onde.append("l.primeira_resposta_em IS NULL AND e.tipo = 'aberto'")
    if de:
        onde.append("l.criado_em >= :de")
        p["de"] = de
    if ate:
        onde.append("l.criado_em < DATE_ADD(:ate, INTERVAL 1 DAY)")
        p["ate"] = ate
    return paginar(
        conn, colunas=LEAD_COLUNAS, origem=LEAD_FROM, onde=onde, params=p,
        ordem=f"{ORDENACAO[ordenar]} {direcao}, l.id DESC", page=page, per_page=per_page,
    )


@router.get("/kanban", summary="Funil em colunas (uma por etapa)")
def kanban(
    por_coluna: int = Query(50, ge=1, le=200, description="Máximo de cards por etapa"),
    responsavel_id: int | None = None,
    conn: Connection = Depends(get_conn),
):
    etapas = todas(conn.execute(text("SELECT id, nome, ordem, tipo FROM etapas_funil ORDER BY ordem")))
    filtro = "AND l.responsavel_id = :resp" if responsavel_id is not None else ""
    for et in etapas:
        p = {"etapa": et["id"], "resp": responsavel_id, "lim": por_coluna}
        tot = uma(conn.execute(
            text(f"""SELECT COUNT(*) AS total, COALESCE(SUM(l.valor_estimado), 0) AS valor_estimado_total
                     FROM leads l WHERE l.etapa_id = :etapa {filtro}"""), p))
        et.update(tot)
        et["leads"] = todas(conn.execute(
            text(f"SELECT {LEAD_COLUNAS} {LEAD_FROM} WHERE l.etapa_id = :etapa {filtro} "
                 "ORDER BY l.criado_em DESC LIMIT :lim"), p))
    return etapas


@router.post("", status_code=201, summary="Cadastrar lead manualmente")
def criar(dados: LeadCriar, conn: Connection = Depends(get_conn)):
    validar_referencias(conn, motivo_id=dados.motivo_id, origem_id=dados.origem_id,
                        responsavel_id=dados.responsavel_id, sessao_id=dados.sessao_id)
    lead_id = registrar_lead(
        conn, nome=dados.nome_completo, email=dados.email, telefone=dados.telefone,
        motivo_id=dados.motivo_id, origem_id=dados.origem_id, descricao=dados.descricao,
        sessao_id=dados.sessao_id, consentimento=dados.consentimento,
    )
    extras = {k: v for k, v in {"responsavel_id": dados.responsavel_id,
                                "valor_estimado": dados.valor_estimado}.items() if v is not None}
    if extras:
        atualizar(conn, "leads", lead_id, extras)
    return {"id": lead_id}


@router.get("/{lead_id}", summary="Detalhe completo do lead")
def detalhe(lead_id: int, conn: Connection = Depends(get_conn)):
    lead = uma(conn.execute(
        text(f"""SELECT {LEAD_COLUNAS}, l.descricao, l.motivo_perda, l.consentimento_lgpd,
                        l.consentimento_em, l.sessao_id
                 {LEAD_FROM} WHERE l.id = :id"""), {"id": lead_id}))
    if not lead:
        raise HTTPException(404, "Lead não encontrado.")
    p = {"id": lead_id}
    lead["arquivos"] = todas(conn.execute(text(
        """SELECT id, nome_original, extensao, mime_type, tamanho_bytes, enviado_em
           FROM arquivos WHERE lead_id = :id ORDER BY id"""), p))
    lead["historico"] = todas(conn.execute(text(
        """SELECT h.id, ea.nome AS etapa_anterior, en.nome AS etapa_nova, u.nome AS usuario, h.alterado_em
           FROM lead_historico h
           LEFT JOIN etapas_funil ea ON ea.id = h.etapa_anterior
           JOIN etapas_funil en      ON en.id = h.etapa_nova
           LEFT JOIN usuarios u      ON u.id = h.usuario_id
           WHERE h.lead_id = :id ORDER BY h.alterado_em, h.id"""), p))
    lead["interacoes"] = todas(conn.execute(text(
        """SELECT i.id, i.tipo, i.direcao, i.resumo, i.proximo_contato_em, i.ocorrido_em, u.nome AS usuario
           FROM interacoes i LEFT JOIN usuarios u ON u.id = i.usuario_id
           WHERE i.lead_id = :id ORDER BY i.ocorrido_em DESC, i.id DESC"""), p))
    lead["origem_trafego"] = None
    if lead["sessao_id"]:
        lead["origem_trafego"] = uma(conn.execute(text(
            """SELECT utm_source, utm_medium, utm_campaign, utm_term, utm_content,
                      referrer, pagina_entrada, dispositivo, iniciada_em
               FROM sessoes WHERE id = :s"""), {"s": lead["sessao_id"]}))
    return lead


@router.patch("/{lead_id}", summary="Atualizar dados do lead (parcial)")
def atualizar_lead(lead_id: int, dados: LeadAtualizar, conn: Connection = Depends(get_conn)):
    campos = dados.model_dump(exclude_unset=True)
    for obrigatorio in ("motivo_id", "origem_id"):
        if obrigatorio in campos and campos[obrigatorio] is None:
            raise HTTPException(422, f"{obrigatorio} não pode ser nulo.")
    validar_referencias(conn, motivo_id=campos.get("motivo_id"), origem_id=campos.get("origem_id"),
                        responsavel_id=campos.get("responsavel_id"))
    atualizar(conn, "leads", lead_id, campos)
    return lead_resumo(conn, lead_id)


@router.post("/{lead_id}/etapa", summary="Mover lead de etapa no funil")
def mover_etapa(
    lead_id: int,
    dados: MoverEtapa,
    usuario_id: int | None = Depends(usuario_atual),
    conn: Connection = Depends(get_conn),
):
    lead = uma(conn.execute(
        text("SELECT etapa_id, valor_fechado, motivo_perda FROM leads WHERE id = :id FOR UPDATE"),
        {"id": lead_id}))
    if not lead:
        raise HTTPException(404, "Lead não encontrado.")
    etapa = uma(conn.execute(text("SELECT id, tipo FROM etapas_funil WHERE id = :i"), {"i": dados.etapa_id}))
    if not etapa:
        raise HTTPException(422, "etapa_id inexistente.")
    if etapa["tipo"] == "perdido" and not (dados.motivo_perda or lead["motivo_perda"]):
        raise HTTPException(422, "Informe motivo_perda ao marcar o lead como perdido.")
    if etapa["tipo"] == "ganho" and dados.valor_fechado is None and lead["valor_fechado"] is None:
        raise HTTPException(422, "Informe valor_fechado ao marcar o lead como ganho.")

    definir_usuario(conn, usuario_id)  # os triggers gravam o histórico e o fechado_em
    conn.execute(
        text("""UPDATE leads SET etapa_id = :etapa,
                       valor_fechado = COALESCE(:vf, valor_fechado),
                       motivo_perda  = COALESCE(:mp, motivo_perda)
                WHERE id = :id"""),
        {"etapa": dados.etapa_id, "vf": dados.valor_fechado, "mp": dados.motivo_perda, "id": lead_id},
    )
    return lead_resumo(conn, lead_id)


@router.delete("/{lead_id}", status_code=204, summary="Excluir lead (e seus arquivos, interações e histórico)")
def excluir(lead_id: int, tarefas: BackgroundTasks, conn: Connection = Depends(get_conn)):
    if not conn.execute(text("SELECT 1 FROM leads WHERE id = :id"), {"id": lead_id}).first():
        raise HTTPException(404, "Lead não encontrado.")
    caminhos = [r["caminho"] for r in todas(conn.execute(
        text("SELECT caminho FROM arquivos WHERE lead_id = :id"), {"id": lead_id}))]
    conn.execute(text("DELETE FROM leads WHERE id = :id"), {"id": lead_id})
    tarefas.add_task(remover, caminhos)  # só apaga do disco depois do commit
    return Response(status_code=204)
