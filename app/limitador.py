"""Limite de requisições por janela deslizante, em memória, e descoberta do IP do cliente.

Limite desta versão: cada processo do servidor tem a sua própria contagem. Com vários workers
(uvicorn --workers N) o limite efetivo vira N vezes maior. Para produção com muitos processos,
repita o limite no proxy (nginx `limit_req`, Cloudflare) ou troque este módulo por Redis.
"""
import math
import threading
import time
from collections import deque


class LimitadorJanela:
    def __init__(self, max_chaves: int = 50_000, relogio=time.monotonic):
        self._acessos: dict[str, deque[float]] = {}
        self._expira: dict[str, float] = {}
        self._lock = threading.Lock()
        self._max = max_chaves
        self._relogio = relogio

    def permitir(self, chave: str, limite: int, janela_s: int) -> tuple[bool, int]:
        """Registra uma tentativa. Devolve (permitido, segundos_para_tentar_de_novo)."""
        agora = self._relogio()
        with self._lock:
            fila = self._acessos.setdefault(chave, deque())
            while fila and fila[0] <= agora - janela_s:
                fila.popleft()
            if len(fila) >= limite:
                return False, max(1, math.ceil(fila[0] + janela_s - agora))
            fila.append(agora)
            self._expira[chave] = agora + janela_s
            if len(self._acessos) > self._max:
                self._limpar(agora)
            return True, 0

    def _limpar(self, agora: float) -> None:
        for chave in [k for k, t in self._expira.items() if t <= agora]:
            self._acessos.pop(chave, None)
            self._expira.pop(chave, None)

    def zerar(self) -> None:
        with self._lock:
            self._acessos.clear()
            self._expira.clear()


def ip_cliente(host_socket: str | None, x_forwarded_for: str | None, saltos: int) -> str:
    """IP do visitante.

    `saltos` = quantos proxies de confiança existem na frente da API (0 = nenhum, usa o IP da
    conexão). Cada proxy acrescenta o IP que viu ao FIM de X-Forwarded-For; por isso contamos a
    partir do fim: o começo da lista é escrito pelo cliente e pode ser forjado.
    """
    if saltos > 0 and x_forwarded_for:
        partes = [p.strip() for p in x_forwarded_for.split(",") if p.strip()]
        if len(partes) >= saltos:
            return partes[-saltos]
    return host_socket or "desconhecido"


limitador = LimitadorJanela()
