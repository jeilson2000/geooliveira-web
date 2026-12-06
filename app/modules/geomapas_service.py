import json
import os
import urllib.request
import aiosqlite
from app.core.config import settings

MALHAS_DIR = "data/malhas_ibge"

CIDADES_PADRAO = [
    ("5300108", "Brasília", "DF", -15.793889, -47.882778, 10),
    ("2929909", "Seabra", "BA", -12.416944, -41.771944, 11),
    ("5201108", "Anápolis", "GO", -16.328547, -48.953403, 11),
    ("2919553", "Luís Eduardo Magalhães", "BA", -12.096667, -45.786667, 11),
    ("2928109", "Santa Maria da Vitória", "BA", -13.391944, -44.191667, 11),
]

async def init_geomapas_db():
    os.makedirs(MALHAS_DIR, exist_ok=True)
    async with aiosqlite.connect(settings.DATABASE_URL) as db:
        await db.execute('''
            CREATE TABLE IF NOT EXISTS geo_cities (
                ibge_code TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                uf TEXT NOT NULL,
                center_lat REAL NOT NULL,
                center_lng REAL NOT NULL,
                default_zoom INTEGER DEFAULT 11
            )
        ''')
        await db.execute('''
            CREATE TABLE IF NOT EXISTS geo_layers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                city_ibge TEXT NOT NULL,
                name TEXT NOT NULL,
                color TEXT DEFAULT '#fbbf24',
                description TEXT DEFAULT '',
                is_public INTEGER DEFAULT 1,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        await db.execute('''
            CREATE TABLE IF NOT EXISTS geo_parcels (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                city_ibge TEXT NOT NULL,
                layer_id INTEGER NOT NULL,
                code TEXT NOT NULL,
                title TEXT NOT NULL,
                owner_or_ref TEXT DEFAULT '',
                area_m2 TEXT DEFAULT '',
                perimeter_m TEXT DEFAULT '',
                front_dim TEXT DEFAULT '',
                depth_dim TEXT DEFAULT '',
                estremas_json TEXT DEFAULT '{}',
                extra_fields_json TEXT DEFAULT '{}',
                geometry_json TEXT NOT NULL,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        await db.commit()

        for code, name, uf, lat, lng, zoom in CIDADES_PADRAO:
            await db.execute(
                '''INSERT OR IGNORE INTO geo_cities (ibge_code, name, uf, center_lat, center_lng, default_zoom)
                   VALUES (?, ?, ?, ?, ?, ?)''',
                (code, name, uf, lat, lng, zoom)
            )
        await db.commit()

        cur = await db.execute("SELECT COUNT(*) FROM geo_layers")
        row = await cur.fetchone()
        if row and row[0] == 0:
            for code, name, uf, _, _, _ in CIDADES_PADRAO:
                await db.execute(
                    "INSERT INTO geo_layers (city_ibge, name, color, description, is_public) VALUES (?, ?, ?, ?, 1)",
                    (code, "Lotes e Terrenos Cadastrados", "#fbbf24", f"Cadastro técnico de terrenos em {name}-{uf}")
                )
                await db.execute(
                    "INSERT INTO geo_layers (city_ibge, name, color, description, is_public) VALUES (?, ?, ?, ?, 1)",
                    (code, "Perícias, Vistorias e Avaliações", "#f97316", "Imóveis objeto de laudo técnico ou perícia")
                )
            await db.commit()

async def list_cities():
    async with aiosqlite.connect(settings.DATABASE_URL) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM geo_cities ORDER BY name ASC")
        return [dict(r) for r in await cur.fetchall()]

async def add_city(ibge_code: str, name: str, uf: str, center_lat: float, center_lng: float, default_zoom: int = 11):
    code = "".join(ch for ch in ibge_code if ch.isdigit())
    if len(code) != 7:
        raise ValueError("O código IBGE do município deve conter exatamente 7 dígitos.")
    async with aiosqlite.connect(settings.DATABASE_URL) as db:
        await db.execute(
            '''INSERT OR REPLACE INTO geo_cities (ibge_code, name, uf, center_lat, center_lng, default_zoom)
               VALUES (?, ?, ?, ?, ?, ?)''',
            (code, name.strip(), uf.strip().upper()[:2], float(center_lat), float(center_lng), int(default_zoom))
        )
        cur = await db.execute("SELECT COUNT(*) FROM geo_layers WHERE city_ibge = ?", (code,))
        if (await cur.fetchone())[0] == 0:
            await db.execute(
                "INSERT INTO geo_layers (city_ibge, name, color, description, is_public) VALUES (?, ?, ?, ?, 1)",
                (code, "Lotes e Terrenos Cadastrados", "#fbbf24", "Camada principal de terrenos")
            )
        await db.commit()

def fetch_city_boundary_geojson(ibge_code: str) -> dict:
    code = "".join(ch for ch in ibge_code if ch.isdigit())
    if len(code) != 7:
        raise ValueError("Código IBGE inválido.")
    os.makedirs(MALHAS_DIR, exist_ok=True)
    cache_path = os.path.join(MALHAS_DIR, f"{code}.json")
    if os.path.isfile(cache_path):
        with open(cache_path, "r", encoding="utf-8") as f:
            return json.load(f)

    url = f"https://servicodados.ibge.gov.br/api/v3/malhas/municipios/{code}?formato=application/vnd.geo+json&qualidade=intermediaria"
    req = urllib.request.Request(url, headers={"User-Agent": "GeOOliveira-GEOMapas/1.0"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = json.loads(resp.read().decode("utf-8"))

    with open(cache_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    return data

async def get_city_layers_and_parcels(city_ibge: str, is_admin: bool):
    async with aiosqlite.connect(settings.DATABASE_URL) as db:
        db.row_factory = aiosqlite.Row
        if is_admin:
            l_cur = await db.execute("SELECT * FROM geo_layers WHERE city_ibge = ? ORDER BY id ASC", (city_ibge,))
        else:
            l_cur = await db.execute("SELECT * FROM geo_layers WHERE city_ibge = ? AND is_public = 1 ORDER BY id ASC", (city_ibge,))
        layers = [dict(r) for r in await l_cur.fetchall()]
        allowed_ids = {l["id"] for l in layers}

        p_cur = await db.execute("SELECT * FROM geo_parcels WHERE city_ibge = ? ORDER BY id DESC", (city_ibge,))
        parcels = []
        for r in await p_cur.fetchall():
            item = dict(r)
            if item["layer_id"] not in allowed_ids:
                continue
            item["estremas"] = json.loads(item.pop("estremas_json") or "{}")
            item["extra_fields"] = json.loads(item.pop("extra_fields_json") or "{}")
            item["geometry"] = json.loads(item.pop("geometry_json"))
            parcels.append(item)

        return {"layers": layers, "parcels": parcels}

async def create_layer(city_ibge: str, name: str, color: str, description: str, is_public: int):
    async with aiosqlite.connect(settings.DATABASE_URL) as db:
        cur = await db.execute(
            "INSERT INTO geo_layers (city_ibge, name, color, description, is_public) VALUES (?, ?, ?, ?, ?)",
            (city_ibge, name.strip(), color.strip() or "#fbbf24", description.strip(), 1 if is_public else 0)
        )
        await db.commit()
        return cur.lastrowid

async def delete_layer(layer_id: int):
    async with aiosqlite.connect(settings.DATABASE_URL) as db:
        await db.execute("DELETE FROM geo_parcels WHERE layer_id = ?", (layer_id,))
        await db.execute("DELETE FROM geo_layers WHERE id = ?", (layer_id,))
        await db.commit()

async def save_parcel(data: dict) -> int:
    parcel_id = data.get("id")
    city_ibge = data["city_ibge"].strip()
    layer_id = int(data["layer_id"])
    code = data["code"].strip().upper()
    title = data["title"].strip()
    owner_or_ref = (data.get("owner_or_ref") or "").strip()
    area_m2 = str(data.get("area_m2") or "").strip()
    perimeter_m = str(data.get("perimeter_m") or "").strip()
    front_dim = str(data.get("front_dim") or "").strip()
    depth_dim = str(data.get("depth_dim") or "").strip()
    estremas_json = json.dumps(data.get("estremas") or {}, ensure_ascii=False)
    extra_fields_json = json.dumps(data.get("extra_fields") or {}, ensure_ascii=False)
    geometry_json = json.dumps(data["geometry"], ensure_ascii=False)

    async with aiosqlite.connect(settings.DATABASE_URL) as db:
        if parcel_id:
            await db.execute(
                '''UPDATE geo_parcels
                   SET layer_id = ?, code = ?, title = ?, owner_or_ref = ?,
                       area_m2 = ?, perimeter_m = ?, front_dim = ?, depth_dim = ?,
                       estremas_json = ?, extra_fields_json = ?, geometry_json = ?,
                       updated_at = CURRENT_TIMESTAMP
                   WHERE id = ?''',
                (layer_id, code, title, owner_or_ref, area_m2, perimeter_m, front_dim, depth_dim,
                 estremas_json, extra_fields_json, geometry_json, int(parcel_id))
            )
            await db.commit()
            return int(parcel_id)
        else:
            cur = await db.execute(
                '''INSERT INTO geo_parcels
                   (city_ibge, layer_id, code, title, owner_or_ref, area_m2, perimeter_m, front_dim, depth_dim, estremas_json, extra_fields_json, geometry_json)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                (city_ibge, layer_id, code, title, owner_or_ref, area_m2, perimeter_m, front_dim, depth_dim,
                 estremas_json, extra_fields_json, geometry_json)
            )
            await db.commit()
            return cur.lastrowid

async def delete_parcel(parcel_id: int):
    async with aiosqlite.connect(settings.DATABASE_URL) as db:
        await db.execute("DELETE FROM geo_parcels WHERE id = ?", (parcel_id,))
        await db.commit()
