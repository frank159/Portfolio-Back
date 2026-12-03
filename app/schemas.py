"""Modelos de entrada (validação) da API."""
from datetime import date, datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, EmailStr, Field, field_validator

from .utils import limpar_telefone

Dinheiro = Decimal  # DECIMAL(12,2)


# ---------- Público ----------
class SessaoIn(BaseModel):
    visitante_uuid: UUID = Field(description="UUID gravado em cookie próprio do site")
    utm_source: str | None = Field(None, max_length=100)
    utm_medium: str | None = Field(None, max_length=100)
    utm_campaign: str | None = Field(None, max_length=150)
    utm_term: str | None = Field(None, max_length=150)
    utm_content: str | None = Field(None, max_length=150)
    referrer: str | None = Field(None, max_length=2048)
    pagina_entrada: str | None = Field(None, max_length=2048)
    dispositivo: Literal["desktop", "mobile", "tablet", "outro"] = "outro"


class EventoIn(BaseModel):
    sessao_id: int = Field(gt=0)
    # 'formulario_envio' não é aceito aqui: ele é gravado pela procedure ao enviar o formulário
    tipo: Literal["pagina_vista", "formulario_inicio", "formulario_erro", "clique"]
    pagina: str | None = Field(None, max_length=2048)


# ---------- Leads ----------
class LeadCriar(BaseModel):
    """Cadastro manual de lead pelo painel (mesmo caminho do formulário, via procedure)."""
    nome_completo: str = Field(min_length=2, max_length=150)
    email: EmailStr
    telefone: str = Field(max_length=30)
    motivo_id: int = Field(gt=0)
    origem_id: int = Field(gt=0)
    descricao: str | None = Field(None, max_length=10000)
    sessao_id: int | None = Field(None, gt=0)
    consentimento: bool = False
    responsavel_id: int | None = Field(None, gt=0)
    valor_estimado: Dinheiro | None = Field(None, ge=0, max_digits=12, decimal_places=2)

    @field_validator("nome_completo")
    @classmethod
    def _nome(cls, v: str) -> str:
        return v.strip()

    @field_validator("telefone")
    @classmethod
    def _tel(cls, v: str) -> str:
        return limpar_telefone(v)


class LeadAtualizar(BaseModel):
    """Só os campos enviados são alterados. Envie `null` em responsavel_id para desatribuir."""
    descricao: str | None = Field(None, max_length=10000)
    motivo_id: int | None = Field(None, gt=0)
    origem_id: int | None = Field(None, gt=0)
    responsavel_id: int | None = Field(None, gt=0)
    valor_estimado: Dinheiro | None = Field(None, ge=0, max_digits=12, decimal_places=2)
    valor_fechado: Dinheiro | None = Field(None, ge=0, max_digits=12, decimal_places=2)
    motivo_perda: str | None = Field(None, max_length=255)
    justificativa_transferencia: str | None = Field(None, max_length=500)


class MoverEtapa(BaseModel):
    etapa_id: int = Field(gt=0)
    valor_fechado: Dinheiro | None = Field(None, ge=0, max_digits=12, decimal_places=2)
    motivo_perda: str | None = Field(None, max_length=255)
    justificativa: str | None = Field(None, max_length=500)


# ---------- Contatos ----------
class ContatoAtualizar(BaseModel):
    nome_completo: str | None = Field(None, min_length=2, max_length=150)
    email: EmailStr | None = None
    telefone: str | None = Field(None, max_length=30)

    @field_validator("email")
    @classmethod
    def _email(cls, v):
        return v.lower() if v else v

    @field_validator("telefone")
    @classmethod
    def _tel(cls, v):
        return limpar_telefone(v) if v else v


# ---------- Interações ----------
class InteracaoIn(BaseModel):
    tipo: Literal["email", "telefone", "whatsapp", "reuniao", "nota"]
    direcao: Literal["entrada", "saida"] = "saida"
    resumo: str = Field(min_length=1, max_length=10000)
    proximo_contato_em: datetime | None = Field(None, description="Agenda o próximo follow-up")
    ocorrido_em: datetime | None = Field(None, description="Somente administrador pode registrar data retroativa, com justificativa")
    justificativa_ocorrido_em: str | None = Field(None, max_length=500)


# ---------- Cadastros de apoio ----------
class CadastroIn(BaseModel):
    nome: str = Field(min_length=1, max_length=80)
    ativo: bool = True


class CadastroAtualizar(BaseModel):
    nome: str | None = Field(None, min_length=1, max_length=80)
    ativo: bool | None = None


class UsuarioIn(BaseModel):
    nome: str = Field(min_length=2, max_length=150)
    email: EmailStr
    papel: Literal["admin", "coordenador", "marketing", "atendente"] = "atendente"
    ativo: bool = True


class UsuarioAtualizar(BaseModel):
    nome: str | None = Field(None, min_length=2, max_length=150)
    email: EmailStr | None = None
    papel: Literal["admin", "coordenador", "marketing", "atendente"] | None = None
    ativo: bool | None = None


# ---------- Investimentos ----------
class InvestimentoIn(BaseModel):
    origem_id: int = Field(gt=0)
    mes: date = Field(description="Qualquer dia do mês; é gravado como dia 1")
    valor: Dinheiro = Field(ge=0, max_digits=12, decimal_places=2)

    @field_validator("mes")
    @classmethod
    def _primeiro_dia(cls, v: date) -> date:
        return v.replace(day=1)
