from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    database_url: str
    jwt_secret: str
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 30
    refresh_token_expire_days: int = 7

    minio_endpoint: str | None = None
    minio_access_key: str | None = None
    minio_secret_key: str | None = None
    minio_bucket: str | None = None

    storage_backend: str = "minio"  # "minio" or "r2" — switches which backend get_storage_backend() returns

    r2_account_id: str | None = None
    r2_access_key: str | None = None
    r2_secret_key: str | None = None
    r2_bucket: str | None = None

    max_upload_size_mb: int = 20

    anthropic_api_key: str | None = None

    resend_api_key: str | None = None
    frontend_url: str = "http://localhost:3000"

    voyage_api_key: str | None = None
    
    redis_url: str | None = None

    ask_limit_per_minute: int = 5
    ask_limit_per_hour: int = 30
    max_question_chars: int = 1000
    max_index_chars: int = 2_000_000
    auto_index_max_bytes: int = 1_000_000  # bigger uploads are indexed via the Index button
    index_batch_size: int = 64
    auth_limit_per_ip_per_hour: int = 30

    ai_enabled: bool = True
    hybrid_enabled: bool = True
    ai_require_verified_email: bool = False  # flip on in Render when ready
    ask_limit_per_day: int = 100
    rerank_enabled: bool = True
    rerank_model: str = "rerank-2.5-lite"
    rerank_candidates: int = 40
    whole_doc_max_chunks: int = 40  # documents up to this many chunks are sent whole, no ranking
    min_similarity: float = 0.28  # below this best-match score, answer "nothing relevant" without calling the LLM

    llm_answer_model: str = "claude-haiku-4-5-20251001"
    llm_summary_model: str = "claude-sonnet-5-5"

    llm_extract_model: str = "claude-haiku-4-5-20251001"  # cheap; forced tool schema keeps output structured
    extract_max_input_chars: int = 120_000  # only this much of a document is analysed

    extract_window_chars: int = 20_000   # size of one section sent to the AI
    extract_max_windows: int = 40        # safety cap: at most ~1.2M characters per document
    extract_workers: int = 4             # sections processed at the same time

    llm_compare_model: str = "claude-sonnet-5-5"
    compare_max_chars_per_doc: int = 60_000

    llm_agent_model: str = "claude-sonnet-5-5"
    agent_max_steps: int = 8
    agent_token_budget: int = 120_000
    agent_tool_result_chars: int = 6_000
    research_limit_per_hour: int = 3

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


settings = Settings()