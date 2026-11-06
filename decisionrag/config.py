import os
from pathlib import Path

from dotenv import dotenv_values


def load_api_key(env_file: Path = Path(".env")) -> str:
    key = os.environ.get("OPENROUTER_API_KEY")
    if key is None:
        key = dotenv_values(env_file, interpolate=False).get("OPENROUTER_API_KEY")
    if not key or not key.strip():
        raise ValueError(
            f"Set OPENROUTER_API_KEY in the environment or copy .env.example to {env_file} and fill it in."
        )
    return key.strip()
