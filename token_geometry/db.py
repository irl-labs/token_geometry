from __future__ import annotations

import os
from typing import TypedDict

from dotenv import find_dotenv, load_dotenv
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine


class PostgresEnv(TypedDict):
    user: str
    password: str
    host: str
    port: str
    dbname: str
    schema: str


def load_pg_env() -> PostgresEnv:
    """Load Postgres env vars from .env (if found) without overriding existing env."""
    load_dotenv(find_dotenv(usecwd=True), override=False)
    return {
        "user": os.environ.get("POSTGRES_USERNAME", "postgres"),
        "password": os.environ.get("POSTGRES_PASSWORD", "postgres"),
        "host": os.environ.get("POSTGRES_IPADDRESS", "localhost"),
        "port": os.environ.get("POSTGRES_PORT", "5432"),
        "dbname": os.environ.get("POSTGRES_DBNAME", "energy"),
        "schema": os.environ.get("POSTGRES_SCHEMA", "solar"),
    }


def create_pg_engine() -> Engine:
    """Create SQLAlchemy engine from env."""
    cfg = load_pg_env()
    url = f"postgresql+psycopg2://{cfg['user']}:{cfg['password']}@{cfg['host']}:{cfg['port']}/{cfg['dbname']}"
    return create_engine(url, future=True)
