import os
import re
import textwrap
from datetime import datetime
import aiosqlite
from app.core.config import settings

CONTRATOS_DIR = "app/static/contratos"

EMPRESA_RAZAO = "Imhotep Projetos e Construções"
EMPRESA_CNPJ = "41.705.487/0001-95"
ENGENHEIRO_NOME = "Jeilson Oliveira dos Santos"
ENGENHEIRO_CPF = "963.419.395-15"
ENGENHEIRO_CREA = "27922/D-DF"

async def init_contratos_db():
    os.makedirs(CONTRATOS_DIR, exist_ok=True)
    async with aiosqlite.connect(settings.DATABASE_URL) as db:
        await db.execute('''
            CREATE TABLE IF NOT EXISTS cases (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                case_code TEXT UNIQUE NOT NULL,
                access_password TEXT NOT NULL,
                client_name TEXT NOT NULL,
                service_title TEXT NOT NULL,
                current_stage TEXT DEFAULT 'Em andamento',
                progress_pct INTEGER DEFAULT 0,
                summary_notes TEXT DEFAULT '',
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        await db.execute('''
            CREATE TABLE IF NOT EXISTS case_attachments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                case_id INTEGER NOT NULL,
                file_title TEXT NOT NULL,
                file_url TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        cur = await db.execute("PRAGMA table_info(cases)")
        existentes = {r[1] for r in await cur.fetchall()}
        cols = {
            "client_doc": "TEXT DEFAULT ''",
            "client_rg": "TEXT DEFAULT ''",
            "client_phone": "TEXT DEFAULT ''",
            "client_email": "TEXT DEFAULT ''",
            "client_address": "TEXT DEFAULT ''",
            "property_address": "TEXT DEFAULT ''",
            "property_reg": "TEXT DEFAULT ''",
            "scope_details": "TEXT DEFAULT ''",
            "execution_deadline": "TEXT DEFAULT ''",
            "contract_value": "TEXT DEFAULT ''",
            "payment_terms": "TEXT DEFAULT ''",
            "start_date": "TEXT DEFAULT ''",
            "contract_city": "TEXT DEFAULT 'Brasília - DF'",
            "extra_clauses": "TEXT DEFAULT ''",
            "contract_pdf_url": "TEXT DEFAULT ''"
        }
        for col, ddl in cols.items():
            if col not in existentes:
                await db.execute(f"ALTER TABLE cases ADD COLUMN {col} {ddl}")
        await db.commit()

def _sanitizar_pdf_texto(s: str) -> str:
    if not s:
        return ""
    replacements = {
        "–": "-", "—": "-", "“": '"', "”": '"', "’": "'", "‘": "'",
        "•": "-", "…": "...", "§": "Secao", "º": "o", "ª": "a",
        "á": "a", "à": "a", "â": "a", "ã": "a", "ä": "a",
        "é": "e", "è": "e", "ê": "e", "ë": "e",
        "í": "i", "ì": "i", "î": "i", "ï": "i",
        "ó": "o", "ò": "o", "ô": "o", "õ": "o", "ö": "o",
        "ú": "u", "ù": "u", "û": "u", "ü": "u",
        "ç": "c",
        "Á": "A", "À": "A", "Â": "A", "Ã": "A", "Ä": "A",
        "É": "E", "È": "E", "Ê": "E", "Ë": "E",
        "Í": "I", "Ì": "I", "Î": "I", "Ï": "I",
        "Ó": "O", "Ò": "O", "Ô": "O", "Õ": "O", "Ö": "O",
        "Ú": "U", "Ù": "U", "Û": "U", "Ü": "U",
        "Ç": "C",
    }
    for k, v in replacements.items():
        s = s.replace(k, v)
    return s.encode("latin-1", errors="replace").decode("latin-1")

def _escapar_pdf_literal(s: str) -> str:
    s = _sanitizar_pdf_texto(s)
    return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

def _montar_secoes_contrato(dados: dict) -> list[tuple[str, list[str]]]:
    data_emissao = datetime.now().strftime("%d/%m/%Y")
    cidade_foro = dados.get("contract_city") or "Brasília - DF"
    data_inicio = dados.get("start_date") or data_emissao
    prazo = dados.get("execution_deadline") or "Conforme cronograma técnico acordado entre as partes."
    valor = dados.get("contract_value") or "A combinar / Conforme proposta comercial"
    pagamento = dados.get("payment_terms") or "Conforme condições ajustadas entre as partes."
    escopo = dados.get("scope_details") or dados.get("summary_notes") or "Prestação dos serviços de engenharia civil descritos no objeto deste instrumento."
    clausulas_extras = dados.get("extra_clauses") or ""

    secoes = [
        ("CONTRATO DE PRESTACAO DE SERVICOS DE ENGENHARIA CIVIL", [
            f"Processo / Codigo: {dados.get('case_code', '')}   |   Data de Emissao: {data_emissao}",
            "Documento emitido para formalizacao tecnica e assinatura das partes."
        ]),
        ("1. IDENTIFICACAO DAS PARTES", [
            f"CONTRATADA: {EMPRESA_RAZAO}, inscrita no CNPJ sob o n. {EMPRESA_CNPJ} (alteracao cadastral em curso perante contabilidade e orgaos competentes), sob responsabilidade tecnica do Engenheiro Civil {ENGENHEIRO_NOME}, portador do CPF n. {ENGENHEIRO_CPF} e registro profissional {ENGENHEIRO_CREA}.",
            f"CONTRATANTE: {dados.get('client_name', '')}, CPF/CNPJ n. {dados.get('client_doc') or 'Nao informado'}, RG/Inscricao: {dados.get('client_rg') or 'Nao informado'}, Telefone/WhatsApp: {dados.get('client_phone') or 'Nao informado'}, E-mail: {dados.get('client_email') or 'Nao informado'}, Endereco: {dados.get('client_address') or 'Nao informado'}."
        ]),
        ("2. OBJETO E LOCAL DE EXECUCAO", [
            f"Servico Contratado: {dados.get('service_title', '')}.",
            f"Endereco / Localizacao do Imovel ou Obra: {dados.get('property_address') or 'Nao informado'}.",
            f"Matricula / Inscricao / Referencia: {dados.get('property_reg') or 'Nao informado'}.",
            f"Escopo e Detalhamento Tecnico: {escopo}"
        ]),
        ("3. PRAZOS E ANDAMENTO", [
            f"Data de Inicio / Referencia: {data_inicio}.",
            f"Prazo de Execucao / Entrega: {prazo}.",
            f"Etapa Atual Registrada no Sistema: {dados.get('current_stage') or 'Inicial'} ({dados.get('progress_pct', 0)}% concluido)."
        ]),
        ("4. VALOR E CONDICOES DE PAGAMENTO", [
            f"Valor Total Ajustado: {valor}.",
            f"Forma e Condicoes de Pagamento: {pagamento}."
        ]),
        ("5. CLAUSULAS PADRAO DE RESPONSABILIDADE TECNICA E EXECUCAO", [
            f"5.1. A CONTRATADA executara os servicos dentro da boa tecnica da engenharia civil e das normas aplicaveis, sendo a responsabilidade tecnica de engenharia exercida por {ENGENHEIRO_NOME} (CREA {ENGENHEIRO_CREA}).",
            "5.2. O CONTRATANTE devera fornecer informacoes veridicas, documentacao necessaria, acesso seguro ao local/imovel quando aplicavel e cumprir os prazos e condicoes de pagamento ajustados.",
            "5.3. Alteracoes de escopo, solicitacoes adicionais ou exigencias externas supervenientes poderao ensejar revisao de prazo e valor mediante comum acordo entre as partes.",
            "5.4. Documentos tecnicos, plantas, relatorios, laudos ou arquivos elaborados permanecem vinculados ao respectivo objeto contratado e as condicoes comerciais pactuadas."
        ])
    ]

    if clausulas_extras.strip():
        secoes.append(("6. CONDICOES E CLAUSULAS ESPECIFICAS", [clausulas_extras.strip()]))

    num_foro = "7" if clausulas_extras.strip() else "6"
    secoes.append((f"{num_foro}. FORO E ASSINATURAS", [
        f"As partes elegem o foro da comarca de {cidade_foro} para dirimir quaisquer duvidas oriundas deste contrato, com renuncia a qualquer outro, por mais privilegiado que seja.",
        f"Local e Data: {cidade_foro}, {data_emissao}.",
        "",
        "________________________________________          ________________________________________",
        f"{EMPRESA_RAZAO}                                {dados.get('client_name', 'CONTRATANTE')}",
        f"Resp. Tec.: {ENGENHEIRO_NOME} - CREA {ENGENHEIRO_CREA}       CPF/CNPJ: {dados.get('client_doc') or '______________________'}"
    ]))
    return secoes

def _gerar_pdf_puro_bytes(secoes: list[tuple[str, list[str]]]) -> bytes:
    width, height = 595.0, 842.0
    margin_x = 46.0
    max_chars = 88

    linhas_render = []
    for titulo, paragrafos in secoes:
        linhas_render.append(("TITULO", titulo))
        for p in paragrafos:
            if p == "":
                linhas_render.append(("ESPACO", ""))
                continue
            for parte in p.splitlines() or [""]:
                wrapped = textwrap.wrap(parte, width=max_chars) or [""]
                for w in wrapped:
                    linhas_render.append(("TEXTO", w))
        linhas_render.append(("ESPACO", ""))

    paginas = []
    atual = []
    y_cursor = height - 70.0
    step_y = 14.5

    for kind, txt in linhas_render:
        needed = 22.0 if kind == "TITULO" else step_y
        if y_cursor - needed < 65.0:
            paginas.append(atual)
            atual = []
            y_cursor = height - 70.0
        atual.append((kind, txt, y_cursor))
        y_cursor -= needed

    if atual or not paginas:
        paginas.append(atual)

    objects = []

    def add_obj(content: str) -> int:
        objects.append(content)
        return len(objects)

    catalog_id = add_obj("")
    pages_id = add_obj("")
    font_reg_id = add_obj("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
    font_bold_id = add_obj("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>")

    page_ids = []
    marca_agua = _escapar_pdf_literal(f"IMHOTEP / GEOOLIVEIRA - CNPJ {EMPRESA_CNPJ} - CREA {ENGENHEIRO_CREA}")

    for p_idx, itens in enumerate(paginas, start=1):
        stream_parts = [
            "q",
            "0.65 0.65 0.65 RG",
            "1.2 w",
            "24 24 547 794 re S",
            "0.45 w",
            "28 28 539 786 re S",
            "0.88 0.88 0.88 rg",
            "BT /F2 11 Tf",
        ]
        for wy in [180, 340, 500, 660]:
            for wx in [85, 295]:
                stream_parts.append(f"0.848 0.530 -0.530 0.848 {wx} {wy} Tm ({marca_agua}) Tj")
        stream_parts.append("ET")

        stream_parts.append("BT")
        stream_parts.append("0.35 0.35 0.35 rg")
        stream_parts.append(f"/F2 8.5 Tf 1 0 0 1 {margin_x} {height - 42} Tm ({_escapar_pdf_literal(EMPRESA_RAZAO + ' - CNPJ ' + EMPRESA_CNPJ)}) Tj")
        stream_parts.append(f"/F1 8 Tf 1 0 0 1 {margin_x} 36 Tm ({_escapar_pdf_literal('Documento de Formalizacao Contratual - Pagina ' + str(p_idx) + ' de ' + str(len(paginas)))}) Tj")

        for kind, txt, yy in itens:
            if kind == "ESPACO":
                continue
            esc = _escapar_pdf_literal(txt)
            if kind == "TITULO":
                stream_parts.append("0.08 0.12 0.20 rg")
                stream_parts.append(f"/F2 10.5 Tf 1 0 0 1 {margin_x} {yy:.1f} Tm ({esc}) Tj")
            else:
                stream_parts.append("0.15 0.15 0.15 rg")
                stream_parts.append(f"/F1 9.5 Tf 1 0 0 1 {margin_x} {yy:.1f} Tm ({esc}) Tj")

        stream_parts.append("ET")
        stream_parts.append("Q")

        stream_bytes = ("\n".join(stream_parts) + "\n").encode("latin-1", errors="replace")
        content_id = add_obj(f"<< /Length {len(stream_bytes)} >>\nstream\n" + stream_bytes.decode("latin-1") + "endstream")
        page_id = add_obj(
            f"<< /Type /Page /Parent {pages_id} 0 R /MediaBox [0 0 {width} {height}] "
            f"/Resources << /Font << /F1 {font_reg_id} 0 R /F2 {font_bold_id} 0 R >> >> "
            f"/Contents {content_id} 0 R >>"
        )
        page_ids.append(page_id)

    kids_str = " ".join(f"{pid} 0 R" for pid in page_ids)
    objects[pages_id - 1] = f"<< /Type /Pages /Kids [{kids_str}] /Count {len(page_ids)} >>"
    objects[catalog_id - 1] = f"<< /Type /Catalog /Pages {pages_id} 0 R >>"

    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for idx, obj in enumerate(objects, start=1):
        offsets.append(len(out))
        out.extend(f"{idx} 0 obj\n{obj}\nendobj\n".encode("latin-1", errors="replace"))

    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    out.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))

    out.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root {catalog_id} 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii")
    )
    return bytes(out)

