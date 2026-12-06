import io
import json
import os
import re
import uuid
from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseUpload
from app.core.config import settings

SCOPES = ["https://www.googleapis.com/auth/drive"]
UPLOAD_DIR = "uploaded_files"

def _get_drive_client():
    if not settings.GOOGLE_SERVICE_ACCOUNT_JSON or not settings.GOOGLE_DRIVE_ROOT_FOLDER_ID:
        return None
    creds_info = json.loads(settings.GOOGLE_SERVICE_ACCOUNT_JSON)
    creds = service_account.Credentials.from_service_account_info(creds_info, scopes=SCOPES)
    return build("drive", "v3", credentials=creds)

def _safe_filename(filename: str) -> str:
    base = os.path.basename(filename or "arquivo")
    cleaned = re.sub(r"[^A-Za-z0-9._-]", "_", base)
    return cleaned or "arquivo"

def delete_local_uploaded_file(file_url: str):
    if not file_url or "/api/chat/download/" not in file_url:
        return
    stored_name = os.path.basename(file_url.split("/api/chat/download/", 1)[1])
    full_path = os.path.abspath(os.path.join(UPLOAD_DIR, stored_name))
    base_dir = os.path.abspath(UPLOAD_DIR)
    if full_path.startswith(base_dir) and os.path.isfile(full_path):
        try:
            os.remove(full_path)
        except Exception:
            pass

def get_or_create_client_folder(service, client_folder_name: str) -> str:
    parent_id = settings.GOOGLE_DRIVE_ROOT_FOLDER_ID
    safe_name = client_folder_name.replace("'", "").strip() or "Cliente_Anonimo"
    query = f"name = '{safe_name}' and '{parent_id}' in parents and mimeType = 'application/vnd.google-apps.folder' and trashed = false"
    results = service.files().list(q=query, fields="files(id, name)").execute()
    files = results.get("files", [])
    if files:
        return files[0]["id"]
    folder_metadata = {"name": safe_name, "mimeType": "application/vnd.google-apps.folder", "parents": [parent_id]}
    folder = service.files().create(body=folder_metadata, fields="id").execute()
    return folder.get("id")

def upload_file_to_drive(file_bytes: bytes, filename: str, content_type: str, client_label: str) -> dict:
    safe_name = _safe_filename(filename)
    os.makedirs(UPLOAD_DIR, exist_ok=True)
    stored_name = f"{uuid.uuid4().hex[:10]}_{safe_name}"
    local_path = os.path.join(UPLOAD_DIR, stored_name)
    with open(local_path, "wb") as out:
        out.write(file_bytes)

    download_url = f"/api/chat/download/{stored_name}"

    service = _get_drive_client()
    if service:
        try:
            folder_id = get_or_create_client_folder(service, client_label)
            file_metadata = {"name": safe_name, "parents": [folder_id]}
            media = MediaIoBaseUpload(io.BytesIO(file_bytes), mimetype=content_type, resumable=True)
            uploaded = service.files().create(body=file_metadata, media_body=media, fields="id, name, webViewLink").execute()
            if uploaded.get("webViewLink"):
                download_url = uploaded["webViewLink"]
        except Exception:
            pass

    return {"id": stored_name, "name": safe_name, "webViewLink": download_url}
