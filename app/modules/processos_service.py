import hashlib
import sqlite3
from app.core.config import settings


def _get_db_path() -> str:
    url = (settings.DATABASE_URL or "geooliveira.db").strip()
    if url.startswith("sqlite+aiosqlite:///"):
        return url.replace("sqlite+aiosqlite:///", "", 1)
    if url.startswith("sqlite:///"):
        return url.replace("sqlite:///", "", 1)
    return url


def _hash_senha(senha: str) -> str:
    return hashlib.sha256(senha.encode("utf-8")).hexdigest()


async def consultar_acompanhamento_cliente(case_code: str, password: str) -> dict:
    cod = (case_code or "").strip()
    pwd = (password or "").strip()
    if not cod or not pwd:
        return {"sucesso": False, "erro": "Informe o código do atendimento e a senha."}

    db_path = _get_db_path()
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()

    cur.execute("SELECT * FROM client_cases WHERE LOWER(TRIM(case_code)) = LOWER(?)", (cod,))
    caso = cur.fetchone()
    if not caso:
        conn.close()
        return {"sucesso": False, "erro": "Código do atendimento ou senha inválidos. Verifique com o engenheiro responsável."}

    caso_dict = dict(caso)
    hash_salvo = (caso_dict.get("password_hash") or "").strip()
    pwd_hash = _hash_senha(pwd)

    senha_valida = (pwd == hash_salvo) or (pwd_hash == hash_salvo)
    if not senha_valida:
        conn.close()
        return {"sucesso": False, "erro": "Código do atendimento ou senha inválidos. Verifique com o engenheiro responsável."}

    cur.execute("SELECT * FROM case_files WHERE LOWER(TRIM(case_code)) = LOWER(?) ORDER BY id DESC", (caso_dict["case_code"],))
    arquivos = [dict(r) for r in cur.fetchall()]

    detalhes = {}
    try:
        cur.execute("SELECT * FROM contract_details WHERE LOWER(TRIM(case_code)) = LOWER(?)", (caso_dict["case_code"],))
        det_row = cur.fetchone()
        if det_row:
            detalhes = dict(det_row)
    except Exception:
        detalhes = {}

    conn.close()

    if detalhes.get("contract_pdf_url"):
        pdf_url = detalhes["contract_pdf_url"]
        if not any(a.get("file_url") == pdf_url for a in arquivos):
            arquivos.insert(0, {
                "id": 0,
                "case_code": caso_dict["case_code"],
                "file_title": f"Contrato de Prestação de Serviços ({caso_dict['case_code']}) - PDF",
                "file_url": pdf_url,
                "stage_label": "Contrato",
            })

    caso_dict.pop("password_hash", None)
    caso_dict.update({k: v for k, v in detalhes.items() if k not in ("case_code", "updated_at")})

    return {
        "sucesso": True,
        "ok": True,
        "case": caso_dict,
        "files": arquivos,
        "caso": caso_dict,
        "arquivos": arquivos,
    }
