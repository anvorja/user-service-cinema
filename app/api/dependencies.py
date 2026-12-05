# app/api/dependencies.py
import hmac

from fastapi import Depends, Header, HTTPException, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.core import redis_client, tokens
from app.models.user import User

security = HTTPBearer()


def verify_internal_token(x_internal_token: str = Header(None)) -> None:
    """
    Guard para rutas /internal/* consumidas por otros microservicios
    (hoy: admin-service). Ver INTERNAL_SERVICE_TOKEN en config.py.
    """
    expected = settings.INTERNAL_SERVICE_TOKEN
    if not expected or not x_internal_token or not hmac.compare_digest(x_internal_token, expected):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid internal token")


def get_current_token(
    credentials: HTTPAuthorizationCredentials = Depends(security),
) -> str:
    return credentials.credentials


def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(security),
    db: Session = Depends(get_db),
) -> User:
    credentials_exception = HTTPException(
        status.HTTP_401_UNAUTHORIZED,
        "Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    token = credentials.credentials

    if redis_client.is_blacklisted(token):
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "Token has been invalidated. Please login again.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    claims = tokens.access_claims(token)
    if claims is None:
        raise credentials_exception
    user_email: str = claims["sub"]

    user = db.query(User).filter(User.email == user_email, User.is_active == True).first()
    if not user:
        raise credentials_exception
    return user
