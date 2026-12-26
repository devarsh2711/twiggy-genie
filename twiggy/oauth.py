"""OAuth 2.1 for assistants that connect by signing in (claude.ai, ChatGPT) and cannot send a fixed
bearer token. The SDK serves the endpoints and checks PKCE; this class only stores things.

Whichever way a client connects, it ends up with a row in the same `tokens` table.
"""

import secrets

from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    OAuthAuthorizationServerProvider,
    RefreshToken,
    construct_redirect_uri,
)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken

from . import auth, config
from .db import OAuthClient, OAuthRequest, now, session
from .errors import TwiggyError

REQUEST_TTL = 600


class TwiggyAuthProvider(OAuthAuthorizationServerProvider[AuthorizationCode, RefreshToken, AccessToken]):
    async def load_access_token(self, token: str) -> AccessToken | None:
        with session() as s:
            row = auth.find_token(s, token)
            if row is None or row.kind == "web":  # a browser session is not an MCP credential
                return None
            return AccessToken(
                token=token,
                client_id=row.kind,
                scopes=[],
                expires_at=int(row.expires_at),
                subject=row.user_id,
            )

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        with session() as s:
            row = s.get(OAuthClient, client_id)
            return OAuthClientInformationFull.model_validate(row.data) if row else None

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        with session() as s:
            s.add(OAuthClient(client_id=client_info.client_id, data=client_info.model_dump(mode="json")))

    async def authorize(self, client: OAuthClientInformationFull, params: AuthorizationParams) -> str:
        """Park the request and send the browser to our consent page."""
        request_id = secrets.token_urlsafe(24)
        with session() as s:
            s.add(
                OAuthRequest(
                    id=request_id,
                    client_id=client.client_id,
                    params=params.model_dump(mode="json"),
                    expires_at=now() + REQUEST_TTL,
                )
            )
        return f"{config.PUBLIC_URL}/?allow={request_id}"

    async def load_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: str
    ) -> AuthorizationCode | None:
        with session() as s:
            row = s.get(OAuthRequest, authorization_code)
            if row is None or row.user_id is None or row.client_id != client.client_id:
                return None
            return AuthorizationCode(
                code=row.id,
                client_id=row.client_id,
                scopes=row.params.get("scopes") or [],
                expires_at=row.expires_at,
                code_challenge=row.params["code_challenge"],
                redirect_uri=row.params["redirect_uri"],
                redirect_uri_provided_explicitly=row.params["redirect_uri_provided_explicitly"],
                resource=row.params.get("resource"),
                subject=row.user_id,
            )

    async def exchange_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: AuthorizationCode
    ) -> OAuthToken:
        with session() as s:
            row = s.get(OAuthRequest, authorization_code.code)
            token = auth.issue_token(s, row.user_id, "oauth", client.client_name or "Connected app")
            s.delete(row)  # a code works once
        return OAuthToken(access_token=token, expires_in=auth.TOKEN_DAYS["oauth"] * auth.DAY)

    # No refresh tokens: when a connection expires the user signs in again.
    async def load_refresh_token(self, client, refresh_token: str) -> None:
        return None

    async def exchange_refresh_token(self, client, refresh_token, scopes) -> OAuthToken:
        raise NotImplementedError

    async def revoke_token(self, token) -> None:
        with session() as s:
            auth.revoke_token(s, token.token)


def pending_request(request_id: str) -> dict:
    """What the consent page shows: which app is asking, and where it will send the user."""
    with session() as s:
        row = s.get(OAuthRequest, request_id)
        if row is None or row.user_id or row.expires_at < now():
            raise TwiggyError("UNKNOWN_REQUEST", "This connection request has expired. Start again.", 404)
        client = s.get(OAuthClient, row.client_id)
        return {
            "app": client.data.get("client_name") or "An unnamed app",
            "redirects_to": row.params["redirect_uri"],
        }


def approve(request_id: str, user_id: str) -> str:
    """Turn the parked request into a one-time code. Returns where to send the browser."""
    pending_request(request_id)
    code = secrets.token_urlsafe(32)
    with session() as s:
        row = s.get(OAuthRequest, request_id)
        # A new row: the request id has been in URLs, so it must not double as the code.
        s.add(OAuthRequest(id=code, client_id=row.client_id, params=row.params, user_id=user_id, expires_at=now() + 60))
        redirect_uri, state = row.params["redirect_uri"], row.params.get("state")
        s.delete(row)
    return construct_redirect_uri(redirect_uri, code=code, state=state, iss=config.PUBLIC_URL)
