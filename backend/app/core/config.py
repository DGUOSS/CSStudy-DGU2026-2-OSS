from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]


def _to_psycopg(url: str) -> str:
    """Neon이 주는 postgresql:// 주소를 SQLAlchemy psycopg3 드라이버 주소로 바꾼다."""
    if url.startswith("postgresql://"):
        url = url.replace("postgresql://", "postgresql+psycopg://", 1)
    # psycopg는 channel_binding 파라미터를 그대로 받는다. 추가 처리 없음.
    return url


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=BACKEND_DIR / ".env", extra="ignore")

    database_url: str = "sqlite:///./dev.db"
    database_url_unpooled: str = ""
    jwt_secret: str = "dev-secret-change-me"
    jwt_expire_hours: int = 24 * 7
    # 배포(https)에서는 true. 로컬 http 개발에서는 false여야 쿠키가 저장된다.
    cookie_secure: bool = False
    max_upload_mb: int = 30
    # Claude API (오개념 만들기, 서술형 채점, 결과 요약). 없으면 그 기능만 꺼진다
    anthropic_api_key: str = ""
    # 비용 원칙: 기본은 Haiku. 서술형 채점만 Sonnet(11/20 비교: 틀린 내용이 섞인 답을 Haiku는 1점 후하게 줌)
    llm_model: str = "claude-haiku-5-5"
    grade_model: str = "claude-sonnet-5-5"
    # 문제 생성도 Haiku(비용). 다시 풀기 단계가 풀이 과정을 길게 요구하면 Haiku가 거절해서(11/28)
    # 그 단계는 근거만 짧게 받도록 바꿨다(generation.SolverBrief)
    qgen_model: str = "claude-haiku-5-5"
    # 동국대 계정(Google 워크스페이스) 로그인. 클라이언트 ID가 없으면 버튼이 안 보인다
    google_client_id: str = ""
    school_email_domain: str = "dgu.ac.kr"
    # 학교 계정으로 로그인하면 관리자가 되는 이메일(쉼표로 구분)
    admin_emails: str = ""

    @property
    def db_url(self) -> str:
        return _to_psycopg(self.database_url)

    @property
    def migration_db_url(self) -> str:
        return _to_psycopg(self.database_url_unpooled or self.database_url)


settings = Settings()
