"""Tests for application configuration and security settings."""

from unittest.mock import patch

import pytest
from pydantic import ValidationError

from app.core.config import EmailConfig, Settings, YamlConfig


def build_yaml_config(*, email_backend: str = "console") -> YamlConfig:
    """Build a minimal YAML config for settings tests."""
    return YamlConfig(email=EmailConfig(backend=email_backend))


class TestJWTSecretValidation:
    """Test JWT_SECRET security validation."""

    def test_jwt_secret_validation_fails_on_empty_string(self):
        """Test that empty JWT_SECRET raises ValueError."""
        with pytest.raises(ValueError) as exc_info:
            Settings(JWT_SECRET="")
        assert "JWT_SECRET is required" in str(exc_info.value)

    def test_jwt_secret_validation_fails_on_whitespace(self):
        """Test that whitespace-only JWT_SECRET raises ValueError."""
        with pytest.raises(ValueError) as exc_info:
            Settings(JWT_SECRET="   ")
        assert "JWT_SECRET is required" in str(exc_info.value)

    def test_jwt_secret_validation_succeeds_with_valid_secret(self):
        """Test that valid JWT_SECRET works."""
        settings = Settings(JWT_SECRET="test-secret-key-abc123")
        assert settings.JWT_SECRET == "test-secret-key-abc123"

    def test_jwt_secret_validation_succeeds_with_strong_secret(self):
        """Test that strong JWT_SECRET works."""
        strong_secret = "a" * 32  # 32 character secret
        settings = Settings(JWT_SECRET=strong_secret)
        assert settings.JWT_SECRET == strong_secret

    @patch("app.core.config.logger")
    def test_jwt_secret_validation_logs_critical_error(self, mock_logger):
        """Test that empty JWT_SECRET logs critical error."""
        with pytest.raises(ValueError):
            Settings(JWT_SECRET="")

        # Verify critical log was called
        mock_logger.critical.assert_called_once()
        call_args = mock_logger.critical.call_args[0][0]
        assert "JWT_SECRET is empty" in call_args
        assert "Set JWT_SECRET in .env file" in call_args

    def test_jwt_secret_rejects_placeholder_in_production(self):
        """Test that placeholder JWT_SECRET is rejected outside development."""
        with pytest.raises(ValueError) as exc_info:
            Settings(
                JWT_SECRET="dev-secret-change-in-production",
                environment="production",
            )
        assert "cannot be a default placeholder" in str(exc_info.value)

    def test_jwt_secret_allows_placeholder_in_development(self):
        """Test that placeholder JWT_SECRET is allowed when ENVIRONMENT=development."""
        settings = Settings(
            JWT_SECRET="dev-secret-change-in-production",
            environment="development",
        )
        assert settings.JWT_SECRET == "dev-secret-change-in-production"


class TestCORSConfiguration:
    """Test CORS configuration validation."""

    def test_cors_origins_string_conversion(self):
        """Test CORS_ORIGINS converts list to string."""
        settings = Settings(
            JWT_SECRET="test-secret",
            CORS_ORIGINS=["http://localhost:3000", "http://localhost:8080"],
        )
        assert isinstance(settings.CORS_ORIGINS, str)
        assert "http://localhost:3000" in settings.CORS_ORIGINS

    def test_cors_origins_list_parsing(self):
        """Test get_cors_origins_list() parses string correctly."""
        settings = Settings(
            JWT_SECRET="test-secret",
            CORS_ORIGINS="http://localhost:3000,http://localhost:8080",
        )
        origins = settings.get_cors_origins_list()
        assert len(origins) == 2
        assert "http://localhost:3000" in origins
        assert "http://localhost:8080" in origins


class TestDatabaseConfiguration:
    """Test database configuration."""

    def test_database_url_can_be_set(self):
        """Test DATABASE_URL can be configured."""
        db_url = "postgresql+asyncpg://user:pass@localhost:5432/testdb"
        settings = Settings(JWT_SECRET="test-secret", DATABASE_URL=db_url)
        assert settings.DATABASE_URL == db_url

    def test_old_database_url_optional(self):
        """Test OLD_DATABASE_URL is optional."""
        # Create settings without specifying OLD_DATABASE_URL
        # Note: May be loaded from .env if present, so just check it's nullable
        settings = Settings(JWT_SECRET="test-secret", OLD_DATABASE_URL=None)
        assert settings.OLD_DATABASE_URL is None


class TestYAMLConfiguration:
    """Test YAML configuration loading."""

    def test_pagination_defaults(self):
        """Test pagination configuration has sensible defaults."""
        settings = Settings(JWT_SECRET="test-secret")
        assert settings.pagination.default_page_size == 20
        assert settings.pagination.max_page_size == 1000

    def test_external_apis_vep_defaults(self):
        """Test VEP API configuration has expected defaults."""
        settings = Settings(JWT_SECRET="test-secret")
        assert "ensembl.org" in settings.external_apis.vep.base_url
        assert settings.external_apis.vep.timeout_seconds > 0

    def test_external_apis_pubmed_defaults(self):
        """Test PubMed API configuration has expected defaults."""
        settings = Settings(JWT_SECRET="test-secret")
        assert "ncbi.nlm.nih.gov" in settings.external_apis.pubmed.base_url
        assert settings.external_apis.pubmed.timeout_seconds > 0

    def test_rate_limiting_defaults(self):
        """Test rate limiting configuration has sensible defaults."""
        settings = Settings(JWT_SECRET="test-secret")
        assert settings.rate_limiting.api.requests_per_second > 0
        assert settings.rate_limiting.vep.requests_per_second > 0
        assert settings.rate_limiting.pubmed.requests_per_second_with_key > 0

    def test_legacy_property_aliases(self):
        """Test legacy property aliases work for backward compatibility."""
        settings = Settings(JWT_SECRET="test-secret")
        # These legacy properties should map to YAML config
        assert settings.JWT_ALGORITHM == settings.security.jwt_algorithm
        assert (
            settings.ACCESS_TOKEN_EXPIRE_MINUTES
            == settings.security.access_token_expire_minutes
        )
        assert settings.VEP_API_BASE_URL == settings.external_apis.vep.base_url


