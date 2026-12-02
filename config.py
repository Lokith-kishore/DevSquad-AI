"""
DevSquad AI - Application Configuration
LLM backend: Groq (Llama / Qwen models)
"""
import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

BASE_DIR = Path(__file__).parent.resolve()


class Config:
    # Flask
    SECRET_KEY = os.getenv("FLASK_SECRET_KEY", "devsquad-dev-secret-change-in-prod")
    DEBUG = os.getenv("FLASK_DEBUG", "false").lower() == "true"
    PORT = int(os.getenv("FLASK_PORT", "5001"))

    # Groq API (hosts Llama / Qwen models)
    GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
    GROQ_MODEL = os.getenv("GROQ_MODEL", "qwen/qwen3.8-27b")

    # Agent tuning
    MAX_ITERATIONS = int(os.getenv("MAX_ITERATIONS", "15"))
    EXECUTION_TIMEOUT = int(os.getenv("EXECUTION_TIMEOUT", "60"))
    MAX_DEBUG_CYCLES = int(os.getenv("MAX_DEBUG_CYCLES", "3"))

    # Workspace — all generated project files land here
    WORKSPACE_DIR = BASE_DIR / os.getenv("WORKSPACE_DIR", "workspace")

    # Database
    DATABASE_PATH = BASE_DIR / os.getenv("DATABASE_PATH", "database/devsquad.db")

    # Docker execution backend
    USE_DOCKER = os.getenv("USE_DOCKER", "false").lower() == "true"
    DOCKER_IMAGE = os.getenv("DOCKER_IMAGE", "python:3.11-slim")
    DOCKER_MEMORY = os.getenv("DOCKER_MEMORY", "256m")
    DOCKER_CPUS = os.getenv("DOCKER_CPUS", "0.5")

    @classmethod
    def validate(cls):
        errors = []
        if not cls.GROQ_API_KEY:
            errors.append("GROQ_API_KEY is not set. Add it to your .env file.")
        cls.WORKSPACE_DIR.mkdir(parents=True, exist_ok=True)
        cls.DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)
        return errors
