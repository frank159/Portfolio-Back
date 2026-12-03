import logging

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, OperationalError

from .config import get_settings
from .db import engine
from .protecao import ProtecaoMiddleware
from .routers import (arquivos, auditoria, auth, cadastros, contatos, interacoes, investimentos, leads, public,
                      relatorios)

log = logging.getLogger("crm")
settings = get_settings()

DESCRICAO = """
API do CRM de captação e rastreio de leads (banco `crm_leads`).

* **/public/** — usado pelo site: sessões/UTM, eventos e envio do formulário (sem login, com limite por IP e captcha).
* **/auth/login** — login individual: devolve um JWT.
* **Demais rotas** — painel do CRM; exigem `Authorization: Bearer <token>`.
  A chave legada `X-API-Key` não concede permissões RBAC; o painel deve usar JWT individual.
"""

app = FastAPI(
    title="CRM Leads API",
    version="1.0.0",
    description=DESCRICAO,
    openapi_tags=[
        {"name": "Autenticação", "description": "Login individual (JWT), convites, ativação, recuperação e troca de senha."},
        {"name": "Auditoria", "description": "Trilha rastreável de alterações e operações sensíveis."},
        {"name": "Público (site / formulário)", "description": "Chamado pelo site dos visitantes."},
        {"name": "Leads", "description": "Listagem, funil/kanban, detalhe, mudança de etapa."},
        {"name": "Contatos", "description": "A pessoa (um e-mail = um contato; vários leads)."},
        {"name": "Interações e agenda", "description": "Histórico de atendimento e follow-ups."},
        {"name": "Arquivos", "description": "Anexos enviados no formulário ou pelo painel."},
        {"name": "Relatórios", "description": "KPIs e views de métricas."},
        {"name": "Investimentos (mídia)", "description": "Base do CPL e do CAC."},
        {"name": "Cadastros de apoio", "description": "Motivos, origens, etapas e usuários."},
    ],
)

# Ordem importa: o último middleware adicionado é o mais externo. O CORS fica por fora para que
# as respostas 429/413 da proteção também levem os cabeçalhos CORS (senão o navegador mostra erro de CORS).
app.add_middleware(ProtecaoMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.origens_cors,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(IntegrityError)
async def _integridade(request: Request, exc: IntegrityError):
    log.warning("IntegrityError em %s: %s", request.url.path, exc.orig)
    return JSONResponse(
        status_code=409,
        content={"detail": "Conflito: registro duplicado ou referência inexistente/em uso."},
    )


@app.exception_handler(OperationalError)
async def _banco_indisponivel(request: Request, exc: OperationalError):
    log.error("Erro de banco em %s: %s", request.url.path, exc.orig)
    return JSONResponse(status_code=503, content={"detail": "Banco de dados indisponível no momento."})


for r in (auth.router, public.router, leads.router, contatos.router, interacoes.router, arquivos.router, auditoria.router,
          relatorios.router, investimentos.router, cadastros.motivos, cadastros.origens,
          cadastros.etapas, cadastros.usuarios):
    app.include_router(r)


@app.get("/saude", tags=["Sistema"], summary="Health check (verifica o banco)")
def saude():
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))
    return {"status": "ok"}
