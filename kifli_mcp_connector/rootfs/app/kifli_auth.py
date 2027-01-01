"""OAuth bejelentkezés a Rohlik Group MCP-hez + a hozzá tartozó ingress oldal.

A Rohlik Group 2026 októberében megszüntette az ``rhl-email`` / ``rhl-pass``
fejléces bejelentkezést; az MCP végpont azóta csak OAuth 2.1 (PKCE) tokent
fogad el. Az identity szerver kizárólag ``http://localhost:...`` visszahívási
címet enged dinamikusan regisztrált kliensnek, az add-on viszont a HA gépen,
böngésző nélkül fut – ezért a visszahívást nem tudjuk fogadni.

A megoldás: a bejelentkezés után a böngésző egy ``http://localhost:3334/...?code=...``
címre irányít (ami a felhasználó gépén "nem tölthető be"), ezt a címet a
felhasználó bemásolja az add-on ingress oldalán, mi pedig kinyerjük belőle a
kódot és a state-et. Innen az SDK ``OAuthClientProvider``-e viszi tovább
(token csere, tárolás, automatikus frissítés).

Minden napló a STDERR-re megy: a STDOUT az MCP stdio csatorna.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import html
import json
import logging
import os
import sys
import time
from collections.abc import AsyncGenerator, Awaitable, Callable
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
from mcp.client.auth import OAuthClientProvider, OAuthTokenError, TokenStorage
from mcp.client.auth.utils import (
    build_oauth_authorization_server_metadata_discovery_urls,
    build_protected_resource_metadata_discovery_urls,
    create_oauth_metadata_request,
    handle_auth_metadata_response,
    handle_protected_resource_response,
    issuers_match,
)
from mcp.shared.auth import (
    OAuthClientInformationFull,
    OAuthClientMetadata,
    OAuthMetadata,
    OAuthToken,
)
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import (
    HTMLResponse,
    JSONResponse,
    PlainTextResponse,
    RedirectResponse,
)
from starlette.routing import Route
from starlette.types import ASGIApp, Receive, Scope, Send

log = logging.getLogger("kifli.auth")

# A dinamikus kliensregisztráció csak localhost redirectet fogad el; a port
# tetszőleges, a 3334 az mcp-remote öröksége, így a régi leírások is stimmelnek.
REDIRECT_URI = "http://localhost:3334/oauth/callback"
SCOPE = "openid email roles offline_access"
CLIENT_NAME = "Home Assistant – Kifli MCP Connector"


class FileTokenStorage(TokenStorage):
    """Tokenek és kliensadatok JSON-ban, a HA add-on tartós /data könyvtárában."""

    def __init__(self, directory: Path) -> None:
        self.dir = directory
        self.dir.mkdir(parents=True, exist_ok=True)
        self._tokens = self.dir / "tokens.json"
        self._client = self.dir / "client.json"
        self._server = self.dir / "server.json"
        # set by AuthManager: the authorization server metadata the SDK currently knows
        self.metadata_source: Callable[[], OAuthMetadata | None] | None = None
        # set by AuthManager: the MCP endpoint the tokens are issued for, saved with them
        self.mcp_url: str | None = None

    def _read(self, path: Path) -> dict | None:
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def _write(self, path: Path, data: dict) -> None:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        with contextlib.suppress(OSError):
            tmp.chmod(0o600)
        tmp.replace(path)

    async def get_tokens(self) -> OAuthToken | None:
        data = self._read(self._tokens)
        if not data:
            return None
        # our own bookkeeping, not part of the token
        data.pop("expires_at", None)
        data.pop("mcp_url", None)
        return OAuthToken.model_validate(data)

    async def set_tokens(self, tokens: OAuthToken) -> None:
        data = tokens.model_dump(exclude_none=True)
        if tokens.expires_in:
            # the SDK does not keep the expiry across restarts – see KifliOAuthProvider._initialize
            data["expires_at"] = time.time() + tokens.expires_in
        if self.mcp_url:
            data["mcp_url"] = self.mcp_url
        self._write(self._tokens, data)
        metadata = self.metadata_source() if self.metadata_source else None
        if metadata is not None:
            # the authorization server's endpoints: needed to refresh the token after a restart
            self._write(self._server, metadata.model_dump(mode="json", exclude_none=True))

    def expires_at(self) -> float | None:
        """When the stored access token expires (epoch seconds); None if unknown."""
        value = (self._read(self._tokens) or {}).get("expires_at")
        return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None

    def tokens_mcp_url(self) -> str | None:
        """The MCP endpoint the stored tokens were issued for; None if saved before 2.2.1."""
        value = (self._read(self._tokens) or {}).get("mcp_url")
        return value if isinstance(value, str) else None

    def bind_tokens(self, mcp_url: str) -> None:
        """Records the endpoint of tokens saved before 2.2.1, leaving the token and its expiry as they are."""
        data = self._read(self._tokens)
        if data is not None:
            self._write(self._tokens, {**data, "mcp_url": mcp_url})

    def get_server_metadata(self) -> OAuthMetadata | None:
        data = self._read(self._server)
        try:
            return OAuthMetadata.model_validate(data) if data else None
        except ValueError:  # pydantic's ValidationError
            return None

    async def get_client_info(self) -> OAuthClientInformationFull | None:
        data = self._read(self._client)
        return OAuthClientInformationFull.model_validate(data) if data else None

    async def set_client_info(self, client_info: OAuthClientInformationFull) -> None:
        self._write(self._client, client_info.model_dump(exclude_none=True, mode="json"))

    def has_tokens(self) -> bool:
        return self._tokens.exists()

    def clear(self) -> None:
        for p in (self._tokens, self._client, self._server):
            with contextlib.suppress(FileNotFoundError):
                p.unlink()


class LoginCancelled(RuntimeError):
    """The sign-in in progress was abandoned by a logout."""


class LoginInterrupted(RuntimeError):
    """The sign-in ended without a token response (its request failed or was cancelled)."""


class KifliOAuthProvider(OAuthClientProvider):
    """Az SDK a scope-ot az MCP spec szerint a szerver által hirdetett listára
    (`openid email roles`) cseréli, ami kihagyja az ``offline_access``-t – az
    pedig kell ahhoz, hogy frissítő tokent kapjunk, és ne kelljen naponta újra
    bejelentkezni. A regisztrált kliens scope-ja tartalmazza, az identity
    szerver elfogadja, ezért az engedélykérés előtt visszatesszük."""

    # an instant in the past: "already expired" (0 or None would mean "never expires" to the SDK)
    _EXPIRED = 1.0
    # transport for the startup discovery of the authorization server; tests use a fake server
    discovery_transport: httpx.AsyncBaseTransport | None = None
    # told how a sign-in ended (None: tokens saved). A sign-in does not always run in
    # AuthManager.ensure_logged_in: when a token cannot be renewed, the SDK starts one inside
    # whichever request needed the token (e.g. the upstream session's), and only this sees it end.
    on_sign_in_done: Callable[[Exception | None], None] | None = None
    # counts logouts: tokens asked for before a logout must not be saved after it
    logout_count: Callable[[], int] = staticmethod(lambda: 0)
    # the task whose request runs the sign-in in progress, and the logout count when it began. Only the
    # flow holding the SDK's lock signs in or refreshes, so one of each is enough.
    _sign_in_task: asyncio.Task | None = None
    _sign_in_logouts = 0
    _refresh_logouts = 0

    def _sign_in_ended(self, error: Exception | None) -> None:
        self._sign_in_task = None
        if self.on_sign_in_done is not None:
            self.on_sign_in_done(error)

    async def _auth_flow(self, request: httpx.Request) -> AsyncGenerator[httpx.Request, httpx.Response]:
        """Drives the SDK's flow, to notice a sign-in that ends without a token response: the token
        request failed (e.g. a timeout; httpx then just closes the flow), or the request the sign-in
        ran in was cancelled. Otherwise the page would wait for its result for good."""
        flow = super()._auth_flow(request)
        try:
            outgoing = await flow.__anext__()
            while True:
                response = yield outgoing
                outgoing = await flow.asend(response)
        except StopAsyncIteration:
            return
        finally:
            try:
                await flow.aclose()
            finally:
                if self._sign_in_task is not None and self._sign_in_task is asyncio.current_task():
                    self._sign_in_ended(LoginInterrupted(
                        "A bejelentkezés megszakadt – indíts újat. / The sign-in was interrupted – start a new one."))

    async def _handle_token_response(self, response: httpx.Response) -> None:
        if self.logout_count() != self._sign_in_logouts:
            # logged out while the code was being exchanged: these tokens must not be saved
            self._sign_in_task = None
            raise LoginCancelled("Kijelentkezés a bejelentkezés közben / logged out during sign-in")
        try:
            await super()._handle_token_response(response)
        except Exception as ex:
            self._sign_in_ended(ex)
            raise
        self._sign_in_ended(None)

    async def _handle_refresh_response(self, response: httpx.Response) -> bool:
        if self.logout_count() != self._refresh_logouts:
            raise LoginCancelled("Kijelentkezés a token frissítése közben / logged out during the refresh")
        return await super()._handle_refresh_response(response)

    async def _perform_authorization_code_grant(self) -> tuple[str, str]:
        current = (self.context.client_metadata.scope or "").split()
        for extra in ("offline_access",):
            if extra not in current:
                current.append(extra)
        self.context.client_metadata.scope = " ".join(current)
        self._sign_in_task = asyncio.current_task()
        self._sign_in_logouts = self.logout_count()
        return await super()._perform_authorization_code_grant()

    async def _initialize(self) -> None:
        """The SDK loads the stored token after a restart, but not its expiry, so it treats the
        token as valid forever. Once the access token has expired the server answers 401, and on
        a 401 the SDK starts a full sign-in instead of using the refresh token – so every add-on
        restart (update, Home Assistant reboot) logged the user out. Restore the saved expiry; a
        token without one (saved by an older version) counts as expired, so the SDK refreshes it
        with the refresh token before the first request.

        The refresh also needs the authorization server's token endpoint: it comes from
        server.json here, or is looked up right before the refresh (see _refresh_token)."""
        await super()._initialize()
        storage = self.context.storage
        if self.context.current_tokens is None or not isinstance(storage, FileTokenStorage):
            return
        self.context.token_expiry_time = storage.expires_at() or self._EXPIRED
        if not self.context.oauth_metadata:
            self.context.oauth_metadata = storage.get_server_metadata()

    async def _refresh_token(self) -> httpx.Request:
        """The SDK learns the token endpoint only on a 401. Without it, it refreshes at
        <MCP server>/token, which fails, drops the token and asks for a new sign-in – after a
        restart, and also when a token expires while the add-on runs (2.1.2–2.2.1 restored the
        endpoint only if the token had already expired at start). So restore or look it up first;
        if the identity server cannot be reached, keep the sign-in and let the request fail, to
        be retried later, instead of sending the refresh token to the wrong place."""
        if not self.context.oauth_metadata:
            storage = self.context.storage
            stored = storage.get_server_metadata() if isinstance(storage, FileTokenStorage) else None
            self.context.oauth_metadata = stored or await self._discover_server_metadata()
        if not self.context.oauth_metadata:
            raise OAuthTokenError("Az identity szerver nem érhető el – a token frissítését később újra megpróbálja.")
        self._refresh_logouts = self.logout_count()
        return await super()._refresh_token()

    async def _discover_server_metadata(self) -> OAuthMetadata | None:
        """Protected resource metadata → authorization server → its metadata (RFC 9728, RFC 8414)."""
        try:
            async with httpx.AsyncClient(timeout=20, transport=self.discovery_transport) as client:
                prm = None
                for url in build_protected_resource_metadata_discovery_urls(None, self.context.server_url):
                    prm = await handle_protected_resource_response(await client.send(create_oauth_metadata_request(url)))
                    if prm is not None:
                        break
                if prm is None or not prm.authorization_servers:
                    return None
                auth_server = str(prm.authorization_servers[0])
                for url in build_oauth_authorization_server_metadata_discovery_urls(auth_server, self.context.server_url):
                    keep_trying, asm = await handle_auth_metadata_response(
                        await client.send(create_oauth_metadata_request(url)))
                    if asm is not None:
                        # the metadata must belong to the server the resource named (as the SDK checks)
                        return asm if issuers_match(str(asm.issuer), auth_server) else None
                    if not keep_trying:
                        break
        except httpx.HTTPError as ex:
            log.warning("Az identity szerver adatai nem érhetők el (%s) – a token frissítése most nem megy.", ex)
        return None


SIGN_IN_NOTIFICATION_ID = "kifli_mcp_sign_in"


async def notify_sign_in_needed(needed: bool) -> bool:
    """Shows (or dismisses) a persistent notification in Home Assistant: without it a sign-in that
    expired is noticed only when Assist answers that Kifli is unavailable. False: not delivered."""
    token = os.environ.get("SUPERVISOR_TOKEN")
    if not token:
        return True  # not running under the Supervisor: nothing to deliver to
    if needed:
        path = "persistent_notification/create"
        payload = {
            "notification_id": SIGN_IN_NOTIFICATION_ID,
            "title": "Kifli MCP – be kell jelentkezni",
            "message": (
                "A Kifli most nem érhető el az Assistból, mert be kell jelentkezni (pl. lejárt a mentett "
                "bejelentkezés). Nyisd meg a **Kifli MCP** oldalt az oldalsávban, és jelentkezz be.\n\n"
                "*EN:* Kifli is unavailable to Assist until you sign in: open the **Kifli MCP** panel "
                "in the sidebar."
            ),
        }
    else:
        path = "persistent_notification/dismiss"
        payload = {"notification_id": SIGN_IN_NOTIFICATION_ID}
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            resp = await client.post(f"http://supervisor/core/api/services/{path}",
                                     headers={"Authorization": f"Bearer {token}"}, json=payload)
            resp.raise_for_status()
    except httpx.HTTPError as ex:
        log.warning("A bejelentkezési értesítés nem ment át a Home Assistantnak (%s) – később újra.", ex)
        return False
    return True


class AuthManager:
    """Az OAuth folyamat állapota + a provider, amit az upstream kapcsolat használ."""

    def __init__(self, mcp_url: str, data_dir: Path) -> None:
        self.mcp_url = mcp_url
        self.storage = FileTokenStorage(data_dir / "oauth")
        self.auth_url: str | None = None  # amire a felhasználónak kattintania kell
        self.status = "init"  # init | needs_login | waiting_code | exchanging | ok | error
        self.error: str | None = None
        self.logged_in = asyncio.Event()
        self._code: asyncio.Future[tuple[str, str | None]] | None = None
        # run on logout before the tokens are dropped (e.g. closing the upstream session)
        self.logout_hooks: list[Callable[[], Awaitable[None]]] = []
        self._logouts = 0  # lets a sign-in notice a logout that happened while it ran
        self.notify_ha: Callable[[bool], Awaitable[bool]] = notify_sign_in_needed
        self.notify_retry = 30.0  # seconds before a failed notification is sent again (doubling, at most 10 min)
        self._notify_want: bool | None = None  # whether the notification should be shown
        self._notified: bool | None = None  # what Home Assistant has; None: unknown (maybe left from before a restart)
        self._notifier: asyncio.Task | None = None
        self.provider = KifliOAuthProvider(
            server_url=mcp_url,
            client_metadata=OAuthClientMetadata(
                client_name=CLIENT_NAME,
                redirect_uris=[REDIRECT_URI],
                grant_types=["authorization_code", "refresh_token"],
                response_types=["code"],
                token_endpoint_auth_method="none",
                scope=SCOPE,
            ),
            storage=self.storage,
            redirect_handler=self._on_redirect,
            callback_handler=self._wait_for_code,
            timeout=24 * 3600,
        )
        self.provider.on_sign_in_done = self._sign_in_done
        self.provider.logout_count = lambda: self._logouts
        self.storage.metadata_source = lambda: self.provider.context.oauth_metadata
        self.storage.mcp_url = mcp_url
        # the SDK would send these tokens to the new endpoint before noticing the change (country,
        # mcp_url). Tokens saved before 2.2.1 have no endpoint: they are taken to belong to the current
        # one, so a change made together with the update cannot be detected.
        issued_for = self.storage.tokens_mcp_url()
        if issued_for is None:
            self.storage.bind_tokens(mcp_url)
        elif issued_for != mcp_url:
            log.warning("A mentett bejelentkezés egy másik MCP címhez tartozik (%s) – új bejelentkezés kell.",
                        issued_for)
            self.storage.clear()

    # --- az SDK hívja ---------------------------------------------------------
    async def _on_redirect(self, url: str) -> None:
        self.auth_url = url
        self.status = "waiting_code"
        self.error = None
        # the stored sign-in is gone (e.g. the refresh token was rejected): until the new one, the tool
        # list is empty and calls are refused at once, instead of every request waiting for the sign-in
        self.logged_in.clear()
        self._notify(True)
        loop = asyncio.get_running_loop()
        self._code = loop.create_future()
        log.warning("BEJELENTKEZÉS SZÜKSÉGES. Nyisd meg az add-on oldalát a HA oldalsávban, vagy ezt a címet:")
        log.warning("  %s", url)
        log.warning("Bejelentkezés után a böngésző egy localhost:3334/... címre irányít – azt másold be az add-on oldalán.")

    async def _wait_for_code(self) -> tuple[str, str | None]:
        assert self._code is not None
        code, state = await self._code
        self.status = "exchanging"
        return code, state

    def _sign_in_done(self, error: Exception | None) -> None:
        """How a sign-in ended, wherever it ran (see KifliOAuthProvider.on_sign_in_done)."""
        if self.status not in ("waiting_code", "exchanging"):
            return  # logged out meanwhile: the logout wins (see ensure_logged_in)
        self.auth_url = None  # that link is used up either way
        if error is not None:
            self.status = "error"
            self.error = f"{type(error).__name__}: {error}"
            return
        self.status = "ok"
        self.error = None
        self.logged_in.set()
        self._notify(False)
        log.info("Kifli OAuth bejelentkezés rendben, token elmentve.")

    def _notify(self, needed: bool) -> None:
        """The Home Assistant notification that a sign-in is needed: shown once, dismissed after it.
        The first sign-in after a start dismisses one left over from before the restart. A delivery
        that fails is retried as long as it is still current."""
        self._notify_want = needed
        if self._notifier is None or self._notifier.done():
            self._notifier = asyncio.get_running_loop().create_task(self._deliver_notification())

    async def _deliver_notification(self) -> None:
        delay = self.notify_retry
        while self._notify_want is not None and self._notified is not self._notify_want:
            want = self._notify_want
            if await self.notify_ha(want):
                self._notified = want
                delay = self.notify_retry
            else:
                # it may have taken effect anyway (e.g. only the answer timed out): unknown until a
                # delivery succeeds, so the state wanted by then is sent even if it matches the last one
                self._notified = None
                await asyncio.sleep(delay)
                delay = min(delay * 2, 600)

    # --- az ingress oldal hívja -----------------------------------------------
    def page_key(self) -> str:
        """Changes whenever the sign-in page would look different: an open page reloads itself then."""
        shown = "\n".join((self.status, self.auth_url or "", self.error or ""))
        return hashlib.sha256(shown.encode()).hexdigest()[:16]

    def submit_callback_url(self, pasted: str) -> str | None:
        """A bemásolt átirányítási URL feldolgozása. Hibaüzenettel tér vissza, ha rossz."""
        pasted = pasted.strip()
        if not pasted:
            return "Üres mező. / Empty field."
        try:
            parts = urlsplit(pasted if "://" in pasted else "http://x/?" + pasted.lstrip("?"))
            q = parse_qs(parts.query)
        except ValueError:
            return "Nem tudom értelmezni a címet. / Could not parse the URL."
        if "error" in q:
            return f"A Kifli hibát adott vissza: {q['error'][0]} {q.get('error_description', [''])[0]}"
        code = q.get("code", [None])[0]
        state = q.get("state", [None])[0]
        if not code:
            return "A címben nincs 'code' paraméter. / No 'code' parameter in the URL."
        if self._code is None or self._code.done():
            return (
                "Most nincs folyamatban bejelentkezés – indíts újat a gombbal. / "
                "No login in progress – start a new one with the button."
            )
        expected = parse_qs(urlsplit(self.auth_url or "").query).get("state", [None])[0]
        if expected is not None and state != expected:
            # e.g. a sign-in link from an older log line: the SDK would reject it and end this sign-in
            return (
                "Ez a cím egy korábbi bejelentkezéshez tartozik – kattints a fenti Bejelentkezés gombra, "
                "és az utána kapott címet másold be. / This URL belongs to an earlier sign-in – use the "
                "Sign in button above and paste the URL you get after it."
            )
        self._code.set_result((code, state))
        return None

    async def logout(self) -> None:
        """Ends the access, not just the saved state: the tokens in memory, the upstream session and a
        sign-in in progress go too."""
        self._logouts += 1
        self.logged_in.clear()
        self.status = "needs_login"
        self.auth_url = None
        self.error = None
        if self._code is not None and not self._code.done():
            self._code.set_exception(LoginCancelled("Kijelentkezés / logged out"))
        for hook in self.logout_hooks:
            await hook()
        self._forget()

    def _forget(self) -> None:
        self.storage.clear()
        context = self.provider.context
        context.clear_tokens()
        context.client_info = None
        context.oauth_metadata = None

    # --- bejelentkezés kikényszerítése ----------------------------------------
    async def ensure_logged_in(self) -> None:
        """Egy hitelesített kérés az MCP végpontra: ha nincs érvényes token, az SDK
        lefuttatja a teljes OAuth folyamatot (felfedezés, regisztráció, redirect,
        kód bevárása, token csere). Sikeres végén tokenünk van."""
        logouts = self._logouts
        self.error = None
        if not self.storage.has_tokens():
            self.status = "needs_login"
        body = {
            "jsonrpc": "2.0",
            "id": 0,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "kifli-schema-shim", "version": "auth-check"},
            },
        }
        headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
        async with httpx.AsyncClient(auth=self.provider, timeout=httpx.Timeout(60.0)) as client:
            resp = await client.post(self.mcp_url, json=body, headers=headers)
        if self._logouts != logouts:
            # logged out while the token exchange was running: drop the tokens it saved
            self._forget()
            raise LoginCancelled("Kijelentkezés a bejelentkezés közben / logged out during sign-in")
        if resp.status_code == 401:
            raise RuntimeError(f"A bejelentkezés után is 401: {resp.text[:200]}")
        resp.raise_for_status()
        if self.status != "ok":  # with a stored token there was no sign-in to report it
            log.info("Kifli OAuth bejelentkezés rendben.")
        self.status = "ok"
        self.auth_url = None
        self.logged_in.set()
        self._notify(False)


# --- Home Assistant: az MCP integráció újratöltése bejelentkezés után ------------

async def reload_ha_mcp_entry(local_port: int) -> str:
    """A Supervisor proxyn át megkeressük a HA `mcp` config entry-t, ami erre az
    add-onra mutat, és újratöltjük – így a toolok azonnal megjelennek, nem 30 perc
    múlva. Ehhez a config.yaml-ban `homeassistant_api: true` kell."""
    return (await reload_ha_mcp_entry_result(local_port))[1]


async def reload_ha_mcp_entry_result(local_port: int) -> tuple[bool, str]:
    """Mint a reload_ha_mcp_entry, de azt is visszaadja, sikerült-e: csak akkor
    igaz, ha találtunk entry-t, és mindegyik újratöltése 2xx választ adott."""
    token = os.environ.get("SUPERVISOR_TOKEN")
    if not token:
        return False, "nincs SUPERVISOR_TOKEN"
    base = "http://supervisor/core/api"
    h = {"Authorization": f"Bearer {token}"}
    try:
        async with httpx.AsyncClient(timeout=20) as c:
            r = await c.get(f"{base}/config/config_entries/entry", params={"domain": "mcp"}, headers=h)
            r.raise_for_status()
            entries = r.json()
            done = []
            ok = True
            for e in entries:
                title = str(e.get("title", ""))
                # a HA az URL-ből képez címet; a mi portunk benne van, vagy csak egy MCP entry van
                if f":{local_port}" in title or len(entries) == 1:
                    rr = await c.post(f"{base}/config/config_entries/entry/{e['entry_id']}/reload", headers=h)
                    done.append(f"{title} → {rr.status_code}")
                    ok = ok and rr.is_success
            if not done:
                return False, "nem találtam ide mutató MCP entry-t"
            return ok, "; ".join(done)
    except Exception as ex:  # noqa: BLE001 – csak kényelmi funkció, soha ne döntse be a shimet
        return False, f"hiba: {ex}"


# --- Ingress oldal -------------------------------------------------------------

PAGE = """<!doctype html><html lang="hu"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Kifli MCP</title>
<style>
 body{{font-family:system-ui,sans-serif;max-width:720px;margin:2rem auto;padding:0 1rem;color:#222;background:#fafafa}}
 .card{{background:#fff;border-radius:12px;padding:1.2rem 1.5rem;box-shadow:0 1px 4px #0002;margin-bottom:1.2rem}}
 .ok{{color:#2e7d32}} .warn{{color:#e65100}} .err{{color:#c62828}}
 input[type=text]{{width:100%;padding:.6rem;font-size:1rem;border:1px solid #bbb;border-radius:8px;box-sizing:border-box}}
 button,a.btn{{display:inline-block;padding:.6rem 1.2rem;border:0;border-radius:8px;background:#1e88e5;color:#fff;font-size:1rem;cursor:pointer;text-decoration:none;margin-top:.6rem}}
 button.sec{{background:#777}} code{{background:#eee;padding:.1rem .3rem;border-radius:4px}} small{{color:#666}}
 ol li{{margin:.4rem 0}}
 table{{width:100%;border-collapse:collapse}} td{{padding:.35rem .3rem;border-top:1px solid #eee;vertical-align:top}}
 td.n{{white-space:nowrap}} .new{{background:#fff3e0;color:#e65100;border-radius:4px;padding:0 .3rem;font-size:.8rem}}
 .gone{{color:#999;text-decoration:line-through}}
 .toast{{position:fixed;left:50%;bottom:1.2rem;transform:translateX(-50%);background:#2e7d32;color:#fff;padding:.7rem 1.2rem;border-radius:10px;box-shadow:0 2px 8px #0004;max-width:90%;animation:fade 6s forwards}}
 .toast.err{{background:#c62828}} .toast.warn{{background:#e65100}} @keyframes fade{{0%,80%{{opacity:1}}100%{{opacity:0;visibility:hidden}}}}
</style></head><body data-status="{status}" data-key="{key}">
<h1>🛒 Kifli / Rohlik MCP</h1>
<div class="card"><b>Állapot / Status:</b> {status_html}{error_html}</div>
{body}
{tools}
{toast}
<p><small>Végpont / endpoint: <code>{mcp_url}</code> · SSE a Home Assistantnak: <code>http://&lt;ha-ip&gt;:{port}/sse</code></small></p>
{script}
</body></html>"""

# Conveniences only: without JavaScript the page works as before (paste + Submit, Start, reload by hand).
PAGE_SCRIPT = """<script>
(() => {
  const body = document.body;
  const index = new URL('.', location.href);  // also from a page a POST answered (…/callback, …/tools)
  const state = async () => (await fetch('status', {cache: 'no-store'})).json();
  let busy = false;  // a sign-in is being started by the button
  // a tool checkbox differs from what is saved (also after "Mind be" / "Mind ki", which fire no event):
  // a reload would drop the unsaved change. A disabled box (a tool Kifli no longer offers) is not
  // sent on save, so it never counts.
  const tools = document.querySelectorAll('input[name=tool]');
  const dirty = () => [...tools].some((c) => !c.disabled && c.checked !== c.defaultChecked);

  // the pasted redirect URL is sent at once, wherever on the page it is pasted
  const field = document.querySelector('input[name=url]');
  const isCallback = (text) => /(^|[?&])code=[^&]/.test(text.trim());
  if (field) {
    field.addEventListener('paste', () => setTimeout(() => { if (isCallback(field.value)) field.form.requestSubmit(); }));
    document.addEventListener('paste', (e) => {
      if (e.target instanceof Element && e.target.closest('input, textarea')) return;
      const text = e.clipboardData ? e.clipboardData.getData('text') : '';
      if (!isCallback(text)) return;
      e.preventDefault();
      field.value = text.trim();
      field.form.requestSubmit();
    });
    // back from the Kifli tab the field is ready for Ctrl+V (not on touch screens: it would open the keyboard)
    if (body.dataset.status === 'waiting_code' && matchMedia('(pointer: fine)').matches) {
      const focus = () => { if (!document.hidden && document.activeElement === body) field.focus({preventScroll: true}); };
      focus();
      addEventListener('focus', focus);
      document.addEventListener('visibilitychange', focus);
    }
  }

  // one click: start the sign-in and open the Kifli page; if the browser blocks the new tab, the
  // reloaded page offers the same link
  const start = document.querySelector('form[action=start]');
  if (start) start.addEventListener('submit', async (e) => {
    e.preventDefault();
    busy = true;
    start.querySelector('button').disabled = true;
    try {
      await fetch('start', {method: 'POST'});
      const s = await state();
      if (/^https:\\/\\//i.test(s.auth_url || '')) window.open(s.auth_url, '_blank', 'noopener');
    } catch (_) { /* the reloaded page shows what happened */ }
    location.replace(index);
  });

  // the page follows the sign-in: finished in another tab, failed, or needed again – unless a reload
  // would take something away, which is asked again once the answer is here: it may take a while
  const idle = () => !(document.hidden || busy || dirty() || (field && field.value));
  setInterval(async () => {
    if (!idle()) return;
    try {
      if ((await state()).key !== body.dataset.key && idle()) location.replace(index);
    } catch (_) { /* e.g. the add-on is restarting: try again */ }
  }, 3000);
})();
</script>"""

LOGIN_BODY = """
<div class="card">
<h3>1️⃣ Bejelentkezés a Kifli-fiókoddal</h3>
<p>Kattints a gombra, jelentkezz be az <b>identity.kifli.hu</b> oldalon (ugyanaz a fiók, mint a webshopban).</p>
{auth_button}
<h3>2️⃣ Másold be, ahova átirányított</h3>
<p>Bejelentkezés után a böngésző egy <code>http://localhost:3334/oauth/callback?code=…</code> címre ugrik, és azt írja,
hogy <i>nem lehet elérni az oldalt</i>. <b>Ez így normális.</b> Másold ki a teljes címet a címsorból, és illeszd be ide
(beillesztéskor magától beküldi):</p>
<form method="post" action="callback">
 <input type="text" name="url" placeholder="http://localhost:3334/oauth/callback?code=…&state=…" autocomplete="off">
 <button type="submit">Beküldés / Submit</button>
</form>
<p><small><b>EN:</b> Click the button, sign in with your Kifli/Rohlik account, then paste the <code>localhost:3334/…</code>
URL your browser was redirected to (the "can't reach this page" one) into the box above – pasting sends it.</small></p>
</div>"""

OK_BODY = """
<div class="card">
<p class="ok">✅ Bejelentkezve. A Home Assistant MCP-integrációja látja a toolokat.<br>
<small>Logged in – the Home Assistant MCP integration can see the tools.</small></p>
<p><small>Ha a toolok még nem látszanak az Assistban: Beállítások → Eszközök és szolgáltatások → MCP → ⋮ → Újratöltés.
A token magától frissül; ha mégis lejárna, ez az oldal újra a bejelentkezést mutatja.</small></p>
<form method="post" action="logout"><button class="sec" type="submit">Kijelentkezés / Log out</button></form>
</div>"""

STATUS_TEXT = {
    "init": ("warn", "indulás… / starting…"),
    "needs_login": ("warn", "bejelentkezés szükséges / login required"),
    "waiting_code": ("warn", "várom a bemásolt címet / waiting for the pasted URL"),
    "exchanging": ("warn", "token csere… / exchanging token…"),
    "ok": ("ok", "bejelentkezve / logged in"),
    "error": ("err", "hiba / error"),
}


def render_tools(settings) -> str:
    """A funkciók (MCP eszközök) ki/be kapcsoló kártyája."""
    if settings is None or not settings.tools:
        return ""
    rows = []
    for name, e in settings.listing():
        missing = e.get("missing")
        badge = ' <span class="new">új</span>' if e.get("is_new") else ""
        cls = ' class="gone"' if missing else ""
        chk = " checked" if e.get("enabled") else ""
        dis = " disabled" if missing else ""
        desc = html.escape(" ".join(str(e.get("description", "")).split())[:220])
        rows.append(
            f'<tr><td><input type="checkbox" name="tool" value="{html.escape(name)}"{chk}{dis}></td>'
            f'<td class="n"><code{cls}>{html.escape(name)}</code>{badge}</td><td><small>{desc}</small></td></tr>'
        )
    on = sum(1 for _, e in settings.listing() if e.get("enabled") and not e.get("missing"))
    total = sum(1 for _, e in settings.listing() if not e.get("missing"))
    return f"""<div class="card"><h3>⚙️ Funkciók / Tools ({on}/{total} bekapcsolva)</h3>
<p><small>Csak a bepipált funkciókat látja a Home Assistant (Assist, automatizmusok); a kikapcsoltat
akkor sem lehet meghívni, ha valaki közvetlenül a portra csatlakozik. Az újonnan megjelenő funkciók
{'bekapcsolva' if settings.new_tools_enabled else '<b>kikapcsolva</b>'} érkeznek, és értesítés jön róluk.
<br>Only checked tools are exposed to Home Assistant; unchecked ones are also refused on direct calls.</small></p>
<form method="post" action="tools">
<input type="hidden" name="rev" value="{settings.rev}">
<p><button type="button" class="sec" onclick="document.querySelectorAll('input[name=tool]:not(:disabled)').forEach(c=>c.checked=true)">Mind be</button>
<button type="button" class="sec" onclick="document.querySelectorAll('input[name=tool]:not(:disabled)').forEach(c=>c.checked=false)">Mind ki</button></p>
<table>{''.join(rows)}</table>
<button type="submit">Mentés / Save</button></form></div>"""


# Home Assistant ingress connects from the Supervisor only; anything else on the add-on network must
# not reach the sign-in page (https://developers.home-assistant.io/docs/add-ons/presentation#ingress)
SUPERVISOR_INGRESS = frozenset({"172.30.32.2"})


class OnlyFrom:
    """Rejects HTTP requests whose peer address (not a forwarded header) is not in ``clients``."""

    def __init__(self, app: ASGIApp, clients: frozenset[str]) -> None:
        self.app = app
        self.clients = clients

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        peer = (scope.get("client") or (None,))[0]
        if scope["type"] == "http" and peer not in self.clients:
            await PlainTextResponse("Forbidden", status_code=403)(scope, receive, send)
            return
        await self.app(scope, receive, send)


def build_app(auth: AuthManager, port: int, on_login_ok, settings=None, on_tools_saved=None,
              allowed_clients: frozenset[str] = SUPERVISOR_INGRESS) -> Starlette:
    def render(message: str | None = None, msg_class: str = "err") -> HTMLResponse:
        cls, text = STATUS_TEXT.get(auth.status, ("warn", auth.status))
        status_html = f'<span class="{cls}">{html.escape(text)}</span>'
        err = auth.error or message
        error_html = f'<p class="{msg_class}">{html.escape(err)}</p>' if err else ""
        if auth.status == "ok":
            body = OK_BODY
        else:
            # the link only while a sign-in waits for its code; otherwise a button to start a new one
            if auth.status == "waiting_code" and auth.auth_url:
                btn = f'<a class="btn" href="{html.escape(auth.auth_url)}" target="_blank" rel="noopener">🔐 Bejelentkezés / Sign in</a>'
            else:
                btn = '<form method="post" action="start"><button type="submit">🔐 Bejelentkezés indítása / Start login</button></form>'
            body = LOGIN_BODY.format(auth_button=btn)
        return HTMLResponse(PAGE.format(status=html.escape(auth.status), key=auth.page_key(),
                                        status_html=status_html, error_html=error_html, body=body,
                                        tools=render_tools(settings),
                                        toast=(f'<div class="toast {msg_class}">{html.escape(message)}</div>' if message else ""),
                                        mcp_url=html.escape(auth.mcp_url), port=port, script=PAGE_SCRIPT))

    async def index(_: Request):
        return render()

    async def callback(request: Request):
        form = await request.form()
        err = auth.submit_callback_url(str(form.get("url", "")))
        if err:
            return render(err)
        # megvárjuk a token cserét (pár másodperc), hogy a válasz már a végeredményt mutassa
        for _i in range(100):
            if auth.logged_in.is_set() or auth.status not in ("waiting_code", "exchanging"):
                break
            await asyncio.sleep(0.25)
        if auth.status == "ok":
            note = await on_login_ok()
            return render(f"Siker! HA MCP integráció újratöltve: {note}", "ok")
        return render()

    async def start(_: Request):
        if auth.status not in ("waiting_code", "exchanging"):
            auth.status = "init"  # until the new sign-in is under way (an old status would end the wait below)
            asyncio.get_running_loop().create_task(_safe_login(auth))
            # adunk egy pillanatot a felfedezésnek + regisztrációnak, hogy legyen URL
            for _i in range(40):
                if auth.status in ("waiting_code", "ok", "error"):
                    break
                await asyncio.sleep(0.25)
        return RedirectResponse(url=".", status_code=303)

    async def tools(request: Request):
        if settings is None:
            return RedirectResponse(url=".", status_code=303)
        if request.headers.get("content-type", "").startswith("application/json"):
            # gépi beállítás (pl. Supervisor proxy): {"enabled": ["tool_a", ...]}
            data = await request.json()
            names = data.get("enabled") if isinstance(data, dict) else None
            if not isinstance(names, list):
                return render('JSON esetén {"enabled": [...]} kell. / Expected {"enabled": [...]}.')
            settings.set_enabled({str(v) for v in names})
        else:
            form = await request.form()
            # elavult oldalról (pl. másik fülön közben módosítottak) ne írjuk vissza a régi állapotot
            if str(form.get("rev", "")) != str(settings.rev):
                return render(
                    "Az oldal elavult, közben módosult a beállítás – frissítsd az oldalt (F5), és mentsd újra. / "
                    "This page is out of date – reload it and save again."
                )
            settings.set_enabled({str(v) for v in form.getlist("tool")})
        if on_tools_saved is None:
            return render("Mentve. / Saved.", "ok")
        ok, note = await on_tools_saved()
        if ok:
            return render(f"Mentve, a HA MCP integráció újratöltve ({note}). / Saved, integration reloaded.", "ok")
        # a mentés megvan, de a HA még a régi eszközlistát látja, amíg nem töltődik újra
        return render(
            f"Mentve, de a HA MCP integrációt nem sikerült újratölteni ({note}) – töltsd újra kézzel: "
            "Beállítások → Eszközök és szolgáltatások → MCP. / "
            "Saved, but reloading the MCP integration failed – reload it manually.",
            "warn",
        )

    async def logout(_: Request):
        await auth.logout()
        return RedirectResponse(url=".", status_code=303)

    async def status(_: Request):
        # auth_url and key are for the page's script: the link of the sign-in it started, and whether
        # the page still shows the current state
        return JSONResponse({"status": auth.status, "error": auth.error, "logged_in": auth.logged_in.is_set(),
                             "auth_url": auth.auth_url if auth.status == "waiting_code" else None,
                             "key": auth.page_key()})

    return Starlette(routes=[
        Route("/", index),
        Route("/callback", callback, methods=["POST"]),
        Route("/start", start, methods=["POST"]),
        Route("/logout", logout, methods=["POST"]),
        Route("/tools", tools, methods=["POST"]),
        Route("/status", status),
    ], middleware=[Middleware(OnlyFrom, clients=allowed_clients)])


async def login_at_start(auth: AuthManager, on_login_ok, retry_delay: float = 30) -> None:
    """The sign-in at add-on start, with the stored token if there is one. If the identity server
    cannot be reached to renew it, the stored sign-in is kept and renewing is tried again later."""
    while True:
        try:
            await auth.ensure_logged_in()
            await on_login_ok()
        except LoginCancelled:
            log.info("A folyamatban lévő bejelentkezés megszakítva (kijelentkezés).")
        except OAuthTokenError as ex:
            auth.status = "error"
            auth.error = f"{type(ex).__name__}: {ex}"
            log.warning("A token frissítése nem sikerült (%s) – újra %.0f s múlva.", ex, retry_delay)
            await asyncio.sleep(retry_delay)
            if not auth.logged_in.is_set() and auth.storage.has_tokens():
                retry_delay = min(retry_delay * 2, 600)
                continue
        except Exception as ex:  # noqa: BLE001
            auth.status = "error"
            auth.error = f"{type(ex).__name__}: {ex}"
            log.error("Kifli OAuth bejelentkezés sikertelen: %s", auth.error)
        return


async def _safe_login(auth: AuthManager) -> None:
    try:
        await auth.ensure_logged_in()
    except LoginCancelled:
        log.info("A folyamatban lévő bejelentkezés megszakítva (kijelentkezés).")
    except Exception as ex:  # noqa: BLE001
        auth.status = "error"
        auth.error = f"{type(ex).__name__}: {ex}"
        log.error("Kifli OAuth bejelentkezés sikertelen: %s", auth.error)


def setup_logging() -> None:
    """Minden napló STDERR-re – a STDOUT az MCP stdio csatorna."""
    logging.basicConfig(
        stream=sys.stderr,
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
