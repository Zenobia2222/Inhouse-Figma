from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Optional

import jwt
from fastapi import Cookie, Depends, Header, HTTPException, Response, status

from app.config import settings
from app.schemas import UserInfo


_SAFE_USERNAME_RE = re.compile(r"^[a-zA-Z0-9._-]{1,64}$")


def validate_ldap_username_format(username: str) -> str:
    cleaned = username.strip()
    if not _SAFE_USERNAME_RE.match(cleaned):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="域账号格式不正确，仅支持字母、数字、点、下划线和连字符",
        )
    return cleaned


def _authenticate_real_ldap(username: str, password: str) -> Optional[tuple[str, str]]:
    """
    Enterprise AD LDAP two-step Search + Bind authentication (M2):
    1. If `auth_ldap_bind_dn` is configured: bind as service account -> search real user DN
       under `auth_ldap_user_search_base` using escaped filter -> second bind as user DN.
    2. Otherwise fallback to direct DN template bind (`ldap_user_dn_template`).
    Returns (ldap_username, display_name) on success, None on failure.
    """
    server_uri = (settings.auth_ldap_server_uri or "").strip() or (settings.ldap_server or "").strip()
    if not server_uri:
        return None
    try:
        from ldap3 import ALL, SUBTREE, Connection, Server
        from ldap3.utils.conv import escape_filter_chars

        if server_uri.startswith(("ldap://", "ldaps://")):
            server = Server(server_uri, get_info=ALL)
        else:
            server = Server(
                server_uri,
                port=settings.ldap_port,
                use_ssl=settings.ldap_use_ssl,
                get_info=ALL,
            )

        user_dn: Optional[str] = None
        display_name = username

        if settings.auth_ldap_bind_dn and settings.auth_ldap_user_search_base:
            # Step 1: Service account Bind + Search real user DN
            svc_conn = Connection(
                server,
                user=settings.auth_ldap_bind_dn,
                password=settings.auth_ldap_bind_password,
                auto_bind=True,
                receive_timeout=5,
            )
            safe_u = escape_filter_chars(username)
            raw_filter = settings.auth_ldap_user_search_filter.replace("%(user)s", "{username}")
            search_filter = raw_filter.format(username=safe_u)
            attrs = [settings.auth_ldap_attr_display_name, "cn", "mail"]
            svc_conn.search(
                search_base=settings.auth_ldap_user_search_base,
                search_filter=search_filter,
                search_scope=SUBTREE,
                attributes=attrs,
                size_limit=2,
            )
            if len(svc_conn.entries) == 1:
                entry = svc_conn.entries[0]
                user_dn = str(entry.entry_dn)
                dn_attr = getattr(entry, settings.auth_ldap_attr_display_name, None)
                cn_attr = getattr(entry, "cn", None)
                if dn_attr and str(dn_attr):
                    display_name = str(dn_attr)
                elif cn_attr and str(cn_attr):
                    display_name = str(cn_attr)
            svc_conn.unbind()
            if not user_dn:
                return None
        else:
            user_dn = settings.ldap_user_dn_template.format(username=username)

        # Step 2: Bind with real user DN + user password
        user_conn = Connection(server, user=user_dn, password=password, auto_bind=True, receive_timeout=5)
        user_conn.unbind()
        return (username, display_name)
    except Exception:
        # Never expose raw LDAP exception stacks to frontend (US-01)
        return None


def authenticate_ldap(username: str, password: str) -> UserInfo:
    username = validate_ldap_username_format(username)
    if not password:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="域账号或密码错误，请检查后重试")

    ldap_active = settings.auth_ldap_enabled or settings.ldap_mode in ("ldap", "hybrid")
    has_server = bool((settings.auth_ldap_server_uri or "").strip() or (settings.ldap_server or "").strip())

    if ldap_active and has_server:
        matched = _authenticate_real_ldap(username, password)
        if matched:
            uid, dname = matched
            return UserInfo(ldap_username=uid, display_name=dname, auth_mode="ldap")
        if settings.auth_ldap_enabled or settings.ldap_mode == "ldap":
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="域账号或密码错误，请确认公司 LDAP 凭据")

    # Mock / Hybrid fallback directory for local dev & demo
    users = settings.parsed_mock_users
    if username in users:
        expected_pwd, display_name = users[username]
        if password == expected_pwd:
            return UserInfo(ldap_username=username, display_name=display_name, auth_mode="mock")

    raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="域账号或密码错误，请检查后重试")


def create_session_token(user: UserInfo) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": user.ldap_username,
        "name": user.display_name,
        "mode": user.auth_mode,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(hours=settings.jwt_expire_hours)).timestamp()),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def decode_session_token(token: str) -> UserInfo:
    try:
        payload = jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
        sub = payload.get("sub")
        if not sub or not _SAFE_USERNAME_RE.match(str(sub)):
            raise ValueError("Invalid subject")
        return UserInfo(
            ldap_username=str(sub),
            display_name=str(payload.get("name") or sub),
            auth_mode=str(payload.get("mode") or settings.ldap_mode),
        )
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="登录会话已失效，请重新登录",
        )


def set_session_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        key=settings.cookie_name,
        value=token,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        max_age=settings.jwt_expire_hours * 3600,
        path="/",
    )


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(key=settings.cookie_name, path="/")


def get_current_user(
    proto_session: Optional[str] = Cookie(default=None, alias=settings.cookie_name),
    authorization: Optional[str] = Header(default=None),
) -> UserInfo:
    token: Optional[str] = proto_session
    if not token and authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="未登录或会话已过期，请使用公司 LDAP 账号登录",
        )
    return decode_session_token(token)
