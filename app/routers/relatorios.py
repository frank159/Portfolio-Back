"""Métricas: consultam as views do banco (e um resumo de KPIs para o dashboard)."""
from datetime import date

from fastapi import APIRouter, Depends, Query
from sqlalchemy import text
from sqlalchemy.engine import Connection

from ..db import get_conn
from ..security import Sessao
from ..permissoes import exigir_permissao
from ..security import exigir_login
from ..utils import periodo_padrao, todas, uma

router = APIRouter(prefix="/relatorios", tags=["Relatórios"], dependencies=[Depends(exigir_login)])


@router.get("/resumo", summary="KPIs do período (padrão: últimos 30 dias, por data de criação do lead)")
def resumo(de: date | None = None, ate: date | None = None, conn: Connection = Depends(get_conn), _sessao: Sessao = Depends(exigir_permissao("reports:read"))):
    de, ate = periodo_padrao(de, ate)
    dados = uma(conn.execute(
        text("""SELECT COUNT(*) AS total_leads,
                       COALESCE(SUM(e.tipo = 'aberto'), 0)  AS em_aberto,
                       COALESCE(SUM(e.tipo = 'ganho'), 0)   AS ganhos,
                       COALESCE(SUM(e.tipo = 'perdido'), 0) AS perdidos,
                       COALESCE(ROUND(100 * SUM(e.tipo = 'ganho') / NULLIF(COUNT(*), 0), 1), 0) AS conversao_pct,
                       COALESCE(SUM(IF(e.tipo = 'ganho', l.valor_fechado, 0)), 0)   AS receita,
                       COALESCE(SUM(IF(e.tipo = 'aberto', l.valor_estimado, 0)), 0) AS pipeline_estimado,
                       COALESCE(SUM(l.primeira_resposta_em IS NULL AND e.tipo = 'aberto'), 0) AS aguardando_resposta
                FROM leads l JOIN etapas_funil e ON e.id = l.etapa_id
                WHERE l.criado_em >= :de AND l.criado_em < DATE_ADD(:ate, INTERVAL 1 DAY)"""),
        {"de": de, "ate": ate}))
    return {"periodo": {"de": de, "ate": ate}, **dados}


@router.get("/leads-por-mes", summary="Volume, conversão e receita por mês (vw_leads_por_mes)")
def leads_por_mes(meses: int = Query(12, ge=1, le=120), conn: Connection = Depends(get_conn), _sessao: Sessao = Depends(exigir_permissao("reports:read"))):
    return todas(conn.execute(text("SELECT * FROM vw_leads_por_mes ORDER BY mes DESC LIMIT :n"), {"n": meses}))


@router.get("/origens", summary="Desempenho por origem (vw_desempenho_origem)")
def origens(conn: Connection = Depends(get_conn), _sessao: Sessao = Depends(exigir_permissao("reports:read"))):
    return todas(conn.execute(text("SELECT * FROM vw_desempenho_origem ORDER BY total_leads DESC")))


@router.get("/motivos", summary="Desempenho por motivo de contato (vw_desempenho_motivo)")
def motivos(conn: Connection = Depends(get_conn), _sessao: Sessao = Depends(exigir_permissao("reports:read"))):
    return todas(conn.execute(text("SELECT * FROM vw_desempenho_motivo ORDER BY total_leads DESC")))


@router.get("/funil", summary="Quantos leads já passaram por cada etapa (vw_funil)")
def funil(conn: Connection = Depends(get_conn), _sessao: Sessao = Depends(exigir_permissao("reports:read"))):
    return todas(conn.execute(text("SELECT * FROM vw_funil ORDER BY ordem")))


@router.get("/atendimento", summary="Tempo de resposta e de fechamento por responsável (vw_atendimento)")
def atendimento(conn: Connection = Depends(get_conn), _sessao: Sessao = Depends(exigir_permissao("reports:read"))):
    return todas(conn.execute(text("SELECT * FROM vw_atendimento ORDER BY total_leads DESC")))


@router.get("/conversao-formulario", summary="Sessões → iniciaram → enviaram (vw_conversao_formulario)")
def conversao_formulario(de: date | None = None, ate: date | None = None, conn: Connection = Depends(get_conn), _sessao: Sessao = Depends(exigir_permissao("reports:read"))):
    de, ate = periodo_padrao(de, ate)
    return todas(conn.execute(
        text("""SELECT * FROM vw_conversao_formulario
                WHERE dia BETWEEN :de AND :ate ORDER BY dia DESC, sessoes DESC"""),
        {"de": de, "ate": ate}))


@router.get("/custo-aquisicao", summary="Custo por lead e por cliente (vw_custo_aquisicao)")
def custo_aquisicao(de: date | None = Query(None, description="Mês inicial"),
                    ate: date | None = Query(None, description="Mês final"),
                    conn: Connection = Depends(get_conn), _sessao: Sessao = Depends(exigir_permissao("reports:read"))):
    onde, p = [], {}
    if de:
        onde.append("mes >= :de"); p["de"] = de.replace(day=1)
    if ate:
        onde.append("mes <= :ate"); p["ate"] = ate.replace(day=1)
    clausula = f"WHERE {' AND '.join(onde)}" if onde else ""
    return todas(conn.execute(text(f"SELECT * FROM vw_custo_aquisicao {clausula} ORDER BY mes DESC, origem"), p))
