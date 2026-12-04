from app import database as db
from app.main import app

try:
    db.init_db()
except Exception:
    pass
