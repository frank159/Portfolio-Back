from datetime import date
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Response
from sqlalchemy import text
from sqlalchemy.engine import Connection

from ..auditoria import registrar
from ..db import get_conn
from ..files import remover
from ..queries import LEAD_COLUNAS, LEAD_FROM, lead_resumo
from ..schemas import LeadAtualizar, LeadCriar, MoverEtapa
from ..security import Sessao, autenticar, usuario_atual
from ..permissoes import exigir_acesso_lead, exigir_permissao, exigir_uma_das
from ..services import definir_usuario, registrar_lead, validar_referencias
from ..utils import atualizar, like, paginar, todas, uma

router = APIRouter(prefix="/leads", tags=["Leads"])

ORDENACAO = {"criado_em": "l.criado_em", "valor_estimado": "l.valor_estimado", "nome": "c.nome_completo", "etapa": "e.ordem"}


def _lead_acessivel(conn: Connection, lead_id: int, sessao: Sessao, bloquear: bool = False) -> dict:
    lock = " FOR UPDATE" if bloquear else ""
    linha = uma(conn.execute(text(f"SELECT id, responsavel_id, etapa_id, motivo_id, origem_id, valor_estimado, valor_fechado, motivo_perda, descricao FROM leads WHERE id = :i{lock}"), {"i": lead_id}))
    if not linha:
        raise HTTPException(404, "Lead não encontrado.")
    exigir_acesso_lead(sessao, linha["responsavel_id"])
    return linha


@router.get("", summary="Listar leads (filtros, busca e paginação)")
def listar(
    q: str | None = Query(None), etapa_id: int | None = None,
    tipo_etapa: Literal["aberto", "ganho", "perdido"] | None = None,
    responsavel_id: int | None = None, sem_responsavel: bool = False,
    origem_id: int | None = None, motivo_id: int | None = None, sem_resposta: bool = False,
    de: date | None = None, ate: date | None = None,
    ordenar: Literal["criado_em", "valor_estimado", "nome", "etapa"] = "criado_em",
    direcao: Literal["asc", "desc"] = "desc", page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    sessao: Sessao = Depends(exigir_uma_das("leads:read_all", "leads:read_assigned")),
    conn: Connection = Depends(get_conn),
):
    onde: list[str] = []
    p: dict = {}
    if q:
        onde.append("(c.nome_completo LIKE :q OR c.email LIKE :q OR c.telefone LIKE :q)")
        p["q"] = like(q)
    for coluna, valor, nome in [("l.etapa_id", etapa_id, "etapa_id"), ("e.tipo", tipo_etapa, "tipo_etapa"),
                                ("l.origem_id", origem_id, "origem_id"), ("l.motivo_id", motivo_id, "motivo_id")]:
        if valor is not None:
            onde.append(f"{coluna} = :{nome}"); p[nome] = valor
    if sessao.papel == "atendente":
        onde.append("l.responsavel_id = :ator"); p["ator"] = sessao.usuario_id
    elif responsavel_id is not None:
        onde.append("l.responsavel_id = :responsavel_id"); p["responsavel_id"] = responsavel_id
    if sem_responsavel and sessao.papel != "atendente": onde.append("l.responsavel_id IS NULL")
    if sem_resposta: onde.append("l.primeira_resposta_em IS NULL AND e.tipo = 'aberto'")
    if de: onde.append("l.criado_em >= :de"); p["de"] = de
    if ate: onde.append("l.criado_em < DATE_ADD(:ate, INTERVAL 1 DAY)"); p["ate"] = ate
    return paginar(conn, colunas=LEAD_COLUNAS, origem=LEAD_FROM, onde=onde, params=p,
                   ordem=f"{ORDENACAO[ordenar]} {direcao}, l.id DESC", page=page, per_page=per_page)


@router.get("/kanban", summary="Funil em colunas (uma por etapa)")
def kanban(por_coluna: int = Query(50, ge=1, le=200), responsavel_id: int | None = None,
           sessao: Sessao = Depends(exigir_uma_das("leads:read_all", "leads:read_assigned")),
           conn: Connection = Depends(get_conn)):
    etapas = todas(conn.execute(text("SELECT id, nome, ordem, tipo FROM etapas_funil ORDER BY ordem")))
    if sessao.papel == "atendente":
        filtro = "AND l.responsavel_id = :resp"; responsavel_id = sessao.usuario_id
    else:
        filtro = "AND l.responsavel_id = :resp" if responsavel_id is not None else ""
    for et in etapas:
        p = {"etapa": et["id"], "resp": responsavel_id, "lim": por_coluna}
        tot = uma(conn.execute(text(f"""SELECT COUNT(*) AS total, COALESCE(SUM(l.valor_estimado), 0) AS valor_estimado_total
                     FROM leads l WHERE l.etapa_id = :etapa {filtro}"""), p))
        et.update(tot)
        et["leads"] = todas(conn.execute(text(f"SELECT {LEAD_COLUNAS} {LEAD_FROM} WHERE l.etapa_id = :etapa {filtro} ORDER BY l.criado_em DESC LIMIT :lim"), p))
    return etapas


