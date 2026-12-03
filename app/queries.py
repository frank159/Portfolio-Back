"""Trechos de SQL reaproveitados pelos endpoints de leads."""
from sqlalchemy import text
from sqlalchemy.engine import Connection

from .utils import uma

LEAD_COLUNAS = """
  l.id, l.criado_em,
  c.id AS contato_id, c.nome_completo, c.email, c.telefone,
  m.nome AS motivo, o.nome AS origem,
  e.id AS etapa_id, e.nome AS etapa, e.tipo AS etapa_tipo,
  u.id AS responsavel_id, u.nome AS responsavel,
  l.valor_estimado, l.valor_fechado, l.primeira_resposta_em, l.fechado_em
"""

LEAD_FROM = """
  FROM leads l
  JOIN contatos c        ON c.id = l.contato_id
  JOIN etapas_funil e    ON e.id = l.etapa_id
  JOIN motivos_contato m ON m.id = l.motivo_id
  JOIN origens o         ON o.id = l.origem_id
  LEFT JOIN usuarios u   ON u.id = l.responsavel_id
"""


def lead_resumo(conn: Connection, lead_id: int) -> dict | None:
    return uma(conn.execute(text(f"SELECT {LEAD_COLUNAS} {LEAD_FROM} WHERE l.id = :id"), {"id": lead_id}))
