"""Endpoints chamados pelo site (sem login). Opcionalmente protegidos por X-Public-Key.

Proteção contra spam: limite por IP, tamanho do corpo e captcha ficam em app/protecao.py
(middleware). Aqui ficam o campo isca (honeypot) e o limite por e-mail.
"""
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import EmailStr
from sqlalchemy import text
from sqlalchemy.engine import Connection

from ..config import get_settings
from ..auditoria import registrar
from ..db import get_conn
from ..files import registrar_arquivos, remover, salvar_varios
from ..schemas import EventoIn, SessaoIn
from ..security import exigir_chave_publica
from ..services import registrar_lead, validar_referencias
from ..utils import limpar_telefone, todas

router = APIRouter(
    prefix="/public",
    tags=["Público (site / formulário)"],
    dependencies=[Depends(exigir_chave_publica)],
)


@router.get("/opcoes", summary="Opções dos selects do formulário")
def opcoes(conn: Connection = Depends(get_conn)):
    return {
        "motivos": todas(conn.execute(text("SELECT id, nome FROM motivos_contato WHERE ativo = TRUE ORDER BY nome"))),
        "origens": todas(conn.execute(text("SELECT id, nome FROM origens WHERE ativo = TRUE ORDER BY nome"))),
    }


@router.post("/sessoes", status_code=201, summary="Iniciar sessão de visitante (UTM, referrer, dispositivo)")
def criar_sessao(dados: SessaoIn, conn: Connection = Depends(get_conn)):
    res = conn.execute(
        text(
            """INSERT INTO sessoes (visitante_uuid, utm_source, utm_medium, utm_campaign, utm_term,
                                    utm_content, referrer, pagina_entrada, dispositivo)
               VALUES (:visitante_uuid, :utm_source, :utm_medium, :utm_campaign, :utm_term,
                       :utm_content, :referrer, :pagina_entrada, :dispositivo)"""
        ),
        dados.model_dump(mode="json"),
    )
    return {"sessao_id": res.lastrowid}


@router.post("/eventos", status_code=201, summary="Registrar evento da sessão")
def registrar_evento(dados: EventoIn, conn: Connection = Depends(get_conn)):
    if not conn.execute(text("SELECT 1 FROM sessoes WHERE id = :i"), {"i": dados.sessao_id}).first():
        raise HTTPException(404, "Sessão não encontrada.")
    res = conn.execute(
        text("INSERT INTO eventos (sessao_id, tipo, pagina) VALUES (:sessao_id, :tipo, :pagina)"),
        dados.model_dump(),
    )
    return {"evento_id": res.lastrowid}


def _leads_recentes(conn: Connection, email: str) -> int:
    return conn.execute(
        text(
            """SELECT COUNT(*) FROM leads l JOIN contatos c ON c.id = l.contato_id
               WHERE c.email = :e AND l.criado_em > NOW() - INTERVAL 1 HOUR"""
        ),
        {"e": email.lower()},
    ).scalar_one()


@router.post("/leads", status_code=201, summary="Enviar formulário de contato (multipart/form-data)")
def enviar_formulario(
    nome_completo: str = Form(..., min_length=2, max_length=150),
    email: EmailStr = Form(...),
    telefone: str = Form(..., max_length=30),
    motivo_id: int = Form(..., gt=0),
    origem_id: int = Form(..., gt=0),
    descricao: str | None = Form(None, max_length=10000),
    consentimento: bool = Form(False),
    sessao_id: int | None = Form(None, gt=0),
    # Campo isca: fica escondido no site (CSS, tabindex=-1, autocomplete=off). Gente não preenche; robô sim.
    website: str = Form("", max_length=200),
    arquivos: list[UploadFile] = File(default=[]),
    conn: Connection = Depends(get_conn),
):
    if website.strip():
        # Responde como se tivesse dado certo, para o robô não perceber que foi barrado.
        return {"lead_id": None, "mensagem": "Recebemos sua mensagem. Entraremos em contato em breve."}
    if get_settings().exigir_consentimento and not consentimento:
        raise HTTPException(422, "É necessário aceitar o termo de consentimento (LGPD).")
    try:
        telefone = limpar_telefone(telefone)
    except ValueError as e:
        raise HTTPException(422, str(e))
    validar_referencias(conn, motivo_id=motivo_id, origem_id=origem_id, sessao_id=sessao_id)
    if _leads_recentes(conn, email) >= get_settings().max_leads_por_email_hora:
        raise HTTPException(429, "Você já enviou várias mensagens há pouco. Aguarde um pouco antes de enviar outra.")

    salvos = salvar_varios(arquivos)  # valida extensão/tamanho e grava no disco antes do lead
    try:
        lead_id = registrar_lead(
            conn, nome=nome_completo, email=email, telefone=telefone, motivo_id=motivo_id,
            origem_id=origem_id, descricao=descricao, sessao_id=sessao_id, consentimento=consentimento,
        )
        registrar_arquivos(conn, lead_id, salvos)
        registrar(conn, None, acao="captacao_publica", entidade="lead", entidade_id=lead_id,
                  depois={"origem_id": origem_id, "motivo_id": motivo_id, "sessao_id": sessao_id,
                          "arquivos": len(salvos)})
    except BaseException:
        remover([a["caminho"] for a in salvos])
        raise
    return {"lead_id": lead_id, "mensagem": "Recebemos sua mensagem. Entraremos em contato em breve."}
