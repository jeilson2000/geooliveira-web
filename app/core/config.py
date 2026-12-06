from pydantic_settings import BaseSettings

class Settings(BaseSettings):
    APP_NAME: str = "GeOOliveira - Engenharia & Perícias"
    ADMIN_TOKEN: str = "teste123"
    GOOGLE_DRIVE_ROOT_FOLDER_ID: str = ""
    GOOGLE_SERVICE_ACCOUNT_JSON: str = ""
    DATABASE_URL: str = "geooliveira.db"

    class Config:
        env_file = ".env"

settings = Settings()
