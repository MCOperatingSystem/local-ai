# SPDX-License-Identifier: GPL-3.0-or-later
"""Sign in with ChatGPT: uses the person's own ChatGPT plan, the way OpenAI offers it to
open-source apps that run on the person's computer.
https://developers.openai.com/siwc/token-sharing-open-source

The sign-in happens on OpenAI's page in the person's browser; the app never sees the password."""

import base64
import hashlib
import hmac
import http.server
import json
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from . import connections

ISSUER = "https://auth.openai.com"
AUTHORIZE = ISSUER + "/api/accounts/authorize"
TOKEN = ISSUER + "/api/accounts/oauth/token"
DISCOVERY = ISSUER + "/.well-known/openid-configuration"
RESOURCE = "https://api.openai.com/v1"
USAGE_PAGE = "https://chatgpt.com/settings/usage"
PLAN_SCOPE = "chatgpt.tokens.use.direct"
SCOPES = f"openid profile email offline_access resource.invoke {PLAN_SCOPE}"
NEW_CLIENT = "dynamic_agent_client"
PORT = 1455                      # the first sign-in has to use this one
WAIT = 300
# the saved sign-in can't be used any more
DEAD = {"invalid_grant", "invalid_refresh_token", "token_expired", "refresh_token_expired",
        "refresh_token_invalidated", "refresh_token_reused"}

_refreshing = threading.Lock()


class SignInError(Exception):
    pass


class Cancelled(SignInError):
    pass


