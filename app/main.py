import sqlite3
from urllib.parse import quote
from starlette.responses import Response
import asyncio
import hashlib
import os
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect, UploadFile, File, Form, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

from app.core.config import settings
from app.core.database import (
    init_db, save_message, edit_message, delete_message, delete_session,
    get_session_history, get_all_sessions,
    upsert_client_case, delete_client_case, add_case_file, delete_case_file, list_all_cases_with_files,
    get_admin_security, verify_admin_password, change_admin_password,
    check_ip_blocked, register_failed_login, clear_failed_logins
)
from app.core.drive_service import upload_file_to_drive, delete_local_uploaded_file, UPLOAD_DIR
from app.modules.processos_service import consultar_acompanhamento_cliente
from app.modules.chat_manager import manager
from app.modules.contrato_service import init_contratos_db, gerar_contrato_pdf_para_caso
from app.modules.conteudo_service import (
    init_conteudo_db, SERVICOS_CATALOGO, get_servico_por_slug,
    add_service_photo, list_service_photos, delete_service_photo,
    add_news_post, list_news_posts, delete_news_post, get_social_links, update_social_links
)
from app.modules.geomapas_service import (
    init_geomapas_db, list_cities, add_city, fetch_city_boundary_geojson,
    get_city_layers_and_parcels, create_layer, delete_layer, save_parcel, delete_parcel
)

class EditMessagePayload(BaseModel):
    message: str

@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    await init_geomapas_db()
    await init_conteudo_db()
    await init_contratos_db()
    yield

app = FastAPI(title=settings.APP_NAME, lifespan=lifespan)
os.makedirs("app/static/img", exist_ok=True)
app.mount("/static", StaticFiles(directory="app/static"), name="static")
templates = Jinja2Templates(directory="app/templates")

def _compute_session_cookie(sec: dict) -> str:
    raw = f"{sec['password_hash']}:{sec['session_secret']}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()

async def _is_admin_authenticated(request: Request, token: str = "") -> bool:
    if token and await verify_admin_password(token):
        return True
    cookie_val = request.cookies.get("geo_admin_session", "")
    if not cookie_val:
        return False
    sec = await get_admin_security()
    return cookie_val == _compute_session_cookie(sec)

def _get_client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"

@app.get("/", response_class=HTMLResponse)
async def home(request: Request):
    return templates.TemplateResponse("index.html", {"request": request, "app_name": settings.APP_NAME})

# --- ROTAS GEOMAPAS ---
@app.get("/geomapas", response_class=HTMLResponse)
async def geomapas_page(request: Request):
    cities = await list_cities()
    is_admin = await _is_admin_authenticated(request)
    return templates.TemplateResponse("geomapas.html", {"request": request, "cities": cities, "is_admin": is_admin})

@app.get("/api/geomapas/boundary/{ibge_code}")
async def api_geomapas_boundary(ibge_code: str):
    try:
        data = await asyncio.to_thread(fetch_city_boundary_geojson, ibge_code)
        return JSONResponse(data)
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@app.get("/api/geomapas/data/{city_ibge}")
async def api_geomapas_data(request: Request, city_ibge: str):
    is_admin = await _is_admin_authenticated(request)
    return await get_city_layers_and_parcels(city_ibge, is_admin)

@app.post("/api/geomapas/cities")
async def api_geomapas_add_city(request: Request):
    if not await _is_admin_authenticated(request):
        raise HTTPException(status_code=403, detail="Acesso restrito")
    body = await request.json()
    try:
        await add_city(body["ibge_code"], body["name"], body["uf"], body["center_lat"], body["center_lng"])
        return {"status": "ok"}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@app.post("/api/geomapas/layers")
async def api_geomapas_create_layer(request: Request):
    if not await _is_admin_authenticated(request):
        raise HTTPException(status_code=403, detail="Acesso restrito")
    body = await request.json()
    layer_id = await create_layer(
        body["city_ibge"], body["name"], body.get("color", "#fbbf24"),
        body.get("description", ""), body.get("is_public", 1)
    )
    return {"status": "ok", "id": layer_id}

