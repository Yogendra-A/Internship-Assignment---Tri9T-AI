"""
Central place for settings. Everything is overridable via a .env file
(see .env.example) so nothing sensitive is hard-coded.
"""
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env")

    database_url: str = "sqlite:///./tri9t.db"
    generations_store_path: str = "./generations_store.json"

    groq_api_key: str = ""
    groq_model: str = "llama-3.1-70b-versatile"

    llm_max_retries: int = 2  # total attempts = 1 + this


settings = Settings()
