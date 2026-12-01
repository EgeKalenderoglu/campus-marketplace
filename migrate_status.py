from sqlalchemy import inspect, text
from app import app, db

with app.app_context():
    columns = [
        column["name"]
        for column in inspect(db.engine).get_columns("listing")
    ]

    if "status" not in columns:
        with db.engine.begin() as connection:
            connection.execute(
                text("""
                    ALTER TABLE listing
                    ADD COLUMN status VARCHAR(20) NOT NULL DEFAULT 'Available'
                """)
            )

        print("Status column added successfully!")
    else:
        print("Status column already exists!")