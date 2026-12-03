"""Upload de arquivos: o conteúdo vai para o disco, os metadados para a tabela `arquivos`."""
import os
import uuid
from datetime import datetime
from pathlib import Path

from fastapi import HTTPException, UploadFile
from sqlalchemy import text
from sqlalchemy.engine import Connection

from .config import get_settings

# Mesma lista do CHECK chk_extensao da tabela
EXTENSOES = {"pdf", "doc", "docx", "txt", "jpg", "jpeg", "png", "tif", "psd", "ai", "cdr"}


def _base() -> Path:
    return Path(get_settings().upload_dir).resolve()


def caminho_absoluto(relativo: str) -> Path:
    alvo = (_base() / relativo).resolve()
    if not alvo.is_relative_to(_base()):  # proteção contra path traversal
        raise HTTPException(400, "Caminho de arquivo inválido.")
    return alvo


def _extensao(nome: str) -> str:
    ext = Path(nome).suffix.lower().lstrip(".")
    if ext not in EXTENSOES:
        raise HTTPException(
            415, f"Extensão não permitida. Aceitas: {', '.join(sorted(EXTENSOES))}."
        )
    return ext


def _conteudo_compativel(ext: str, cabecalho: bytes) -> bool:
    """Valida assinatura básica do arquivo; não substitui antivírus/sandbox."""
    if ext == "pdf": return cabecalho.startswith(b"%PDF-")
    if ext in {"jpg", "jpeg"}: return cabecalho.startswith(b"\xff\xd8\xff")
    if ext == "png": return cabecalho.startswith(b"\x89PNG\r\n\x1a\n")
    if ext == "tif": return cabecalho.startswith((b"II*\x00", b"MM\x00*", b"II+\x00", b"MM\x00+"))
    if ext == "psd": return cabecalho.startswith(b"8BPS")
    if ext == "doc": return cabecalho.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1")
    if ext == "docx": return cabecalho.startswith(b"PK\x03\x04")
    if ext == "ai": return cabecalho.startswith((b"%PDF-", b"%!PS-Adobe"))
    if ext == "cdr": return len(cabecalho) >= 12 and cabecalho.startswith(b"RIFF") and cabecalho[8:12] == b"CDR"
    if ext == "txt": return b"\x00" not in cabecalho
    return False


def validar_conteudo_upload(up: UploadFile, ext: str | None = None) -> None:
    ext = ext or _extensao(up.filename or "")
    posicao = up.file.tell()
    cabecalho = up.file.read(16)
    up.file.seek(posicao)
    if not _conteudo_compativel(ext, cabecalho):
        raise HTTPException(415, f"O conteúdo não corresponde a um arquivo .{ext} válido.")


def salvar_upload(up: UploadFile) -> dict:
    s = get_settings()
    ext = _extensao(up.filename or "")
    validar_conteudo_upload(up, ext)
    pasta = _base() / datetime.now().strftime("%Y/%m")
    pasta.mkdir(parents=True, exist_ok=True)
    destino = pasta / f"{uuid.uuid4().hex}.{ext}"
    total = 0
    try:
        with open(destino, "wb") as f:
            while bloco := up.file.read(1024 * 1024):
                total += len(bloco)
                if total > s.max_upload_bytes:
                    raise HTTPException(
                        413, f"Arquivo acima do limite de {s.max_upload_bytes // 1024 // 1024} MB."
                    )
                f.write(bloco)
    except BaseException:
        destino.unlink(missing_ok=True)
        raise
    if total == 0:
        destino.unlink(missing_ok=True)
        raise HTTPException(422, "Arquivo vazio.")
    return {
        "nome_original": os.path.basename(up.filename)[:255],
        "caminho": destino.relative_to(_base()).as_posix(),
        "extensao": ext,
        "mime_type": (up.content_type or None),
        "tamanho_bytes": total,
    }


def salvar_varios(uploads: list[UploadFile], ja_existentes: int = 0) -> list[dict]:
    """Valida tudo antes de gravar; se um falhar, apaga os que já tinham sido gravados."""
    uploads = [u for u in uploads if u and u.filename]
    limite = get_settings().max_arquivos_por_lead
    if ja_existentes + len(uploads) > limite:
        raise HTTPException(422, f"Máximo de {limite} arquivos por lead.")
    for u in uploads:
        validar_conteudo_upload(u)
    salvos: list[dict] = []
    try:
        for u in uploads:
            salvos.append(salvar_upload(u))
    except BaseException:
        remover([a["caminho"] for a in salvos])
        raise
    return salvos


def registrar_arquivos(conn: Connection, lead_id: int, salvos: list[dict]) -> None:
    for a in salvos:
        conn.execute(
            text(
                """INSERT INTO arquivos (lead_id, nome_original, caminho, extensao, mime_type, tamanho_bytes)
                   VALUES (:lead_id, :nome_original, :caminho, :extensao, :mime_type, :tamanho_bytes)"""
            ),
            {**a, "lead_id": lead_id},
        )


def remover(caminhos: list[str]) -> None:
    """Apaga arquivos do disco (usado em rollback manual e em DELETEs, após o commit)."""
    for c in caminhos:
        try:
            caminho_absoluto(c).unlink(missing_ok=True)
        except (HTTPException, OSError):
            pass
