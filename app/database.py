from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from app.config import settings

# Neon may suspend compute after idle time. Ping only when the app really needs
# a connection so stale pooled connections recover cleanly after scale-to-zero.
engine = create_engine(settings.database_url, pool_pre_ping=True)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


class Base(DeclarativeBase):
    pass


def get_db():
    """Generador de sesiones reutilizable por servicios o integraciones futuras."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