@app.delete("/api/geomapas/layers/{layer_id}")
async def api_geomapas_delete_layer(request: Request, layer_id: int):
    if not await _is_admin_authenticated(request):
        raise HTTPException(status_code=403, detail="Acesso restrito")
    await delete_layer(layer_id)
    return {"status": "ok"}

@app.post("/api/geomapas/parcels")
async def api_geomapas_save_parcel(request: Request):
    if not await _is_admin_authenticated(request):
        raise HTTPException(status_code=403, detail="Acesso restrito")
    body = await request.json()
    parcel_id = await save_parcel(body)
    return {"status": "ok", "id": parcel_id}

@app.delete("/api/geomapas/parcels/{parcel_id}")
async def api_geomapas_delete_parcel(request: Request, parcel_id: int):
    if not await _is_admin_authenticated(request):
        raise HTTPException(status_code=403, detail="Acesso restrito")
    await delete_parcel(parcel_id)
    return {"status": "ok"}

# --- ROTAS ADMIN & CHAT ---
@app.get("/admin/login", response_class=HTMLResponse)
async def admin_login_page(request: Request, erro: str = "", ok: str = ""):
    if await _is_admin_authenticated(request):
        return RedirectResponse(url="/admin/chat", status_code=303)
    return templates.TemplateResponse("admin_login.html", {"request": request, "erro": erro, "ok": ok})