async def gerar_contrato_pdf_para_caso(case_ref) -> str:
    os.makedirs(CONTRATOS_DIR, exist_ok=True)
    async with aiosqlite.connect(settings.DATABASE_URL) as db:
        db.row_factory = aiosqlite.Row
        if isinstance(case_ref, int) or str(case_ref).isdigit():
            cur = await db.execute("SELECT * FROM client_cases WHERE id = ?", (int(case_ref),))
        else:
            cur = await db.execute("SELECT * FROM client_cases WHERE case_code = ?", (str(case_ref).strip(),))
        row = await cur.fetchone()
        if not row:
            raise ValueError("Processo/cliente não encontrado em client_cases.")
        dados = dict(row)
        codigo = dados.get("case_code", "")

        cur_det = await db.execute("SELECT * FROM contract_details WHERE case_code = ?", (codigo,))
        det_row = await cur_det.fetchone()
        if det_row:
            for k, v in dict(det_row).items():
                if v is not None and k != "updated_at":
                    dados[k] = v

    secoes = _montar_secoes_contrato(dados)
    pdf_bytes = _gerar_pdf_puro_bytes(secoes)

    codigo_limpo = re.sub(r"[^A-Za-z0-9_-]", "_", codigo or f"caso_{dados.get('id', 1)}")
    nome_pdf = f"contrato_{codigo_limpo}.pdf"
    caminho_pdf = os.path.join(CONTRATOS_DIR, nome_pdf)
    with open(caminho_pdf, "wb") as f:
        f.write(pdf_bytes)

    pdf_url = f"/static/contratos/{nome_pdf}"
    titulo_doc = f"Contrato de Prestação de Serviços ({codigo}) - PDF"

    async with aiosqlite.connect(settings.DATABASE_URL) as db:
        await db.execute(
            """
            INSERT INTO contract_details (case_code, contract_pdf_url, updated_at)
            VALUES (?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(case_code) DO UPDATE SET
                contract_pdf_url = excluded.contract_pdf_url,
                updated_at = CURRENT_TIMESTAMP
            """,
            (codigo, pdf_url)
        )
        cur_f = await db.execute(
            "SELECT id FROM case_files WHERE case_code = ? AND file_url = ?",
            (codigo, pdf_url)
        )
        existente_f = await cur_f.fetchone()
        if existente_f:
            await db.execute(
                "UPDATE case_files SET file_title = ?, stage_label = ? WHERE id = ?",
                (titulo_doc, "Contrato", existente_f[0])
            )
        else:
            await db.execute(
                "INSERT INTO case_files (case_code, file_title, file_url, stage_label) VALUES (?, ?, ?, ?)",
                (codigo, titulo_doc, pdf_url, "Contrato")
            )
        await db.commit()

    return pdf_url
