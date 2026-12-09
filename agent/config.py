"""
Configuration management for Grocery Agent.

Supports three configuration sources (in priority order):
1. Environment variables (highest priority)
2. .env file (if exists)
3. Built-in defaults (lowest priority)

Usage:
    from agent.config import config
    model_path = config.MODEL_PATH
"""

import logging
import os
from pathlib import Path

# Try to load from .env file
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass  # python-dotenv not installed, use env vars only

# Repo root, so data files land in the same place no matter where Python is run from.
REPO_ROOT = Path(__file__).resolve().parent.parent


class Config:
    """Base configuration with sensible defaults."""

    # ============ LLM Settings ============
    # MLX loads local model directories, not individual GGUF files.
    MODEL_PATH = os.getenv("MODEL_PATH", "./models/llama-3-8b-instruct-mlx")
    LLM_TEMPERATURE = float(os.getenv("LLM_TEMPERATURE", "0.7"))
    LLM_MAX_TOKENS = int(os.getenv("LLM_MAX_TOKENS", "1024"))

    # ============ Eval Judge ============
    # Gemma 4 E4B beat Llama 3 8B as judge on 37 hand-labeled plans (35/37 vs 29/37).
    # It writes its reasoning before the JSON verdict, so it needs a large token budget.
    JUDGE_MODEL_PATH = os.getenv("JUDGE_MODEL_PATH", "./models/gemma-4-e4b-it-4bit")
    JUDGE_MAX_TOKENS = int(os.getenv("JUDGE_MAX_TOKENS", "2048"))

    # ============ Meal Plan Rules ============
    # How many times the agent sends an invalid meal plan back to the model for correction.
    MAX_REPAIR_ATTEMPTS = int(os.getenv("MAX_REPAIR_ATTEMPTS", "2"))

    # ============ Recipe Retrieval ============
    # Show the model real recipes that fit the user's diet and pantry (agent/recipes.py).
    USE_RECIPE_RETRIEVAL = os.getenv("USE_RECIPE_RETRIEVAL", "true").lower() in ("true", "1", "yes")
    RECIPES_FILE = os.getenv("RECIPES_FILE", str(REPO_ROOT / "data" / "recipes.jsonl"))
    # At most this many recipes per meal type the user asked for (about 40 prompt tokens each).
    RECIPES_PER_MEAL_TYPE = int(os.getenv("RECIPES_PER_MEAL_TYPE", "4"))

    # ============ Data Storage Settings ============
    PANTRY_FILE = os.getenv("PANTRY_FILE", str(REPO_ROOT / "data" / "pantry.json"))
    MEMORY_FILE = os.getenv("MEMORY_FILE", str(REPO_ROOT / "memory" / "conversation.json"))

    # ============ Logging Settings ============
    LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO")
    LOG_FORMAT = "%(asctime)s - %(name)s - %(levelname)s - %(message)s"

    # ============ Application Settings ============
    APP_NAME = "Grocery Agent"
    APP_VERSION = "1.0.0"

    @classmethod
    def validate(cls) -> bool:
        """Validate the local MLX model directory."""
        model_path = Path(os.path.expanduser(cls.MODEL_PATH))
        if not model_path.is_dir():
            raise FileNotFoundError(
                f"MLX model directory not found: {model_path}. "
                "Convert or download an MLX model into this directory."
            )
        if not (model_path / "config.json").is_file():
            raise FileNotFoundError(f"Missing MLX model config: {model_path / 'config.json'}")
        if not list(model_path.glob("model*.safetensors")):
            raise FileNotFoundError(f"Missing MLX safetensors weights in: {model_path}")

        # Ensure directories exist
        Path(cls.PANTRY_FILE).parent.mkdir(parents=True, exist_ok=True)
        Path(cls.MEMORY_FILE).parent.mkdir(parents=True, exist_ok=True)

        return True

    @classmethod
    def to_dict(cls) -> dict:
        """Return config as dictionary (for logging/debugging)."""
        return {
            k: v for k, v in cls.__dict__.items()
            if not k.startswith("_") and k.isupper()
        }


class DevelopmentConfig(Config):
    """Development configuration with verbose logging."""
    LOG_LEVEL = "DEBUG"


class ProductionConfig(Config):
    """Production configuration with minimal logging."""
    LOG_LEVEL = "INFO"


class TestingConfig(Config):
    """Testing configuration with small/fast model."""
    MODEL_PATH = os.getenv("MODEL_PATH", "mlx-community/Llama-3-8B-Instruct-4bit")
    LLM_MAX_TOKENS = 256
    LOG_LEVEL = "DEBUG"


def get_config() -> Config:
    """
    Get appropriate configuration based on environment.

    Environment variable: ENV
    - "production" → ProductionConfig
    - "testing" → TestingConfig
    - default → DevelopmentConfig
    """
    env = os.getenv("ENV", "development").lower()

    configs = {
        "production": ProductionConfig,
        "prod": ProductionConfig,
        "testing": TestingConfig,
        "test": TestingConfig,
        "development": DevelopmentConfig,
        "dev": DevelopmentConfig,
    }

    config_class = configs.get(env, DevelopmentConfig)
    return config_class()


# Default config instance
config = get_config()

# Setup logging with config
logging.basicConfig(
    level=getattr(logging, config.LOG_LEVEL),
    format=config.LOG_FORMAT
)

logger = logging.getLogger(__name__)
logger.debug(f"Loaded {config.__class__.__name__} configuration")
logger.debug(f"Model: {config.MODEL_PATH}")
logger.debug(f"Log level: {config.LOG_LEVEL}")
