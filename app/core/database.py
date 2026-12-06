import hashlib
import secrets
import time
import aiosqlite
from app.core.config import settings

def hash_password(password: str) -> str:
    return hashlib.sha256(password.encode("utf-8")).hexdigest()

async def init_db():
    async with aiosqlite.connect(settings.DATABASE_URL) as db:
        await db.execute('''
            CREATE TABLE IF NOT EXISTS admin_security (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                password_hash TEXT NOT NULL,
                session_secret TEXT NOT NULL,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        await db.execute('''
            CREATE TABLE IF NOT EXISTS login_attempts (
                ip TEXT PRIMARY KEY,
                failed_count INTEGER DEFAULT 0,
                blocked_until REAL DEFAULT 0
            )
        ''')
        await db.execute('''
            CREATE TABLE IF NOT EXISTS chat_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT NOT NULL,
                sender_name TEXT NOT NULL,
                sender_role TEXT NOT NULL,
                message TEXT,
                file_name TEXT,
                file_drive_url TEXT,
                edited INTEGER DEFAULT 0,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        cursor = await db.execute("PRAGMA table_info(chat_messages)")
        cols = [row[1] for row in await cursor.fetchall()]
        if "edited" not in cols:
            await db.execute("ALTER TABLE chat_messages ADD COLUMN edited INTEGER DEFAULT 0")

        await db.execute('''
            CREATE TABLE IF NOT EXISTS client_cases (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                case_code TEXT UNIQUE NOT NULL,
                client_name TEXT NOT NULL,
                password_hash TEXT NOT NULL,
                service_title TEXT NOT NULL,
                current_stage TEXT NOT NULL,
                progress_pct INTEGER DEFAULT 0,
                summary_notes TEXT DEFAULT '',
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        await db.execute('''
            CREATE TABLE IF NOT EXISTS case_files (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                case_code TEXT NOT NULL,
                file_title TEXT NOT NULL,
                file_url TEXT NOT NULL,
                stage_label TEXT DEFAULT '',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        await db.commit()

        cur_admin = await db.execute("SELECT password_hash FROM admin_security WHERE id = 1")
        if not await cur_admin.fetchone():
            await db.execute(
                "INSERT INTO admin_security (id, password_hash, session_secret) VALUES (1, ?, ?)",
                (hash_password(settings.ADMIN_TOKEN), secrets.token_hex(32))
            )
            await db.commit()

        cursor = await db.execute("SELECT COUNT(*) as total FROM client_cases")
        row = await cursor.fetchone()
        if row and row[0] == 0:
            await db.execute(
                '''INSERT INTO client_cases (case_code, client_name, password_hash, service_title, current_stage, progress_pct, summary_notes)
                   VALUES (?, ?, ?, ?, ?, ?, ?)''',
                (
                    "GEO-2026-001",
                    "Cliente Exemplo",
                    hash_password("1234"),
                    "Projeto Completo e Acompanhamento Técnico",
                    "Desenvolvimento de Projetos",
                    55,
                    "Etapa de levantamento concluída. Projetos em elaboração e ajustes preliminares em andamento."
                )
            )
            await db.commit()

async def get_admin_security() -> dict:
    async with aiosqlite.connect(settings.DATABASE_URL) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT password_hash, session_secret FROM admin_security WHERE id = 1")
        row = await cur.fetchone()
        return dict(row)

async def verify_admin_password(password: str) -> bool:
    sec = await get_admin_security()
    return hash_password(password.strip()) == sec["password_hash"]

async def change_admin_password(current_password: str, new_password: str) -> tuple[bool, str]:
    if len(new_password.strip()) < 6:
        return False, "A nova senha deve ter pelo menos 6 caracteres."
    if not await verify_admin_password(current_password):
        return False, "A senha atual digitada está incorreta."
    new_hash = hash_password(new_password.strip())
    new_secret = secrets.token_hex(32)
    async with aiosqlite.connect(settings.DATABASE_URL) as db:
        await db.execute(
            "UPDATE admin_security SET password_hash = ?, session_secret = ?, updated_at = CURRENT_TIMESTAMP WHERE id = 1",
            (new_hash, new_secret)
        )
        await db.commit()
    return True, "Senha do painel alterada com sucesso!"

async def check_ip_blocked(ip: str) -> int:
    now = time.time()
    async with aiosqlite.connect(settings.DATABASE_URL) as db:
        cur = await db.execute("SELECT failed_count, blocked_until FROM login_attempts WHERE ip = ?", (ip,))
        row = await cur.fetchone()
        if not row:
            return 0
        failed_count, blocked_until = row
        if blocked_until and blocked_until > now:
            return int(blocked_until - now)
        if blocked_until and blocked_until <= now:
            await db.execute("DELETE FROM login_attempts WHERE ip = ?", (ip,))
            await db.commit()
        return 0

async def register_failed_login(ip: str) -> tuple[int, int]:
    now = time.time()
    max_attempts = 5
    lock_seconds = 15 * 60
    async with aiosqlite.connect(settings.DATABASE_URL) as db:
        cur = await db.execute("SELECT failed_count FROM login_attempts WHERE ip = ?", (ip,))
        row = await cur.fetchone()
        count = (row[0] if row else 0) + 1
        blocked_until = (now + lock_seconds) if count >= max_attempts else 0
        await db.execute(
            '''INSERT INTO login_attempts (ip, failed_count, blocked_until)
               VALUES (?, ?, ?)
               ON CONFLICT(ip) DO UPDATE SET failed_count = excluded.failed_count, blocked_until = excluded.blocked_until''',
            (ip, count, blocked_until)
        )
        await db.commit()
    remaining = max(0, max_attempts - count)
    return remaining, (lock_seconds if blocked_until else 0)

async def clear_failed_logins(ip: str):
    async with aiosqlite.connect(settings.DATABASE_URL) as db:
        await db.execute("DELETE FROM login_attempts WHERE ip = ?", (ip,))
        await db.commit()

async def upsert_client_case(case_code: str, client_name: str, password: str, service_title: str, current_stage: str, progress_pct: int, summary_notes: str):
    code = case_code.strip().upper()
    pct = max(0, min(100, int(progress_pct)))
    async with aiosqlite.connect(settings.DATABASE_URL) as db:
        cursor = await db.execute("SELECT id, password_hash FROM client_cases WHERE case_code = ?", (code,))
        existing = await cursor.fetchone()
        pw_hash = hash_password(password.strip()) if password.strip() else (existing[1] if existing else hash_password("1234"))

        if existing:
            await db.execute(
                '''UPDATE client_cases
                   SET client_name = ?, password_hash = ?, service_title = ?, current_stage = ?, progress_pct = ?, summary_notes = ?, updated_at = CURRENT_TIMESTAMP
                   WHERE case_code = ?''',
                (client_name.strip(), pw_hash, service_title.strip(), current_stage.strip(), pct, summary_notes.strip(), code)
            )
        else:
            await db.execute(
                '''INSERT INTO client_cases (case_code, client_name, password_hash, service_title, current_stage, progress_pct, summary_notes)
                   VALUES (?, ?, ?, ?, ?, ?, ?)''',
                (code, client_name.strip(), pw_hash, service_title.strip(), current_stage.strip(), pct, summary_notes.strip())
            )
        await db.commit()

async def delete_client_case(case_code: str):
    code = case_code.strip().upper()
    async with aiosqlite.connect(settings.DATABASE_URL) as db:
        await db.execute("DELETE FROM case_files WHERE case_code = ?", (code,))
        await db.execute("DELETE FROM client_cases WHERE case_code = ?", (code,))
        await db.commit()

async def add_case_file(case_code: str, file_title: str, file_url: str, stage_label: str = ""):
    code = case_code.strip().upper()
    clean_url = file_url.strip()

    if not clean_url.startswith(("http://", "https://")):
        raise ValueError("Informe um link válido começando com https://")

    if "/folders/" in clean_url or "drive.google.com/drive/folders" in clean_url:
        raise ValueError("Não use link de pasta do Drive. Copie o link direto APENAS do arquivo específico.")

    async with aiosqlite.connect(settings.DATABASE_URL) as db:
        cur = await db.execute("SELECT case_code FROM client_cases WHERE case_code = ?", (code,))
        if not await cur.fetchone():
            raise ValueError(f"O código de processo '{code}' não existe. Cadastre ou confira o código primeiro.")

        await db.execute(
            '''INSERT INTO case_files (case_code, file_title, file_url, stage_label)
               VALUES (?, ?, ?, ?)''',
            (code, file_title.strip(), clean_url, stage_label.strip())
        )
        await db.commit()

async def delete_case_file(file_id: int):
    async with aiosqlite.connect(settings.DATABASE_URL) as db:
        await db.execute("DELETE FROM case_files WHERE id = ?", (file_id,))
        await db.commit()

async def authenticate_case(case_code: str, password: str):
    code = case_code.strip().upper()
    pw_hash = hash_password(password.strip())
    async with aiosqlite.connect(settings.DATABASE_URL) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute(
            "SELECT case_code, client_name, service_title, current_stage, progress_pct, summary_notes, updated_at FROM client_cases WHERE case_code = ? AND password_hash = ?",
            (code, pw_hash)
        )
        case_row = await cursor.fetchone()
        if not case_row:
            return None

        files_cursor = await db.execute(
            "SELECT id, file_title, file_url, stage_label, created_at FROM case_files WHERE case_code = ? ORDER BY id DESC",
            (code,)
        )
        files_rows = await files_cursor.fetchall()
        return {
            "case": dict(case_row),
            "files": [dict(f) for f in files_rows]
        }

async def list_all_cases_with_files():
    async with aiosqlite.connect(settings.DATABASE_URL) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute("SELECT case_code, client_name, service_title, current_stage, progress_pct, summary_notes, updated_at FROM client_cases ORDER BY id DESC")
        cases = [dict(r) for r in await cursor.fetchall()]

        files_cursor = await db.execute("SELECT id, case_code, file_title, file_url, stage_label FROM case_files ORDER BY id DESC")
        all_files = [dict(f) for f in await files_cursor.fetchall()]

        files_by_case = {}
        for f in all_files:
            files_by_case.setdefault(f["case_code"], []).append(f)

        for c in cases:
            c["files"] = files_by_case.get(c["case_code"], [])
        return cases

async def save_message(session_id: str, sender_name: str, sender_role: str, message: str = "", file_name: str = None, file_drive_url: str = None) -> dict:
    async with aiosqlite.connect(settings.DATABASE_URL) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute(
            '''INSERT INTO chat_messages (session_id, sender_name, sender_role, message, file_name, file_drive_url, edited)
               VALUES (?, ?, ?, ?, ?, ?, 0)''',
            (session_id, sender_name, sender_role, message, file_name, file_drive_url)
        )
        await db.commit()
        msg_id = cursor.lastrowid
        row_cur = await db.execute("SELECT * FROM chat_messages WHERE id = ?", (msg_id,))
        row = await row_cur.fetchone()
        return dict(row)

async def edit_message(message_id: int, new_text: str):
    async with aiosqlite.connect(settings.DATABASE_URL) as db:
        db.row_factory = aiosqlite.Row
        await db.execute(
            "UPDATE chat_messages SET message = ?, edited = 1 WHERE id = ?",
            (new_text.strip(), message_id)
        )
        await db.commit()
        cur = await db.execute("SELECT * FROM chat_messages WHERE id = ?", (message_id,))
        row = await cur.fetchone()
        return dict(row) if row else None

async def delete_message(message_id: int):
    async with aiosqlite.connect(settings.DATABASE_URL) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM chat_messages WHERE id = ?", (message_id,))
        row = await cur.fetchone()
        if not row:
            return None
        msg_dict = dict(row)
        await db.execute("DELETE FROM chat_messages WHERE id = ?", (message_id,))
        await db.commit()
        return msg_dict

async def delete_session(session_id: str):
    async with aiosqlite.connect(settings.DATABASE_URL) as db:
        await db.execute("DELETE FROM chat_messages WHERE session_id = ?", (session_id,))
        await db.commit()

async def get_session_history(session_id: str):
    async with aiosqlite.connect(settings.DATABASE_URL) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute("SELECT * FROM chat_messages WHERE session_id = ? ORDER BY id ASC", (session_id,))
        rows = await cursor.fetchall()
        return [dict(row) for row in rows]

async def get_all_sessions():
    async with aiosqlite.connect(settings.DATABASE_URL) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute('''
            SELECT session_id, MAX(sender_name) as client_name, MAX(created_at) as last_activity
            FROM chat_messages
            GROUP BY session_id
            ORDER BY last_activity DESC
        ''')
        rows = await cursor.fetchall()
        return [dict(row) for row in rows]