@router.post("", status_code=201, summary="Cadastrar lead manualmente")
def criar(dados: LeadCriar, sessao: Sessao = Depends(exigir_permissao("leads:create")),
          conn: Connection = Depends(get_conn)):
    responsavel_id = dados.responsavel_id
    if sessao.papel == "atendente": responsavel_id = sessao.usuario_id
    validar_referencias(conn, motivo_id=dados.motivo_id, origem_id=dados.origem_id,
                        responsavel_id=responsavel_id, sessao_id=dados.sessao_id)
    lead_id = registrar_lead(conn, nome=dados.nome_completo, email=dados.email, telefone=dados.telefone,
        motivo_id=dados.motivo_id, origem_id=dados.origem_id, descricao=dados.descricao,
        sessao_id=dados.sessao_id, consentimento=dados.consentimento)
    extras = {k: v for k, v in {"responsavel_id": responsavel_id, "valor_estimado": dados.valor_estimado}.items() if v is not None}
    if extras: atualizar(conn, "leads", lead_id, extras)
    registrar(conn, sessao, acao="criar_lead", entidade="lead", entidade_id=lead_id,
              depois={"responsavel_id": responsavel_id, "origem_id": dados.origem_id, "motivo_id": dados.motivo_id,
                      "valor_estimado": dados.valor_estimado})
    return {"id": lead_id}


@router.get("/{lead_id}", summary="Detalhe completo do lead")
def detalhe(lead_id: int, sessao: Sessao = Depends(exigir_uma_das("leads:read_all", "leads:read_assigned")),
            conn: Connection = Depends(get_conn)):
    lead = uma(conn.execute(text(f"""SELECT {LEAD_COLUNAS}, l.descricao, l.motivo_perda, l.consentimento_lgpd,
                        l.consentimento_em, l.sessao_id {LEAD_FROM} WHERE l.id = :id"""), {"id": lead_id}))
    if not lead: raise HTTPException(404, "Lead não encontrado.")
    exigir_acesso_lead(sessao, lead["responsavel_id"])
    p = {"id": lead_id}
    lead["arquivos"] = todas(conn.execute(text("SELECT id, nome_original, extensao, mime_type, tamanho_bytes, enviado_em FROM arquivos WHERE lead_id = :id ORDER BY id"), p))
    lead["historico"] = todas(conn.execute(text("""SELECT h.id, ea.nome AS etapa_anterior, en.nome AS etapa_nova, u.nome AS usuario, h.alterado_em
           FROM lead_historico h LEFT JOIN etapas_funil ea ON ea.id = h.etapa_anterior JOIN etapas_funil en ON en.id = h.etapa_nova
           LEFT JOIN usuarios u ON u.id = h.usuario_id WHERE h.lead_id = :id ORDER BY h.alterado_em, h.id"""), p))
    lead["interacoes"] = todas(conn.execute(text("""SELECT i.id, i.tipo, i.direcao, i.resumo, i.proximo_contato_em, i.ocorrido_em, u.nome AS usuario
           FROM interacoes i LEFT JOIN usuarios u ON u.id = i.usuario_id WHERE i.lead_id = :id ORDER BY i.ocorrido_em DESC, i.id DESC"""), p))
    lead["origem_trafego"] = None
    if lead["sessao_id"]:
        lead["origem_trafego"] = uma(conn.execute(text("""SELECT utm_source, utm_medium, utm_campaign, utm_term, utm_content,
                      referrer, pagina_entrada, dispositivo, iniciada_em FROM sessoes WHERE id = :s"""), {"s": lead["sessao_id"]}))
    return lead


