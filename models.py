from sqlalchemy import Column, Integer, String, ForeignKey, BigInteger

from database import Base
from sqlalchemy.orm import relationship


# ORM model = a Python class mapped to a table. One User object = one row of "users".
# Changing a model does NOT change the database: we generate an Alembic migration
# (alembic revision --autogenerate) and apply it (alembic upgrade head).
class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True)
    username = Column(String, unique=True, nullable=False)
    # One user -> many profiles. back_populates links it to Profile.user (both
    # directions stay in sync). cascade "all,delete-orphan": deleting a user also
    # deletes their profiles, so no profile is left pointing at a missing user.
    profiles = relationship(
        "Profile", back_populates="user", cascade="all,delete-orphan"
    )
    # Nullable: users who sign up with Google/GitHub have no password.
    # We store only the Argon2 HASH, never the password itself.
    hashed_password = Column(String, nullable=True)
    # GitHub user ids can exceed 32-bit int range, hence BigInteger.
    # unique: one GitHub account can belong to only one DevPulse user.
    github_id = Column(BigInteger, unique=True, nullable=True)
    # index=True: login looks users up by email, so an index makes that fast.
    email = Column(String, nullable=True, unique=True, index=True)
    # Google's "sub" (subject) claim: a stable string id for the Google account.
    google_id = Column(String, unique=True, nullable=True)


class Profile(Base):
    __tablename__ = "profiles"

    id = Column(Integer, primary_key=True)
    # Foreign key: every profile must belong to an existing user (DB enforces it).
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    platform = Column(String, nullable=False)  # "codeforces" | "leetcode" | "atcoder" | "github"
    handle = Column(String, nullable=False)    # the username on that platform
    user = relationship("User", back_populates="profiles")