def _b64(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _unb64(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _json(url, form=None):
    data = urllib.parse.urlencode(form).encode() if form else None
    req = urllib.request.Request(url, data=data, headers={"Accept": "application/json",
                                                          "User-Agent": "mcos-local-ai"})
    with urllib.request.urlopen(req, timeout=30) as r:
        body = r.read()
    return json.loads(body) if body.strip() else {}


def verify_id_token(token, client_id, nonce, keys, issuer=ISSUER, now=None):
    """The token's claims, after checking OpenAI signed it for this app and this sign-in."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa, utils
    now = time.time() if now is None else now
    try:
        head, body, sig = token.split(".")
        header, claims, raw = json.loads(_unb64(head)), json.loads(_unb64(body)), _unb64(sig)
        key = next(k for k in keys if k.get("kid") == header.get("kid"))
        num = lambda f: int.from_bytes(_unb64(key[f]), "big")  # noqa: E731
        signed = f"{head}.{body}".encode()
        if header.get("alg") == "RS256" and key.get("kty") == "RSA":
            rsa.RSAPublicNumbers(num("e"), num("n")).public_key().verify(
                raw, signed, padding.PKCS1v15(), hashes.SHA256())
        elif header.get("alg") == "ES256" and key.get("crv") == "P-256" and len(raw) == 64:
            der = utils.encode_dss_signature(int.from_bytes(raw[:32], "big"),
                                             int.from_bytes(raw[32:], "big"))
            ec.EllipticCurvePublicNumbers(num("x"), num("y"), ec.SECP256R1()).public_key(
            ).verify(der, signed, ec.ECDSA(hashes.SHA256()))
        else:
            raise SignInError("unknown signature")
        aud = claims.get("aud")
        ok = (claims.get("iss") == issuer
              and client_id in (aud if isinstance(aud, list) else [aud])
              and float(claims["exp"]) > now - 60 and claims.get("sub")
              and hmac.compare_digest(str(claims.get("nonce")), nonce))
    except (InvalidSignature, ValueError, KeyError, StopIteration, TypeError, SignInError):
        ok = False
    if not ok:
        raise SignInError("The answer from the sign-in page couldn't be verified. Try again.")
    return claims


def authorize_url(client_id, host, state, nonce, verifier, redirect, id_token=None):
    q = {"client_id": client_id, "ext_agent_host_id": host, "response_type": "code",
         "redirect_uri": redirect, "scope": SCOPES, "resource": RESOURCE, "state": state,
         "nonce": nonce, "code_challenge_method": "S256",
         "code_challenge": _b64(hashlib.sha256(verifier.encode()).digest())}
    if client_id == NEW_CLIENT:
        q["agent_name_hint"] = "MCOS AI"
    elif id_token:
        q["id_token_hint"] = id_token
    return AUTHORIZE + "?" + urllib.parse.urlencode(q)


PAGE = ("<!doctype html><meta charset=utf-8><title>MCOS AI</title><body style='font:18px sans-serif;"
        "text-align:center;padding-top:20vh;background:#f7faf5;color:#1e2a22'><h2>%s</h2>"
        "<p>%s</p>")


def _callback_server(state, box):
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            u = urllib.parse.urlparse(self.path)
            q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
            if u.path != "/auth/callback" or not hmac.compare_digest(q.get("state", ""), state):
                return self.send_error(404)
            box.update(q)
            body = (PAGE % (("Almost done", "Go back to MCOS AI, it finishes the sign-in. If "
                             "ChatGPT asks once more, allow it again.") if q.get("code") else
                            ("Sign-in stopped", "You can close this tab and go back to "
                             "MCOS AI."))).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass          # the address holds the one-time code

    # threads: browsers also open connections they send nothing on, and those mustn't block it
    return http.server.ThreadingHTTPServer(("127.0.0.1", PORT), Handler)


def _refused(e, what):
    """OpenAI's own reason in the message, so a problem can be told apart from no internet."""
    if isinstance(e, urllib.error.HTTPError):
        why = _code(e)
        return SignInError(f"ChatGPT refused {what} ({e.code}{f' {why}' if why else ''}).")
    return SignInError(f"MCOS AI couldn't reach ChatGPT for {what}. Check the internet and try "
                       f"again. ({getattr(e, 'reason', None) or e or type(e).__name__})")


def _ask(open_browser, cancelled, client, id_token):
    """One visit to OpenAI's page. Returns the client id, the code and what belongs to it."""
    state, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(3))
    box = {}
    try:
        srv = _callback_server(state, box)
    except OSError as e:
        raise SignInError("Another app is signing in to ChatGPT right now (port 1455 is "
                          "taken). Finish or close that one, then try again.") from e
    redirect = f"http://127.0.0.1:{PORT}/auth/callback"
    try:
        srv.timeout = 0.5
        open_browser(authorize_url(client, connections.host_id(), state, nonce, verifier,
                                   redirect, id_token))
        end = time.monotonic() + WAIT
        while not box:
            if cancelled():
                raise Cancelled("Sign-in cancelled.")
            if time.monotonic() > end:
                raise SignInError("Nobody finished the sign-in page. Try again when you're "
                                  "ready.")
            srv.handle_request()
    finally:
        srv.server_close()
    if box.get("error") == "access_denied":
        raise Cancelled("You didn't allow it, so nothing was connected.")
    if not box.get("code"):
        raise SignInError("ChatGPT's sign-in page reported a problem "
                          f"({box.get('error') or 'no code'}). Try again.")
    issued = box.get("client_id") or client
    if issued == NEW_CLIENT:
        raise SignInError("ChatGPT didn't finish registering MCOS AI. Try again.")
    if client not in (NEW_CLIENT, issued):
        raise SignInError("ChatGPT answered for another app. Try again.")
    return issued, nonce, {"grant_type": "authorization_code", "client_id": issued,
                           "code": box["code"], "code_verifier": verifier,
                           "redirect_uri": redirect, "resource": RESOURCE}


def sign_in(open_browser, cancelled=lambda: False, old=None):
    """The whole sign-in. Returns the saved connection. old: signs an existing one in again."""
    client = (old or {}).get("client_id") or NEW_CLIENT
    try:                            # (first: a code from the page only lasts a moment)
        keys = _json(_json(DISCOVERY)["jwks_uri"])["keys"]
    except (OSError, ValueError, KeyError) as e:
        raise _refused(e, "the start of the sign-in") from e
    for last in (False, True):
        client, nonce, form = _ask(open_browser, cancelled, client, (old or {}).get("id_token"))
        try:
            tok = _json(TOKEN, form)
            break
        except urllib.error.HTTPError as e:
            # OpenAI can refuse the first code of a new registration. Its guide says to ask
            # again with the client id it just gave out.
            why = _refused(e, "to finish the sign-in")
            if last or "invalid_grant" not in str(why):
                raise why from e
        except (OSError, ValueError) as e:
            raise _refused(e, "the end of the sign-in") from e
    claims = verify_id_token(tok.get("id_token") or "", client, nonce, keys)
    if PLAN_SCOPE not in str(tok.get("scope") or "").split():
        raise SignInError("You signed in, but didn't allow MCOS AI to use your plan. Try again "
                          "and allow it, or use an API key instead.")
    same = old or next((c for c in connections.saved() if c["kind"] == "chatgpt"
                        and c.get("sub") == claims["sub"]), None)
    conn = dict(same or {}, kind="chatgpt", name="ChatGPT plan", client_id=client,
                sub=claims["sub"], account=claims.get("email") or claims.get("name") or "")
    conn.update(_tokens(tok))
    return connections.save(conn)


def _tokens(tok):
    out = {"access_token": tok["access_token"], "signed_out": False,
           "expires": time.time() + float(tok.get("expires_in") or 3600)}
    for k in ("refresh_token", "id_token"):
        if tok.get(k):
            out[k] = tok[k]
    return out


def access_token(cid):
    """A working access token, renewed when it's about to run out (one renewal at a time:
    each one replaces the saved refresh token)."""
    with _refreshing:
        conn = connections.get(cid)
        if not conn or conn.get("signed_out") or not conn.get("access_token"):
            raise SignInError("You're signed out of ChatGPT. Sign in again in Settings.")
        if conn["expires"] - time.time() > 120:
            return conn["access_token"]
        try:
            tok = _json(TOKEN, {"grant_type": "refresh_token", "client_id": conn["client_id"],
                                "refresh_token": conn.get("refresh_token") or "",
                                "resource": RESOURCE})
            conn = connections.save({**conn, **_tokens(tok)})
        except urllib.error.HTTPError as e:
            if _code(e) in DEAD:
                connections.save({**conn, "signed_out": True, "access_token": "",
                                  "refresh_token": ""})
                raise SignInError("Your ChatGPT sign-in ran out. Sign in again in "
                                  "Settings.") from e
            raise SignInError("ChatGPT's sign-in has a problem right now. Try again in a "
                              "few minutes.") from e
        except (OSError, ValueError, KeyError) as e:
            raise SignInError("Couldn't reach ChatGPT. Check the internet.") from e
        return conn["access_token"]


def _code(e):
    try:
        err = json.loads(e.read()).get("error")
        return err.get("code") if isinstance(err, dict) else err
    except (OSError, ValueError, AttributeError):
        return None


def sign_out(cid):
    """Forgets the sign-in here and cancels it at OpenAI. False: OpenAI couldn't be reached."""
    conn = connections.get(cid) or {}
    ok = True
    if conn.get("refresh_token"):
        try:
            _json(_json(DISCOVERY)["revocation_endpoint"],
                  {"token": conn["refresh_token"], "token_type_hint": "refresh_token",
                   "client_id": conn["client_id"]})
        except (OSError, ValueError, KeyError):
            ok = False
    connections.remove(cid)
    return ok
