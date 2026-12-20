"""Phase 0 smoke tests: package import and settings load."""

from zomato_reco import __version__
from zomato_reco.config import Settings, get_settings


def test_package_version() -> None:
    assert __version__ == "0.1.0"


def test_settings_defaults() -> None:
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
    )
    assert settings.candidate_limit == 15
    assert settings.result_limit == 5
    assert settings.budget_low_max == 400
    assert settings.budget_medium_max == 800
    assert settings.llm_base_url == "https://api.groq.com/openai/v1"
    assert settings.llm_model == "openai/gpt-oss-120b"
    assert settings.llm_configured is False


def test_get_settings_cached() -> None:
    a = get_settings()
    b = get_settings()
    assert a is b
