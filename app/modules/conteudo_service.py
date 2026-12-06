import os
import uuid
import aiosqlite
from app.core.config import settings

PORTFOLIO_DIR = "app/static/img/portfolio"
NOTICIAS_DIR = "app/static/img/noticias"

SERVICOS_CATALOGO = [
    {
        "slug": "execucao-de-obras",
        "titulo": "Execução de Obras",
        "resumo": "Gestão técnica de obra, acompanhamento de equipes, materiais e qualidade construtiva.",
        "descricao_completa": "Acompanhamento executivo de obras residenciais, comerciais e corporativas, com controle de etapas, conformidade com projetos e normas técnicas, e emissão de relatórios técnicos periódicos."
    },
    {
        "slug": "projetos-arquitetonicos-estruturais-e-instalacoes",
        "titulo": "Projetos Arquitetônicos, Estruturais e Instalações",
        "resumo": "Elaboração de projetos integrados com clareza executiva e compatibilização de disciplinas.",
        "descricao_completa": "Desenvolvimento e compatibilização de projetos arquitetônicos, estruturais e de instalações prediais, com foco em viabilidade técnica, clareza construtiva e otimização."
    },
    {
        "slug": "laudos-tecnicos-e-vistorias",
        "titulo": "Laudos Técnicos e Vistorias",
        "resumo": "Vistorias cautelares, de entrega, patologias construtivas e emissão de laudos técnicos.",
        "descricao_completa": "Inspeções técnicas detalhadas, identificação de manifestações patológicas, vistorias de vizinhança/cautelares e elaboração de laudos fundamentados."
    },
    {
        "slug": "avaliacao-de-imoveis",
        "titulo": "Avaliação de Imóveis",
        "resumo": "Determinação técnica do valor de mercado ou de locação de imóveis urbanos e rurais.",
        "descricao_completa": "Avaliação mercadológica e técnica de imóveis urbanos e rurais com metodologia fundamentada para compra, venda, garantia, inventário ou fins judiciais."
    },
    {
        "slug": "pericias-judiciais-e-assistencia",
        "titulo": "Perícias Judiciais e Assistência",
        "resumo": "Atuação técnica em processos judiciais e extrajudiciais, formulação de quesitos e pareceres.",
        "descricao_completa": "Atuação como perito ou assistente técnico em demandas de engenharia civil, análise documental e de campo, formulação de quesitos e manifestações técnicas."
    },
    {
        "slug": "aprovacoes-alvaras-e-regularizacao",
        "titulo": "Aprovações, Alvarás e Regularização",
        "resumo": "Tramitação documental e técnica para licenciamento de obras, alvarás e regularizações.",
        "descricao_completa": "Organização técnica de documentação e projetos para aprovação em órgãos competentes, obtenção de alvarás, licenças e regularização de edificações."
    }
]

def get_servico_por_slug(slug: str):
    for s in SERVICOS_CATALOGO:
        if s["slug"] == slug:
            return s
    return None

