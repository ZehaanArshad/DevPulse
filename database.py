from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, declarative_base

from config import DATABASE_URL

# The engine owns the connection pool to PostgreSQL. Created once, at import time,
# and shared by the whole app (opening a new DB connection per request is slow).
engine= create_engine(DATABASE_URL)

# A factory: SessionLocal() gives a new Session (one "conversation" with the DB:
# queries, add(), commit()) bound to the engine above.
SessionLocal = sessionmaker(bind=engine)

# Parent class for our models (models.py). Every class that inherits from Base is
# registered in Base.metadata, which Alembic compares against the real database.
Base = declarative_base()


# FastAPI dependency: routes write `db: Session = Depends(get_db)`.
# `yield` hands the session to the route; the code after it runs when the
# request is finished, so the session is ALWAYS closed, even if the route raised.
def get_db():
    db = SessionLocal()

    try:
        yield db
    finally:
        db.close()