class TestRedisFallbackConfiguration:
    """Test Redis fallback configuration contract."""

    def test_redis_fallback_defaults_enabled_in_development(self):
        """Development defaults to allowing in-memory Redis fallback."""
        with patch(
            "app.core.config.load_yaml_config",
            lambda: build_yaml_config(email_backend="console"),
        ):
            settings = Settings(
                JWT_SECRET="test-secret",
                ADMIN_PASSWORD="test-admin-password",
                environment="development",
                AUTH_COOKIE_SECURE=False,
                enable_dev_auth=False,
                _env_file=None,
            )
        assert settings.ALLOW_REDIS_FALLBACK is True

    def test_redis_fallback_defaults_disabled_in_production(self):
        """Production defaults to disallowing in-memory Redis fallback."""
        with patch(
            "app.core.config.load_yaml_config",
            lambda: build_yaml_config(email_backend="smtp"),
        ):
            settings = Settings(
                JWT_SECRET="0123456789abcdef" * 4,
                ADMIN_PASSWORD="test-admin-password",
                environment="production",
                AUTH_COOKIE_SECURE=True,
                SMTP_HOST="smtp.example.test",
                SMTP_USERNAME="smtp-user",
                SMTP_PASSWORD="smtp-password",
                enable_dev_auth=False,
                _env_file=None,
            )
        assert settings.ALLOW_REDIS_FALLBACK is False

    def test_redis_fallback_cannot_be_enabled_in_production(self):
        """Production must refuse startup when Redis fallback is explicitly enabled."""
        with patch(
            "app.core.config.load_yaml_config",
            lambda: build_yaml_config(email_backend="smtp"),
        ):
            with pytest.raises(ValidationError, match="ALLOW_REDIS_FALLBACK"):
                Settings(
                    JWT_SECRET="0123456789abcdef" * 4,
                    ADMIN_PASSWORD="test-admin-password",
                    environment="production",
                    AUTH_COOKIE_SECURE=True,
                    SMTP_HOST="smtp.example.test",
                    SMTP_USERNAME="smtp-user",
                    SMTP_PASSWORD="smtp-password",
                    ALLOW_REDIS_FALLBACK=True,
                    enable_dev_auth=False,
                    _env_file=None,
                )


def _production_settings(**overrides) -> Settings:
    """Build otherwise valid production settings."""
    values = {
        "JWT_SECRET": "0123456789abcdef" * 4,
        "ADMIN_PASSWORD": "a-strong-unique-password",
        "environment": "production",
        "AUTH_COOKIE_SECURE": True,
        "SMTP_HOST": "smtp.example.test",
        "SMTP_USERNAME": "smtp-user",
        "SMTP_PASSWORD": "smtp-password",
        "enable_dev_auth": False,
        "_env_file": None,
    }
    with patch(
        "app.core.config.load_yaml_config",
        lambda: build_yaml_config(email_backend="smtp"),
    ):
        return Settings(**(values | overrides))


class TestProductionSecrets:
    """Values published in this repository must not protect a real site."""

    @pytest.mark.parametrize("environment", ["staging", "production"])
    @pytest.mark.parametrize(
        ("overrides", "message"),
        [
            (
                {"JWT_SECRET": "CHANGE_ME_GENERATE_WITH_OPENSSL_RAND_HEX_32"},
                "placeholder",
            ),
            ({"JWT_SECRET": "change_me_" + "x" * 40}, "placeholder"),
            ({"JWT_SECRET": "x" * 31}, "at least 32"),
            ({"ADMIN_PASSWORD": "CHANGE_ME_IMMEDIATELY"}, "ADMIN_PASSWORD"),
            ({"ADMIN_PASSWORD": "Admin"}, "ADMIN_PASSWORD"),
        ],
    )
    def test_placeholder_is_refused(self, environment, overrides, message):
        """The app does not start, and says why."""
        with pytest.raises(ValidationError, match=message):
            _production_settings(environment=environment, **overrides)

    def test_strong_values_are_accepted(self):
        """The guard does not get in the way of a correct setup."""
        assert _production_settings().environment == "production"

    def test_development_accepts_the_example_file(self):
        """Copying the example must still work for local development."""
        settings = _production_settings(
            environment="development",
            JWT_SECRET="CHANGE_ME_TO_SECURE_RANDOM_STRING",
            ADMIN_PASSWORD="admin",
        )
        assert settings.environment == "development"

    def test_rejected_secret_is_not_printed(self):
        """The error ends up in container logs."""
        with pytest.raises(ValidationError) as error:
            _production_settings(JWT_SECRET="my-real-but-short-secret")
        assert "my-real-but-short-secret" not in str(error.value)


def test_blank_csrf_cookie_domain_is_unset():
    """Compose passes unset variables as empty strings."""
    assert _production_settings(CSRF_COOKIE_DOMAIN="").CSRF_COOKIE_DOMAIN is None
    domain = _production_settings(CSRF_COOKIE_DOMAIN="hnf1b.org").CSRF_COOKIE_DOMAIN
    assert domain == "hnf1b.org"
