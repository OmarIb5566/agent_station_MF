"""One-time sign-in for each platform. Run: connect.bat (or python -m app.connect youtube|meta|tiktok).
You sign in yourself in the browser. This only stores the resulting tokens in data/tokens/."""
import hashlib
import http.server
import secrets as pysecrets
import sys
import time
import urllib.parse
import webbrowser

from .config import DATA
from .social import GRAPH, TT, YT_SCOPES, http, save_token, secrets, token

PORT = 8765


def catch_code(auth_url, path="/callback/"):
    """Open the browser and wait for the redirect to 127.0.0.1:8765 with ?code=..."""
    got = {}

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            got.update({k: v[0] for k, v in q.items()})
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(b"<h2>Connected. You can close this tab.</h2>")

    srv = http.server.HTTPServer(("127.0.0.1", PORT), H)
    webbrowser.open(auth_url)
    print("Waiting for you to finish signing in in the browser...")
    while "code" not in got and "error" not in got:
        srv.handle_request()
    srv.server_close()
    if "error" in got:
        raise SystemExit(f"Sign-in failed: {got}")
    return got["code"]


def youtube():
    from google_auth_oauthlib.flow import InstalledAppFlow
    cs = DATA / "client_secret.json"
    if not cs.exists():
        raise SystemExit(f"Put your Google OAuth Desktop client file at {cs} first.")
    creds = InstalledAppFlow.from_client_secrets_file(str(cs), YT_SCOPES).run_local_server(port=0)
    import json
    save_token("youtube", json.loads(creds.to_json()))
    print("YouTube connected.")


def meta():
    s = secrets()
    for k in ("meta_app_id", "meta_app_secret", "facebook_page_id"):
        if not s.get(k):
            raise SystemExit(f"Missing {k} in data/secrets.json")
    redirect = f"http://localhost:{PORT}/callback/"
    scopes = ("pages_show_list,pages_read_engagement,pages_manage_posts,read_insights,business_management,"
              "instagram_basic,instagram_content_publish,instagram_manage_insights")
    url = (f"https://www.facebook.com/v25.0/dialog/oauth?client_id={s['meta_app_id']}"
           f"&redirect_uri={urllib.parse.quote(redirect)}&scope={scopes}&state={pysecrets.token_hex(8)}")
    code = catch_code(url)
    short = http("GET", f"{GRAPH}/oauth/access_token?" + urllib.parse.urlencode(
        {"client_id": s["meta_app_id"], "client_secret": s["meta_app_secret"],
         "redirect_uri": redirect, "code": code}))["access_token"]
    long_user = http("GET", f"{GRAPH}/oauth/access_token?" + urllib.parse.urlencode(
        {"grant_type": "fb_exchange_token", "client_id": s["meta_app_id"],
         "client_secret": s["meta_app_secret"], "fb_exchange_token": short}))["access_token"]
    page = http("GET", f"{GRAPH}/{s['facebook_page_id']}?fields=access_token,instagram_business_account"
                       f"&access_token={long_user}")
    save_token("meta", {"page_token": page["access_token"], "user_token": long_user, "ts": time.time()})
    ig = page.get("instagram_business_account", {}).get("id")
    print("Facebook connected." + (f" Instagram account id found: {ig}" if ig else ""))
    if ig and not s.get("instagram_user_id"):
        print("Add it to data/secrets.json as instagram_user_id.")


def tiktok():
    s = secrets()
    if not s.get("tiktok_client_key"):
        raise SystemExit("Missing tiktok_client_key in data/secrets.json")
    redirect = f"http://127.0.0.1:{PORT}/callback/"
    verifier = pysecrets.token_urlsafe(48)
    challenge = hashlib.sha256(verifier.encode()).hexdigest()  # TikTok desktop PKCE uses hex
    url = ("https://www.tiktok.com/v2/auth/authorize/?" + urllib.parse.urlencode({
        "client_key": s["tiktok_client_key"], "response_type": "code", "redirect_uri": redirect,
        "scope": "user.info.basic,video.publish,video.upload,video.list",
        "state": pysecrets.token_hex(8), "code_challenge": challenge, "code_challenge_method": "S256"}))
    code = catch_code(url)
    r = http("POST", f"{TT}/oauth/token/", {"client_key": s["tiktok_client_key"],
                                            "client_secret": s["tiktok_client_secret"], "code": code,
                                            "grant_type": "authorization_code", "redirect_uri": redirect,
                                            "code_verifier": verifier})
    r["expires_at"] = time.time() + r.get("expires_in", 86400)
    save_token("tiktok", r)
    print("TikTok connected.")


STEPS = {"youtube": youtube, "meta": meta, "tiktok": tiktok}

if __name__ == "__main__":
    names = sys.argv[1:] or list(STEPS)
    s = secrets()
    for n in names:
        ready = {"youtube": (DATA / "client_secret.json").exists(), "meta": bool(s.get("meta_app_id")),
                 "tiktok": bool(s.get("tiktok_client_key"))}[n]
        if not ready:
            print(f"Skipping {n}: its keys are not in data/ yet.")
            continue
        if token(n) and len(sys.argv) == 1:
            print(f"{n} already connected.")
            continue
        try:
            STEPS[n]()
        except SystemExit as e:
            print(e)
        except Exception as e:
            print(f"{n} failed: {e}")
