from pydantic import BaseModel, field_validator
from functools import lru_cache
import os

class Settings(BaseModel):
    port: int = int(os.getenv("PORT", "8000"))
    allowed_origins: list[str] = os.getenv("ALLOWED_ORIGINS", "http://localhost:8080").split(",")
    
    # OpenAI Configuration
    openai_api_key: str | None = os.getenv("OPENAI_API_KEY")
    openai_model: str = os.getenv("OPENAI_MODEL", "gpt-5")
    openai_api_base: str = os.getenv("OPENAI_API_BASE", "https://api.openai.com/v1")
    openai_timeout_seconds: int = int(os.getenv("OPENAI_TIMEOUT_SECONDS", "30"))
    
    # Gemini Configuration
    gemini_api_key: str | None = os.getenv("GEMINI_API_KEY")
    gemini_model: str = os.getenv("GEMINI_MODEL", "gemini-1.5-flash")
    gemini_api_base: str = os.getenv("GEMINI_API_BASE", "https://generativelanguage.googleapis.com/v1beta")
    gemini_timeout_seconds: int = int(os.getenv("GEMINI_TIMEOUT_SECONDS", "30"))
    
    # LLM selection: auto | gemini | openai
    llm_provider: str = os.getenv("LLM_PROVIDER", "OPENAI")
    
    # Redis Configuration
    redis_url: str = os.getenv("REDIS_URL", "redis://localhost:6379/0")
    
    # Toggle TTS usage without code changes
    tts_enabled: bool = os.getenv("TTS_ENABLED", "true").lower() in ("1", "true", "yes")
    
    # Google Cloud Text-to-Speech Configuration
    google_tts_language_code: str = os.getenv("GOOGLE_TTS_LANGUAGE_CODE", "en-IN")
    google_tts_voice_name: str = os.getenv("GOOGLE_TTS_VOICE_NAME", "en-IN-Standard-B")  # Use Neural2 or Journey voices
    google_tts_gender: str = os.getenv("GOOGLE_TTS_GENDER", "male")  # male, female, neutral
    google_tts_sample_rate: int = int(os.getenv("GOOGLE_TTS_SAMPLE_RATE", "24000"))
    
    # Enhanced TTS Parameters for more natural speech
    google_tts_speaking_rate: float = float(os.getenv("GOOGLE_TTS_SPEAKING_RATE", "0.9"))  # 0.25 to 4.0
    google_tts_pitch: float = float(os.getenv("GOOGLE_TTS_PITCH", "5.0"))  # -20.0 to 20.0 semitones
    google_tts_volume_gain_db: float = float(os.getenv("GOOGLE_TTS_VOLUME_GAIN_DB", "0.0"))  # -96.0 to 16.0 dB
    google_tts_effects_profile_id: str = os.getenv("GOOGLE_TTS_EFFECTS_PROFILE_ID", "telephony-class-application")  # Audio profile
    
    # SSML Enhancement Settings
    google_tts_use_ssml: bool = os.getenv("GOOGLE_TTS_USE_SSML", "true").lower() in ("1", "true", "yes")
    google_tts_add_breaks: bool = os.getenv("GOOGLE_TTS_ADD_BREAKS", "true").lower() in ("1", "true", "yes")
    google_tts_emphasize_keywords: bool = os.getenv("GOOGLE_TTS_EMPHASIZE_KEYWORDS", "false").lower() in ("1", "true", "yes")
    
    # Google Cloud credentials
    google_application_credentials: str | None = os.getenv("GOOGLE_APPLICATION_CREDENTIALS")
    
    # Enable LLM-managed state/dialogue
    llm_stateful_enabled: bool = os.getenv("LLM_STATEFUL_ENABLED", "false").lower() in ("1", "true", "yes")
    
    # Enable multi-agent (manager + state agents) orchestration
    llm_multi_agent_enabled: bool = os.getenv("LLM_MULTI_AGENT_ENABLED", "true").lower() in ("1", "true", "yes")

    @field_validator("allowed_origins", mode="before")
    @classmethod
    def _strip(cls, v):
        return [i.strip() for i in v] if isinstance(v, list) else v

@lru_cache
def get_settings() -> "Settings":
    return Settings()