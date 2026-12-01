
from sqlalchemy import inspect, text
from app import app, db

with app.app_context():
    db.create_all()

    columns = [
        column["name"]
        for column in inspect(db.engine).get_columns("listing")
    ]

    if "user_id" not in columns:
        with db.engine.begin() as connection:
            connection.execute(
                text("""
                    ALTER TABLE listing
                    ADD COLUMN user_id INTEGER REFERENCES user(id)
                """)
            )
        print("Database updated successfully!")
    else:
        print("Database already updated!")
