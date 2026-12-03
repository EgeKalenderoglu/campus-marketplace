from  app import app, db, Community

SCHOOLS = [
    {
        "name": "Towson University",
        "slug": "towson",
        "email_domain": "students.towson.edu",
        "description": "Official campus community for Towson students.",
        "logo_path": "assets/towson.png",
    },
]


def seed_communities():
  with app.app_context():
    for school in SCHOOLS:
      exists = Community.query.filter_by(
          email_domain=school["email_domain"]
      ).first()
      if not exists:
        db.session.add(Community(**school))
    db.session.commit()
    print("Communities seeded successfully!")


if __name__ == "__main__":
  seed_communities()
