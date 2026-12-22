"""Configuration of the application's database engine."""

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.database import build_engine

_SECRET = "someone@example.test"


async def _error_message(environment):
    engine = build_engine(environment)
    try:
        async with engine.connect() as connection:
            with pytest.raises(DBAPIError) as error:
                await connection.execute(
                    text("SELECT * FROM no_such_table WHERE email = :email"),
                    {"email": _SECRET},
                )
        return str(error.value)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize("environment", ["production", "staging"])
async def test_errors_do_not_contain_bound_values(environment):
    message = await _error_message(environment)
    assert "no_such_table" in message
    assert _SECRET not in message


@pytest.mark.asyncio
async def test_errors_show_bound_values_in_development():
    assert _SECRET in await _error_message("development")