@router.patch("/{lead_id}", summary="Atualizar dados do lead (parcial)")
def atualizar_lead(lead_id: int, dados: LeadAtualizar,
                   sessao: Sessao = Depends(exigir_uma_das("leads:update_all", "leads:update_assigned")),
                   conn: Connection = Depends(get_conn)):
    atual = _lead_acessivel(conn, lead_id, sessao, bloquear=True)
    campos = dados.model_dump(exclude_unset=True)
    justificativa = campos.pop("justificativa_transferencia", None)
    for obrigatorio in ("motivo_id", "origem_id"):
        if obrigatorio in campos and campos[obrigatorio] is None: raise HTTPException(422, f"{obrigatorio} não pode ser nulo.")
    if "responsavel_id" in campos and campos["responsavel_id"] != atual["responsavel_id"]:
        if sessao.papel not in {"admin", "coordenador"}:
            raise HTTPException(403, "Somente administrador ou coordenador pode transferir a responsabilidade.")
        if atual["responsavel_id"] is not None and not (justificativa or "").strip():
            raise HTTPException(422, "Informe a justificativa da transferência do responsável.")
    elif "responsavel_id" in campos and sessao.papel == "atendente":
        campos.pop("responsavel_id")
    validar_referencias(conn, motivo_id=campos.get("motivo_id"), origem_id=campos.get("origem_id"), responsavel_id=campos.get("responsavel_id"))
    antes = {k: atual.get(k) for k in campos}
    nome_responsavel_anterior = None
    if "responsavel_id" in campos and atual.get("responsavel_id") is not None:
        nome_responsavel_anterior = conn.execute(text("SELECT nome FROM usuarios WHERE id = :i"), {"i": atual["responsavel_id"]}).scalar_one_or_none()
    atualizar(conn, "leads", lead_id, campos)
    depois = uma(conn.execute(text("SELECT responsavel_id, motivo_id, origem_id, valor_estimado, valor_fechado, motivo_perda, descricao FROM leads WHERE id = :i"), {"i": lead_id}))
    if campos:
        valores_antes = {k: atual.get(k) for k in campos}
        valores_depois = {k: depois.get(k) for k in campos}
        # A descrição pode conter dados pessoais; registra-se alteração e tamanho, não o texto bruto.
        if "descricao" in campos:
            valores_antes["descricao"] = {"conteudo_redigido": True, "caracteres": len(atual.get("descricao") or "")}
            valores_depois["descricao"] = {"conteudo_redigido": True, "caracteres": len(depois.get("descricao") or "")}
        if "responsavel_id" in campos:
            novo_nome = None
            if depois.get("responsavel_id") is not None:
                novo_nome = conn.execute(text("SELECT nome FROM usuarios WHERE id = :i"), {"i": depois["responsavel_id"]}).scalar_one_or_none()
            valores_antes["responsavel"] = nome_responsavel_anterior
            valores_depois["responsavel"] = novo_nome
        registrar(conn, sessao, acao="transferir_responsavel" if "responsavel_id" in campos else "atualizar_lead",
                  entidade="lead", entidade_id=lead_id, antes=valores_antes, depois=valores_depois,
                  justificativa=justificativa)
    return lead_resumo(conn, lead_id)


@router.post("/{lead_id}/etapa", summary="Mover lead de etapa no funil")
def mover_etapa(lead_id: int, dados: MoverEtapa,
                sessao: Sessao = Depends(exigir_uma_das("leads:move_all", "leads:move_assigned")),
                usuario_id: int | None = Depends(usuario_atual), conn: Connection = Depends(get_conn)):
    lead = _lead_acessivel(conn, lead_id, sessao, bloquear=True)
    etapa = uma(conn.execute(text("SELECT id, nome, tipo FROM etapas_funil WHERE id = :i"), {"i": dados.etapa_id}))
    if not etapa: raise HTTPException(422, "etapa_id inexistente.")
    if etapa["tipo"] == "perdido" and not (dados.motivo_perda or lead["motivo_perda"]): raise HTTPException(422, "Informe motivo_perda ao marcar o lead como perdido.")
    if etapa["tipo"] == "ganho" and dados.valor_fechado is None and lead["valor_fechado"] is None: raise HTTPException(422, "Informe valor_fechado ao marcar o lead como ganho.")
    etapa_anterior = uma(conn.execute(text("SELECT nome FROM etapas_funil WHERE id = :i"), {"i": lead["etapa_id"]}))
    definir_usuario(conn, usuario_id)
    conn.execute(text("""UPDATE leads SET etapa_id = :etapa, valor_fechado = COALESCE(:vf, valor_fechado),
                       motivo_perda = COALESCE(:mp, motivo_perda) WHERE id = :id"""),
        {"etapa": dados.etapa_id, "vf": dados.valor_fechado, "mp": dados.motivo_perda, "id": lead_id})
    registrar(conn, sessao, acao="mover_etapa", entidade="lead", entidade_id=lead_id,
              antes={"etapa_id": lead["etapa_id"], "etapa": etapa_anterior["nome"] if etapa_anterior else None},
              depois={"etapa_id": dados.etapa_id, "etapa": etapa["nome"], "valor_fechado": dados.valor_fechado,
                      "motivo_perda": dados.motivo_perda}, justificativa=dados.justificativa)
    return lead_resumo(conn, lead_id)


@router.delete("/{lead_id}", status_code=204, summary="Excluir lead (e seus arquivos, interações e histórico)")
def excluir(lead_id: int, tarefas: BackgroundTasks, sessao: Sessao = Depends(exigir_permissao("leads:delete")),
            conn: Connection = Depends(get_conn)):
    lead = uma(conn.execute(text("SELECT id, contato_id, responsavel_id, etapa_id FROM leads WHERE id = :id"), {"id": lead_id}))
    if not lead: raise HTTPException(404, "Lead não encontrado.")
    caminhos = [r["caminho"] for r in todas(conn.execute(text("SELECT caminho FROM arquivos WHERE lead_id = :id"), {"id": lead_id}))]
    registrar(conn, sessao, acao="excluir_lead", entidade="lead", entidade_id=lead_id, antes=lead,
              justificativa="Exclusão solicitada por usuário autorizado; arquivos e históricos vinculados serão removidos.")
    conn.execute(text("DELETE FROM leads WHERE id = :id"), {"id": lead_id})
    tarefas.add_task(remover, caminhos)
    return Response(status_code=204)