async def init_conteudo_db():
    os.makedirs(PORTFOLIO_DIR, exist_ok=True)
    os.makedirs(NOTICIAS_DIR, exist_ok=True)
    async with aiosqlite.connect(settings.DATABASE_URL) as db:
        await db.execute('''
            CREATE TABLE IF NOT EXISTS service_report_photos (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                service_slug TEXT NOT NULL,
                title TEXT NOT NULL,
                caption TEXT DEFAULT '',
                image_url TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        await db.execute('''
            CREATE TABLE IF NOT EXISTS news_posts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                summary TEXT DEFAULT '',
                content TEXT NOT NULL,
                image_url TEXT DEFAULT '',
                published_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        await db.execute('''
            CREATE TABLE IF NOT EXISTS site_social_links (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                instagram TEXT DEFAULT '',
                linkedin TEXT DEFAULT '',
                tiktok TEXT DEFAULT '',
                youtube TEXT DEFAULT '',
                whatsapp_url TEXT DEFAULT 'https://wa.me/5561995586640',
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        await db.execute('''
            INSERT OR IGNORE INTO site_social_links (id, instagram, linkedin, youtube, tiktok, whatsapp_url)
            VALUES (1, '', '', '', '', 'https://wa.me/5561995586640')
        ''')
        await db.commit()

async def add_service_photo(service_slug: str, title: str, caption: str, filename: str, content: bytes):
    if not get_servico_por_slug(service_slug):
        raise ValueError("Área de serviço inválida.")
    ext = os.path.splitext(filename or "foto.png")[1].lower()
    if ext not in {".png", ".jpg", ".jpeg", ".webp"}:
        ext = ".png"
    nome_arquivo = f"{service_slug}_{uuid.uuid4().hex[:10]}{ext}"
    caminho_completo = os.path.join(PORTFOLIO_DIR, nome_arquivo)
    with open(caminho_completo, "wb") as f:
        f.write(content)
    image_url = f"/static/img/portfolio/{nome_arquivo}"
    async with aiosqlite.connect(settings.DATABASE_URL) as db:
        await db.execute(
            "INSERT INTO service_report_photos (service_slug, title, caption, image_url) VALUES (?, ?, ?, ?)",
            (service_slug, title.strip() or "Registro de Serviço", caption.strip(), image_url)
        )
        await db.commit()

async def list_service_photos(service_slug: str):
    async with aiosqlite.connect(settings.DATABASE_URL) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            "SELECT * FROM service_report_photos WHERE service_slug = ? ORDER BY id DESC",
            (service_slug,)
        )
        return [dict(r) for r in await cur.fetchall()]

async def delete_service_photo(photo_id: int):
    async with aiosqlite.connect(settings.DATABASE_URL) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT image_url FROM service_report_photos WHERE id = ?", (photo_id,))
        row = await cur.fetchone()
        if row and row["image_url"].startswith("/static/img/portfolio/"):
            local_p = row["image_url"].lstrip("/")
            if os.path.isfile(local_p):
                try:
                    os.remove(local_p)
                except OSError:
                    pass
        await db.execute("DELETE FROM service_report_photos WHERE id = ?", (photo_id,))
        await db.commit()

async def add_news_post(title: str, summary: str, content: str, filename: str = "", content_bytes: bytes = b""):
    image_url = ""
    if content_bytes and filename:
        ext = os.path.splitext(filename)[1].lower()
        if ext not in {".png", ".jpg", ".jpeg", ".webp"}:
            ext = ".png"
        nome_arquivo = f"noticia_{uuid.uuid4().hex[:10]}{ext}"
        caminho_completo = os.path.join(NOTICIAS_DIR, nome_arquivo)
        with open(caminho_completo, "wb") as f:
            f.write(content_bytes)
        image_url = f"/static/img/noticias/{nome_arquivo}"

    async with aiosqlite.connect(settings.DATABASE_URL) as db:
        await db.execute(
            "INSERT INTO news_posts (title, summary, content, image_url) VALUES (?, ?, ?, ?)",
            (title.strip(), summary.strip(), content.strip(), image_url)
        )
        await db.commit()

async def list_news_posts():
    async with aiosqlite.connect(settings.DATABASE_URL) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM news_posts ORDER BY id DESC")
        return [dict(r) for r in await cur.fetchall()]

async def delete_news_post(post_id: int):
    async with aiosqlite.connect(settings.DATABASE_URL) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT image_url FROM news_posts WHERE id = ?", (post_id,))
        row = await cur.fetchone()
        if row and row["image_url"] and row["image_url"].startswith("/static/img/noticias/"):
            local_p = row["image_url"].lstrip("/")
            if os.path.isfile(local_p):
                try:
                    os.remove(local_p)
                except OSError:
                    pass
        await db.execute("DELETE FROM news_posts WHERE id = ?", (post_id,))
        await db.commit()


async def get_social_links() -> dict:
    async with aiosqlite.connect(settings.DATABASE_URL) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT instagram, linkedin, youtube, tiktok, whatsapp_url FROM site_social_links WHERE id = 1")
        row = await cur.fetchone()
        if not row:
            return {"instagram": "", "linkedin": "", "youtube": "", "tiktok": "", "whatsapp_url": "https://wa.me/5561995586640"}
        return dict(row)

async def update_social_links(instagram: str, linkedin: str, youtube: str, tiktok: str, whatsapp_url: str):
    async with aiosqlite.connect(settings.DATABASE_URL) as db:
        await db.execute(
            '''
            UPDATE site_social_links
            SET instagram = ?, linkedin = ?, youtube = ?, tiktok = ?, whatsapp_url = ?, updated_at = CURRENT_TIMESTAMP
            WHERE id = 1
            ''',
            (instagram.strip(), linkedin.strip(), youtube.strip(), tiktok.strip(), whatsapp_url.strip())
        )
        await db.commit()
