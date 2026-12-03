import pytest
from sqlalchemy import create_engine, event, inspect, text

from app import db, enable_sqlite_foreign_keys
from migrate_db import migrate_database


@pytest.mark.parametrize("has_category", [False, True])
def test_upgrade_preserves_existing_accounts_and_listings(tmp_path, has_category):
    engine = create_engine(f"sqlite:///{tmp_path / 'legacy.db'}")
    event.listen(engine, "connect", enable_sqlite_foreign_keys)
    with engine.begin() as connection:
        connection.exec_driver_sql("""
            CREATE TABLE user (
                id INTEGER PRIMARY KEY, username VARCHAR(80) NOT NULL UNIQUE,
                email VARCHAR(120) NOT NULL UNIQUE, password_hash VARCHAR(255) NOT NULL
            )
        """)
        connection.exec_driver_sql("""
            CREATE TABLE listing (
                id INTEGER PRIMARY KEY, title VARCHAR(100) NOT NULL,
                description TEXT NOT NULL, price FLOAT NOT NULL
            )
        """)
        connection.exec_driver_sql("INSERT INTO user VALUES (7, 'legacy', 'legacy@example.edu', 'old-hash')")
        connection.exec_driver_sql("INSERT INTO listing VALUES (9, 'Desk', 'Wood', 18)")
        if has_category:
            connection.exec_driver_sql("ALTER TABLE listing ADD COLUMN category VARCHAR(50) NOT NULL DEFAULT 'Other'")
            connection.exec_driver_sql("UPDATE listing SET category = 'Furniture' WHERE id = 9")

    for _ in range(2):
        migrate_database(engine, db.metadata)

    with engine.connect() as connection:
        inspector = inspect(connection)
        for table in db.metadata.sorted_tables:
            assert set(table.columns.keys()) == {
                column["name"] for column in inspector.get_columns(table.name)
            }
        expected_category = "Furniture" if has_category else "Other"
        assert connection.execute(text(
            "SELECT id, title, description, price, category, status, user_id FROM listing"
        )).one() == (9, "Desk", "Wood", 18, expected_category, "Available", None)
        assert connection.execute(text(
            "SELECT id, username, email, password_hash, is_verified, verification_attempts FROM user"
        )).one() == (7, "legacy", "legacy@example.edu", "old-hash", 0, 0)
        assert connection.exec_driver_sql("PRAGMA foreign_key_check").all() == []
        assert connection.exec_driver_sql("PRAGMA integrity_check").scalar() == "ok"

    engine.dispose()
