import os
import re
import hashlib
import base64
import hmac
import json
import time
from dotenv import load_dotenv
from fastapi import APIRouter, HTTPException, Depends
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from pydantic import BaseModel, Field, field_validator
from database import find_one, insert_one, update_one, DuplicateEmailError

load_dotenv()

_is_production = os.getenv("ENVIRONMENT", "").lower() in {"production", "prod"}
SECRET_KEY = os.getenv("JWT_SECRET", "")
if not SECRET_KEY:
    if _is_production:
        raise RuntimeError("JWT_SECRET must be set in production")
    SECRET_KEY = "local-development-only-change-before-deploy"
if _is_production and len(SECRET_KEY) < 32:
    raise RuntimeError("JWT_SECRET must contain at least 32 characters in production")


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _decode_b64url(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def _create_jwt(payload: dict) -> str:
    header = _b64url(json.dumps({"alg": "HS256", "typ": "JWT"}).encode())
    body = _b64url(json.dumps(payload, separators=(",", ":")).encode())
    signing_input = f"{header}.{body}".encode()
    signature = _b64url(hmac.new(SECRET_KEY.encode(), signing_input, hashlib.sha256).digest())
    return f"{header}.{body}.{signature}"


def _decode_jwt(token: str) -> dict:
    parts = token.split(".")
    if len(parts) != 3:
        raise ValueError("Invalid JWT")
    header = json.loads(_decode_b64url(parts[0]))
    if header.get("alg") != "HS256" or header.get("typ") != "JWT":
        raise ValueError("Unsupported JWT header")
    signing_input = f"{parts[0]}.{parts[1]}".encode()
    expected = _b64url(hmac.new(SECRET_KEY.encode(), signing_input, hashlib.sha256).digest())
    if not hmac.compare_digest(expected, parts[2]):
        raise ValueError("Invalid signature")
    payload = json.loads(_decode_b64url(parts[1]))
    if not isinstance(payload.get("exp"), (int, float)) or payload["exp"] <= time.time():
        raise ValueError("Token expired")
    if not payload.get("sub"):
        raise ValueError("Missing subject")
    return payload


router = APIRouter(prefix="/api/auth", tags=["auth"])
security = HTTPBearer(auto_error=False)


def _hash_password(password: str) -> str:
    salt = os.urandom(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 600000)
    return base64.b64encode(salt + dk).decode()


def _verify_password(password: str, stored: str) -> bool:
    try:
        raw = base64.b64decode(stored, validate=True)
        if len(raw) != 48:
            return False
        salt, expected = raw[:16], raw[16:]
        actual = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 600000)
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False


def _normalize_email(value: str) -> str:
    return value.strip().lower()


class RegisterRequest(BaseModel):
    email: str
    password: str = Field(min_length=10, max_length=256)

    @field_validator("email")
    @classmethod
    def validate_email(cls, value):
        value = _normalize_email(value)
        if len(value) > 254 or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", value):
            raise ValueError("Enter a valid email address")
        return value


class LoginRequest(BaseModel):
    email: str
    password: str = Field(min_length=1, max_length=256)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value):
        return _normalize_email(value)


class UserResponse(BaseModel):
    id: str
    email: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserResponse


def create_token(email: str) -> str:
    now = time.time()
    return _create_jwt({"sub": email, "iat": now, "exp": now + 86400 * 7})


async def get_current_user(credentials: HTTPAuthorizationCredentials | None = Depends(security)) -> dict:
    if credentials is None:
        raise HTTPException(401, "Authentication required", headers={"WWW-Authenticate": "Bearer"})
    token = credentials.credentials
    try:
        payload = _decode_jwt(token)
    except (ValueError, TypeError, KeyError, json.JSONDecodeError):
        raise HTTPException(401, "Invalid or expired token", headers={"WWW-Authenticate": "Bearer"})
    user = await find_one("users", {"email": payload["sub"]})
    if not user:
        raise HTTPException(401, "User not found")
    blacklist = user.get("tokens_blacklisted", [])
    if token in blacklist:
        raise HTTPException(401, "Token revoked")
    active_blacklist = []
    for revoked_token in blacklist:
        try:
            _decode_jwt(revoked_token)
            active_blacklist.append(revoked_token)
        except (ValueError, TypeError, KeyError, json.JSONDecodeError):
            continue
    if len(active_blacklist) != len(blacklist):
        await update_one("users", {"_id": user["_id"]}, {"tokens_blacklisted": active_blacklist})
    return user


@router.post("/register", response_model=TokenResponse)
async def register(req: RegisterRequest):
    existing = await find_one("users", {"email": req.email})
    if existing:
        raise HTTPException(409, "Email already registered")
    try:
        user = await insert_one("users", {
            "email": req.email,
            "password": _hash_password(req.password),
            "tokens_blacklisted": [],
        })
    except DuplicateEmailError:
        raise HTTPException(409, "Email already registered")
    token = create_token(req.email)
    return TokenResponse(access_token=token, user=UserResponse(id=user["_id"], email=user["email"]))


@router.post("/login", response_model=TokenResponse)
async def login(req: LoginRequest):
    user = await find_one("users", {"email": req.email})
    if not user or not _verify_password(req.password, user.get("password", "")):
        raise HTTPException(401, "Invalid email or password")
    token = create_token(req.email)
    return TokenResponse(access_token=token, user=UserResponse(id=user["_id"], email=user["email"]))


@router.post("/logout")
async def logout(credentials: HTTPAuthorizationCredentials | None = Depends(security)):
    user = await get_current_user(credentials)
    token = credentials.credentials
    blacklisted = [t for t in user.get("tokens_blacklisted", []) if t != token]
    blacklisted.append(token)
    await update_one("users", {"_id": user["_id"]}, {"tokens_blacklisted": blacklisted})
    return {"message": "Logged out"}


@router.get("/me", response_model=UserResponse)
async def me(user: dict = Depends(get_current_user)):
    return UserResponse(id=user["_id"], email=user["email"])
