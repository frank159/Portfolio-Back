"""Hash de senha com scrypt (biblioteca padrão do Python, sem dependência extra).

Formato guardado em `usuarios.senha_hash`:
    scrypt$<log2 N>$<r>$<p>$<salt base64>$<hash base64>
Os parâmetros vão junto do hash, então dá para endurecê-los no futuro sem quebrar senhas antigas
(`precisa_rehash` avisa, e o login regrava o hash com os parâmetros novos).
"""
import base64
import hashlib
import hmac
import os

# Perfil recomendado pela OWASP para scrypt: N=2^15, r=8, p=3 (~32 MiB de memória por hash).
LOG2_N = 15
R = 8
P = 3
TAM_HASH = 32
TAM_SALT = 16
SENHA_MIN = 10
SENHA_MAX = 128

_DUMMY: str | None = None


def _derivar(senha: str, salt: bytes, log2n: int, r: int, p: int) -> bytes:
    n = 2 ** log2n
    return hashlib.scrypt(
        senha.encode("utf-8"), salt=salt, n=n, r=r, p=p, dklen=TAM_HASH,
        maxmem=128 * n * r + 16 * 1024 * 1024,
    )


def gerar_hash(senha: str) -> str:
    salt = os.urandom(TAM_SALT)
    h = _derivar(senha, salt, LOG2_N, R, P)
    b64 = lambda b: base64.b64encode(b).decode("ascii")
    return f"scrypt${LOG2_N}${R}${P}${b64(salt)}${b64(h)}"


def _ler(hash_guardado: str) -> tuple[int, int, int, bytes, bytes]:
    tipo, log2n, r, p, salt, h = hash_guardado.split("$")
    if tipo != "scrypt":
        raise ValueError("algoritmo desconhecido")
    return int(log2n), int(r), int(p), base64.b64decode(salt), base64.b64decode(h)


def verificar(senha: str, hash_guardado: str | None) -> bool:
    """Compara em tempo constante. Sem hash (usuário inexistente ou sem senha), gasta o mesmo
    tempo contra um hash falso, para o tempo de resposta não revelar quais e-mails existem."""
    global _DUMMY
    if not hash_guardado:
        if _DUMMY is None:
            _DUMMY = gerar_hash("senha-falsa-para-igualar-o-tempo")
        verificar(senha, _DUMMY)
        return False
    try:
        log2n, r, p, salt, esperado = _ler(hash_guardado)
        obtido = _derivar(senha, salt, log2n, r, p)
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(obtido, esperado)


def precisa_rehash(hash_guardado: str) -> bool:
    try:
        log2n, r, p, _, _ = _ler(hash_guardado)
    except (ValueError, TypeError):
        return True
    return (log2n, r, p) != (LOG2_N, R, P)


def validar_nova_senha(senha: str) -> str | None:
    """Devolve a mensagem de erro, ou None se a senha serve."""
    if len(senha) < SENHA_MIN:
        return f"A senha precisa ter pelo menos {SENHA_MIN} caracteres."
    if len(senha) > SENHA_MAX:
        return f"A senha pode ter no máximo {SENHA_MAX} caracteres."
    if senha.strip() != senha:
        return "A senha não pode começar nem terminar com espaço."
    if len(set(senha)) < 4:
        return "Use uma senha menos repetitiva."
    return None
