from typing import Literal

from pydantic import BaseModel, Field, EmailStr

# Pydantic schemas = the shape of data going IN (request bodies) and OUT
# (responses) of the API. FastAPI validates every request body against them
# and answers 422 Unprocessable Entity automatically when it doesn't match.
# Models (models.py) describe the DATABASE; schemas describe the API.


class UserCreate(BaseModel):
    username: str = Field(min_length=3, max_length=50)
    # 8..64: a minimum for security; a maximum so nobody sends a huge string
    # to the (deliberately slow) password hasher.
    password: str = Field(min_length=8, max_length=64)
    email: EmailStr  # validated as a real email format (needs email-validator)


class ProfileCreate(BaseModel):
    # Literal: only these four strings are accepted; anything else -> 422.
    platform: Literal["codeforces", "leetcode", "atcoder", "github"]
    # Letters, digits, _ . - only: blocks empty handles, spaces, and things like
    # "a;b" (Codeforces user.info treats ";" as "several handles").
    handle: str = Field(min_length=1, max_length=50, pattern=r"^[A-Za-z0-9_.-]+$")


class UserLogin(BaseModel):
    email: EmailStr
    password: str  # no length rule here: a wrong password should just be 401


class UserOut(BaseModel):
    # Response model: only id and username are sent back. hashed_password and
    # email never leave the server, even though the User object has them.

    id: int
    username: str

    # Lets Pydantic read attributes from an SQLAlchemy object (user.id),
    # not only from a dict (user["id"]).
    model_config = {"from_attributes": True}


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"  # tells the client to send "Authorization: Bearer <token>"
