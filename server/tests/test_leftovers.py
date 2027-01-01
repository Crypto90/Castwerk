"""What earlier versions left behind and nobody needs any more."""

from castwerk.app import create_app
from castwerk.db import Database


async def test_the_sessions_and_checks_of_instagram_stories(config):
    left = config.profiles_dir / "7" / "instagrapi.json"
    left.parent.mkdir(parents=True)
    left.write_text("{}")
    db = Database(config.db_path)
    brand = db.insert("brands", name="Marke", created_at="now")
    for says in ("The sign-in works. More cannot be checked here, because this goes through the interface of the phone app.", "Fine"):
        account = db.insert("accounts", brand_id=brand, platform="instagram", label="Instagram", created_at="now")
        for kind, message in (("story", says), ("reel", "Fine")):
            db.insert("checks", account_id=account, post_type=kind, status="passed", message=message)
    db.close()
    app = create_app(config)
    async with app.router.lifespan_context(app):
        assert not left.exists() and left.parent.exists()
        rows = app.state.publisher.db.all("SELECT account_id, post_type FROM checks ORDER BY id")
        assert [(row["account_id"], row["post_type"]) for row in rows] == [(1, "reel"), (2, "story"), (2, "reel")]