@app.post("/admin/login")
async def admin_login_submit(request: Request, password: str = Form(...)):
    ip = _get_client_ip(request)
    blocked_seconds = await check_ip_blocked(ip)
    if blocked_seconds > 0:
        mins = max(1, (blocked_seconds + 59) // 60)
        return templates.TemplateResponse(
            "admin_login.html",
            {"request": request, "erro": f"Muitas tentativas incorretas. Acesso bloqueado por {mins} minuto(s).", "ok": ""},
            status_code=429
        )

    if await verify_admin_password(password):
        await clear_failed_logins(ip)
        sec = await get_admin_security()
        resp = RedirectResponse(url="/admin/chat", status_code=303)
        resp.set_cookie(key="geo_admin_session", value=_compute_session_cookie(sec), httponly=True, samesite="lax")
        return resp

    remaining, lock_secs = await register_failed_login(ip)
    msg = "Senha incorreta. Limite de 5 tentativas atingido — acesso bloqueado por 15 minutos." if lock_secs > 0 else f"Senha incorreta. Restam {remaining} tentativa(s) antes do bloqueio temporário."
    return templates.TemplateResponse("admin_login.html", {"request": request, "erro": msg, "ok": ""}, status_code=401)



@app.api_route("/admin/logout", methods=["GET", "POST"])
async def admin_logout():
    resp = RedirectResponse(url="/admin/login?ok=Sessão+encerrada+com+segurança.", status_code=303)
    resp.delete_cookie("geo_admin_session")
    return resp

@app.post("/admin/password/change")
async def admin_change_password_route(request: Request, current_password: str = Form(...), new_password: str = Form(...), confirm_password: str = Form(...)):
    if not await _is_admin_authenticated(request):
        return RedirectResponse(url="/admin/login", status_code=303)
    if new_password.strip() != confirm_password.strip():
        return RedirectResponse(url="/admin/chat?erro=A+nova+senha+e+a+confirmação+não+conferem.", status_code=303)
    sucesso, msg = await change_admin_password(current_password, new_password)
    if not sucesso:
        return RedirectResponse(url=f"/admin/chat?erro={msg}", status_code=303)
    sec = await get_admin_security()
    resp = RedirectResponse(url=f"/admin/chat?ok={msg}", status_code=303)
    resp.set_cookie(key="geo_admin_session", value=_compute_session_cookie(sec), httponly=True, samesite="lax")
    return resp


@app.get("/servicos/{slug}", response_class=HTMLResponse)
async def servico_relatorio_page(request: Request, slug: str):
    servico = get_servico_por_slug(slug)
    if not servico:
        raise HTTPException(status_code=404, detail="Área de serviço não encontrada.")
    fotos = await list_service_photos(slug)
    return templates.TemplateResponse("servico_relatorio.html", {"request": request, "servico": servico, "fotos": fotos})

@app.get("/noticias", response_class=HTMLResponse)
async def noticias_page(request: Request):
    posts = await list_news_posts()
    return templates.TemplateResponse("noticias.html", {"request": request, "posts": posts})

@app.post("/admin/portfolio/photo")
async def admin_upload_portfolio_photo(
    request: Request,
    service_slug: str = Form(...),
    title: str = Form(...),
    caption: str = Form(""),
    photo: UploadFile = File(...)
):
    if not await _is_admin_authenticated(request):
        raise HTTPException(status_code=403, detail="Acesso restrito.")
    content = await photo.read()
    try:
        await add_service_photo(service_slug, title, caption, photo.filename or "foto.png", content)
    except ValueError as e:
        return RedirectResponse(url=f"/admin/chat?erro={str(e)}", status_code=303)
    return RedirectResponse(url="/admin/chat?ok=Foto+adicionada+ao+relatório+do+serviço!", status_code=303)

@app.post("/admin/portfolio/photo/delete")
async def admin_delete_portfolio_photo(request: Request, photo_id: int = Form(...)):
    if not await _is_admin_authenticated(request):
        raise HTTPException(status_code=403, detail="Acesso restrito.")
    await delete_service_photo(photo_id)
    return RedirectResponse(url="/admin/chat?ok=Foto+removida+do+relatório!", status_code=303)

@app.post("/admin/news/add")
async def admin_add_news(
    request: Request,
    title: str = Form(...),
    summary: str = Form(""),
    content: str = Form(...),
    image: UploadFile = File(None)
):
    if not await _is_admin_authenticated(request):
        raise HTTPException(status_code=403, detail="Acesso restrito.")
    img_bytes = b""
    img_name = ""
    if image and image.filename:
        img_bytes = await image.read()
        img_name = image.filename
    await add_news_post(title, summary, content, img_name, img_bytes)
    return RedirectResponse(url="/admin/chat?ok=Notícia+publicada+com+sucesso!", status_code=303)

@app.post("/admin/news/delete")
async def admin_delete_news(request: Request, post_id: int = Form(...)):
    if not await _is_admin_authenticated(request):
        raise HTTPException(status_code=403, detail="Acesso restrito.")
    await delete_news_post(post_id)
    return RedirectResponse(url="/admin/chat?ok=Notícia+removida!", status_code=303)


@app.post("/admin/social-links")
async def admin_save_social_links(
    request: Request,
    instagram: str = Form(""),
    linkedin: str = Form(""),
    youtube: str = Form(""),
    tiktok: str = Form(""),
    whatsapp_url: str = Form("https://wa.me/5561995586640")
):
    if not await _is_admin_authenticated(request):
        raise HTTPException(status_code=403, detail="Acesso restrito.")
    await update_social_links(instagram, linkedin, youtube, tiktok, whatsapp_url)
    return RedirectResponse(url="/admin/chat?ok=Links+das+redes+sociais+atualizados!", status_code=303)


@app.post("/admin/cases/save-and-contract")
async def admin_save_case_and_contract(
    request: Request,
    case_code: str = Form(...),
    access_password: str = Form(""),
    client_name: str = Form(...),
    service_title: str = Form(...),
    current_stage: str = Form("Em andamento"),
    progress_pct: int = Form(10),
    summary_notes: str = Form(""),
    client_doc: str = Form(""),
    client_rg: str = Form(""),
    client_phone: str = Form(""),
    client_email: str = Form(""),
    client_address: str = Form(""),
    property_address: str = Form(""),
    property_reg: str = Form(""),
    execution_deadline: str = Form(""),
    start_date: str = Form(""),
    contract_city: str = Form("Brasília - DF"),
    scope_details: str = Form(""),
    contract_value: str = Form(""),
    payment_terms: str = Form(""),
    extra_clauses: str = Form(""),
    action_mode: str = Form("generate_pdf")
):
    if not await _is_admin_authenticated(request):
        raise HTTPException(status_code=403, detail="Acesso restrito.")

    cod = case_code.strip()
    nome = client_name.strip()
    servico = service_title.strip()
    etapa = (current_stage or "Em andamento").strip()
    notas = (summary_notes or "").strip()
    senha_raw = (access_password or "").strip()

    try:
        conn = sqlite3.connect("geooliveira.db")
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()

        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS contract_details (
                case_code TEXT PRIMARY KEY,
                client_doc TEXT DEFAULT '',
                client_rg TEXT DEFAULT '',
                client_phone TEXT DEFAULT '',
                client_email TEXT DEFAULT '',
                client_address TEXT DEFAULT '',
                property_address TEXT DEFAULT '',
                property_reg TEXT DEFAULT '',
                scope_details TEXT DEFAULT '',
                execution_deadline TEXT DEFAULT '',
                contract_value TEXT DEFAULT '',
                payment_terms TEXT DEFAULT '',
                start_date TEXT DEFAULT '',
                contract_city TEXT DEFAULT 'Brasília - DF',
                extra_clauses TEXT DEFAULT '',
                contract_pdf_url TEXT DEFAULT '',
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )

        cur.execute("SELECT id, password_hash FROM client_cases WHERE case_code = ?", (cod,))
        existente = cur.fetchone()

        if existente:
            if senha_raw:
                cur.execute(
                    """
                    UPDATE client_cases
                    SET client_name = ?, password_hash = ?, service_title = ?,
                        current_stage = ?, progress_pct = ?, summary_notes = ?,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE case_code = ?
                    """,
                    (nome, senha_raw, servico, etapa, progress_pct, notas, cod)
                )
            else:
                cur.execute(
                    """
                    UPDATE client_cases
                    SET client_name = ?, service_title = ?, current_stage = ?,
                        progress_pct = ?, summary_notes = ?, updated_at = CURRENT_TIMESTAMP
                    WHERE case_code = ?
                    """,
                    (nome, servico, etapa, progress_pct, notas, cod)
                )
        else:
            senha_final = senha_raw or "1234"
            cur.execute(
                """
                INSERT INTO client_cases (
                    case_code, client_name, password_hash, service_title,
                    current_stage, progress_pct, summary_notes
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (cod, nome, senha_final, servico, etapa, progress_pct, notas)
            )

        cur.execute(
            """
            INSERT INTO contract_details (
                case_code, client_doc, client_rg, client_phone, client_email, client_address,
                property_address, property_reg, scope_details, execution_deadline,
                contract_value, payment_terms, start_date, contract_city, extra_clauses, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(case_code) DO UPDATE SET
                client_doc = excluded.client_doc,
                client_rg = excluded.client_rg,
                client_phone = excluded.client_phone,
                client_email = excluded.client_email,
                client_address = excluded.client_address,
                property_address = excluded.property_address,
                property_reg = excluded.property_reg,
                scope_details = excluded.scope_details,
                execution_deadline = excluded.execution_deadline,
                contract_value = excluded.contract_value,
                payment_terms = excluded.payment_terms,
                start_date = excluded.start_date,
                contract_city = excluded.contract_city,
                extra_clauses = excluded.extra_clauses,
                updated_at = CURRENT_TIMESTAMP
            """,
            (
                cod, client_doc.strip(), client_rg.strip(), client_phone.strip(),
                client_email.strip(), client_address.strip(), property_address.strip(),
                property_reg.strip(), scope_details.strip(), execution_deadline.strip(),
                contract_value.strip(), payment_terms.strip(), start_date.strip(),
                contract_city.strip(), extra_clauses.strip()
            )
        )

        conn.commit()
        conn.close()

        if action_mode == "generate_pdf":
            pdf_url = await gerar_contrato_pdf_para_caso(cod)
            return RedirectResponse(
                url=f"/admin/chat?ok={quote(f'Contrato PDF gerado e salvo! {pdf_url}')}",
                status_code=303
            )

        return RedirectResponse(
            url=f"/admin/chat?ok={quote(f'Ficha do cliente {cod} salva com sucesso!')}",
            status_code=303
        )
    except Exception as exc:
        return RedirectResponse(
            url=f"/admin/chat?erro={quote(f'Falha ao salvar: {exc}')}",
            status_code=303
        )

@app.get("/admin/chat", response_class=HTMLResponse)
async def admin_chat_panel(request: Request, token: str = "", erro: str = "", ok: str = ""):
    if not await _is_admin_authenticated(request, token):
        return RedirectResponse(url="/admin/login", status_code=303)
    sessions = await get_all_sessions()
    cases = await list_all_cases_with_files()
    import aiosqlite as _aiosqlite
    async with _aiosqlite.connect(settings.DATABASE_URL) as _db:
        _db.row_factory = _aiosqlite.Row
        _cur_ph = await _db.execute("SELECT * FROM service_report_photos ORDER BY id DESC")
        portfolio_photos = [dict(r) for r in await _cur_ph.fetchall()]
    news_posts = await list_news_posts()

    try:
        _conn_e = sqlite3.connect("geooliveira.db")
        _conn_e.row_factory = sqlite3.Row
        _cur_e = _conn_e.cursor()
        _cur_e.execute('''
            CREATE TABLE IF NOT EXISTS contract_details (
                case_code TEXT PRIMARY KEY,
                client_doc TEXT DEFAULT '',
                client_rg TEXT DEFAULT '',
                client_phone TEXT DEFAULT '',
                client_email TEXT DEFAULT '',
                client_address TEXT DEFAULT '',
                property_address TEXT DEFAULT '',
                property_reg TEXT DEFAULT '',
                scope_details TEXT DEFAULT '',
                execution_deadline TEXT DEFAULT '',
                contract_value TEXT DEFAULT '',
                payment_terms TEXT DEFAULT '',
                start_date TEXT DEFAULT '',
                contract_city TEXT DEFAULT 'Brasília - DF',
                extra_clauses TEXT DEFAULT '',
                contract_pdf_url TEXT DEFAULT '',
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        _cur_e.execute("SELECT * FROM contract_details")
        _det_map = {r["case_code"]: dict(r) for r in _cur_e.fetchall()}
        _cur_e.execute("SELECT case_code, password_hash FROM client_cases")
        _pwd_map = {r["case_code"]: (r["password_hash"] or "") for r in _cur_e.fetchall()}
        _conn_e.close()

        _cases_ok = []
        for _item in (cases or []):
            _d = dict(_item) if not isinstance(_item, dict) else dict(_item)
            _cod = _d.get("case_code", "")
            _d["current_password_saved"] = _pwd_map.get(_cod, "")
            if _cod in _det_map:
                for _k, _v in _det_map[_cod].items():
                    if _k not in ("case_code", "updated_at") and _v is not None:
                        _d[_k] = _v
            _cases_ok.append(_d)
        cases = _cases_ok
    except Exception:
        pass

    resp = templates.TemplateResponse(
        "admin_chat.html",
        {
            "request": request, "sessions": sessions, "cases": cases,
            "erro": erro, "ok": ok,
            "servicos_catalogo": SERVICOS_CATALOGO,
            "portfolio_photos": portfolio_photos,
            "news_posts": news_posts,
            "social": await get_social_links()
        }
    )
    if token:
        sec = await get_admin_security()
        resp.set_cookie(key="geo_admin_session", value=_compute_session_cookie(sec), httponly=True, samesite="lax")
    return resp

@app.post("/admin/cases/save")
async def admin_save_case(request: Request, case_code: str = Form(...), client_name: str = Form(...), password: str = Form(""), service_title: str = Form(...), current_stage: str = Form(...), progress_pct: int = Form(0), summary_notes: str = Form("")):
    if not await _is_admin_authenticated(request):
        raise HTTPException(status_code=403, detail="Acesso negado")
    await upsert_client_case(case_code, client_name, password, service_title, current_stage, progress_pct, summary_notes)
    return RedirectResponse(url="/admin/chat?ok=Dados+do+cliente+salvos+com+sucesso!", status_code=303)

@app.post("/admin/cases/delete")
async def admin_delete_case(
    request: Request,
    case_id: str = Form(""),
    case_code: str = Form("")
):
    if not await _is_admin_authenticated(request):
        raise HTTPException(status_code=403, detail="Acesso restrito.")

    cid = (case_id or "").strip()
    cod = (case_code or "").strip()

    try:
        db_url = (settings.DATABASE_URL or "geooliveira.db").strip()
        db_path = db_url.replace("sqlite+aiosqlite:///", "").replace("sqlite:///", "")
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()

        alvo_codigo = cod
        if cid.isdigit() and not alvo_codigo:
            cur.execute("SELECT case_code FROM client_cases WHERE id = ?", (int(cid),))
            row = cur.fetchone()
            if row:
                alvo_codigo = row["case_code"]

        if not alvo_codigo and not cid.isdigit():
            conn.close()
            return RedirectResponse(
                url="/admin/chat?erro=" + quote("Cliente/processo não encontrado para exclusão."),
                status_code=303
            )

        if alvo_codigo:
            cur.execute("DELETE FROM case_files WHERE LOWER(TRIM(case_code)) = LOWER(?)", (alvo_codigo,))
            cur.execute("DELETE FROM contract_details WHERE LOWER(TRIM(case_code)) = LOWER(?)", (alvo_codigo,))
            cur.execute("DELETE FROM client_cases WHERE LOWER(TRIM(case_code)) = LOWER(?)", (alvo_codigo,))
        elif cid.isdigit():
            cur.execute("SELECT case_code FROM client_cases WHERE id = ?", (int(cid),))
            r2 = cur.fetchone()
            if r2:
                c2 = r2["case_code"]
                cur.execute("DELETE FROM case_files WHERE LOWER(TRIM(case_code)) = LOWER(?)", (c2,))
                cur.execute("DELETE FROM contract_details WHERE LOWER(TRIM(case_code)) = LOWER(?)", (c2,))
            cur.execute("DELETE FROM client_cases WHERE id = ?", (int(cid),))

        conn.commit()
        conn.close()
        return RedirectResponse(
            url="/admin/chat?ok=" + quote("Cliente/processo excluído com sucesso!"),
            status_code=303
        )
    except Exception as exc:
        return RedirectResponse(
            url="/admin/chat?erro=" + quote(f"Erro ao excluir cliente: {exc}"),
            status_code=303
        )

@app.post("/admin/cases/files/add")
async def admin_add_case_file(request: Request, case_code: str = Form(...), file_title: str = Form(...), file_url: str = Form(...), stage_label: str = Form("")):
    if not await _is_admin_authenticated(request):
        raise HTTPException(status_code=403, detail="Acesso negado")
    try:
        await add_case_file(case_code, file_title, file_url, stage_label)
    except ValueError as e:
        return RedirectResponse(url=f"/admin/chat?erro={str(e)}", status_code=303)
    return RedirectResponse(url="/admin/chat?ok=Arquivo+disponibilizado+com+sucesso!", status_code=303)

@app.post("/admin/cases/files/delete")
async def admin_delete_case_file(request: Request, file_id: int = Form(...)):
    if not await _is_admin_authenticated(request):
        raise HTTPException(status_code=403, detail="Acesso negado")
    await delete_case_file(file_id)
    return RedirectResponse(url="/admin/chat?ok=Arquivo+removido!", status_code=303)

@app.post("/api/processos/consultar")
async def api_consultar_processo(case_code: str = Form(""), password: str = Form("")):
    cod = (case_code or "").strip()
    pwd = (password or "").strip()
    if not cod or not pwd:
        return JSONResponse(
            {"sucesso": False, "ok": False, "erro": "Informe o código do atendimento e a senha."},
            status_code=200
        )
    try:
        res = await consultar_acompanhamento_cliente(cod, pwd)
        if isinstance(res, dict):
            res.setdefault("ok", bool(res.get("sucesso")))
            if res.get("sucesso") and "caso" in res and "processo" not in res:
                res["processo"] = res["caso"]
        return JSONResponse(res, status_code=200)
    except Exception as exc:
        return JSONResponse(
            {"sucesso": False, "ok": False, "erro": f"Erro ao consultar processo: {exc}"},
            status_code=200
        )

@app.get("/api/chat/history/{session_id}")
async def chat_history(session_id: str):
    return {"messages": await get_session_history(session_id)}

@app.put("/api/chat/messages/{message_id}")
async def api_edit_message(message_id: int, payload: EditMessagePayload):
    novo_texto = (payload.message or "").strip()
    if not novo_texto:
        raise HTTPException(status_code=400, detail="A mensagem não pode ficar vazia.")
    updated = await edit_message(message_id, novo_texto)
    if not updated:
        raise HTTPException(status_code=404, detail="Mensagem não encontrada.")
    await manager.broadcast_to_room(updated["session_id"], {"event": "message_edited", "id": updated["id"], "message": updated["message"], "edited": 1})
    return {"status": "ok", "message": updated}

@app.delete("/api/chat/messages/{message_id}")
async def api_delete_message(message_id: int):
    deleted = await delete_message(message_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Mensagem não encontrada.")
    if deleted.get("file_drive_url"):
        delete_local_uploaded_file(deleted["file_drive_url"])
    await manager.broadcast_to_room(deleted["session_id"], {"event": "message_deleted", "id": deleted["id"]})
    return {"status": "ok", "id": deleted["id"]}

@app.delete("/api/chat/sessions/{session_id}")
async def api_delete_session(request: Request, session_id: str):
    if not await _is_admin_authenticated(request):
        raise HTTPException(status_code=403, detail="Acesso restrito.")
    for m in await get_session_history(session_id):
        if m.get("file_drive_url"):
            delete_local_uploaded_file(m["file_drive_url"])
    await delete_session(session_id)
    await manager.broadcast_to_room(session_id, {"event": "session_deleted", "session_id": session_id})
    return {"status": "ok", "session_id": session_id}

@app.get("/api/chat/download/{stored_name}")
async def download_chat_file(stored_name: str):
    safe_base = os.path.basename(stored_name)
    full_path = os.path.abspath(os.path.join(UPLOAD_DIR, safe_base))
    base_dir = os.path.abspath(UPLOAD_DIR)
    if not full_path.startswith(base_dir) or not os.path.isfile(full_path):
        raise HTTPException(status_code=404, detail="Arquivo não encontrado.")
    original_name = safe_base.split("_", 1)[1] if "_" in safe_base else safe_base
    return FileResponse(path=full_path, filename=original_name, media_type="application/octet-stream")

@app.post("/api/chat/upload")
async def chat_upload_file(session_id: str = Form(...), sender_name: str = Form(...), sender_role: str = Form("client"), file: UploadFile = File(...)):
    clean_sender = (sender_name or "").strip() or "Cliente"
    content = await file.read()
    if len(content) > 25 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="Arquivo excede o limite de 25 MB.")
    folder_label = f"{clean_sender}_{session_id[:6]}"
    drive_file = await asyncio.to_thread(upload_file_to_drive, content, file.filename, file.content_type or "application/octet-stream", folder_label)
    file_url = drive_file.get("webViewLink", "#")
    msg_text = f"Enviou um arquivo: {file.filename}"
    saved = await save_message(session_id, clean_sender, sender_role, msg_text, file.filename, file_url)
    await manager.broadcast_to_room(session_id, {
        "event": "new_message", "id": saved["id"], "sender_name": clean_sender,
        "sender_role": sender_role, "message": msg_text, "file_name": file.filename,
        "file_drive_url": file_url, "edited": 0
    })
    return {"status": "ok", "file": drive_file}

@app.websocket("/ws/chat/{session_id}")
async def websocket_chat(websocket: WebSocket, session_id: str):
    await manager.connect(session_id, websocket)
    try:
        while True:
            data = await websocket.receive_json()
            sender_name = (data.get("sender_name") or "").strip() or "Cliente"
            sender_role = data.get("sender_role", "client")
            message = (data.get("message") or "").strip()
            if message:
                saved = await save_message(session_id, sender_name, sender_role, message)
                await manager.broadcast_to_room(session_id, {
                    "event": "new_message", "id": saved["id"], "sender_name": sender_name,
                    "sender_role": sender_role, "message": message, "file_name": None,
                    "file_drive_url": None, "edited": 0
                })
    except WebSocketDisconnect:
        manager.disconnect(session_id, websocket)

@app.post("/admin/logout-beacon")
async def admin_logout_beacon():
    return Response(status_code=204)
