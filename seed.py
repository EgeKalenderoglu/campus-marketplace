from app import app, seed_towson_community


if __name__ == "__main__":
    with app.app_context():
        seed_towson_community()
    print("Communities seeded successfully.")
