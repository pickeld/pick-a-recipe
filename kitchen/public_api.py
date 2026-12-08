"""Token-authenticated endpoints: the calendar feed and shared recipes.

No session is involved. Each request carries a token from a link the user
created; an unknown token gets the same 404 as a missing recipe so a guess
learns nothing. The share page itself (/s/<token>) is the SPA shell with
link-preview tags; an unknown token gets generic tags.
"""

from __future__ import annotations

import os
import re

from flask import Response, current_app, jsonify, request, send_file
from markupsafe import escape

from kitchen import images, mealplan, recipes, tokens
from kitchen.db import connect
from kitchen.web import public_blueprint

bp = public_blueprint("kitchen_public", __name__)


def _not_found():
    return jsonify({"error": "Not found"}), 404


@bp.get("/ics/<token>.ics")
def ics(token: str):
    if not tokens.ics_user(token):
        return _not_found()
    response = Response(mealplan.ics_feed(request.host_url), mimetype="text/calendar")
    response.headers["Cache-Control"] = "no-store"
    response.headers["Content-Disposition"] = 'inline; filename="meal-plan.ics"'
    return response


@bp.get("/api/public/share/<token>")
def shared(token: str):
    recipe_id = tokens.shared_recipe(token)
    if not recipe_id:
        return _not_found()
    data = recipes.get_recipe(recipe_id, servings=request.args.get("servings", type=float))
    public = {k: data[k] for k in (
        "name", "description", "servings", "base_servings", "yield_text", "prep_time", "cook_time",
        "total_time", "total_minutes", "source_url", "creator", "based_on", "language", "tags", "ingredients", "steps",
        "nutrition",
    )}
    # The shared page stays as it was: no per-step video times.
    public["steps"] = [{k: v for k, v in step.items() if k != "start_s"} for step in public["steps"]]
    public["images"] = [
        {"id": img["id"], "url": f"/api/public/share/{token}/images/{img['id']}"} for img in data["images"]
    ]
    public["image_url"] = public["images"][0]["url"] if public["images"] else None
    response = jsonify(public)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@bp.get("/api/public/share/<token>/images/<image_id>")
def shared_image(token: str, image_id: str):
    recipe_id = tokens.shared_recipe(token)
    if not recipe_id:
        return _not_found()
    with connect() as conn:
        row = conn.execute(
            "SELECT filename FROM recipe_images WHERE id = ? AND recipe_id = ?", (image_id, recipe_id)
        ).fetchone()
    path = images.image_path(row["filename"]) if row else None
    if not path:
        return _not_found()
    response = send_file(path, mimetype="image/jpeg", max_age=3600)
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


# ===== Link previews for /s/<token> =====
# WhatsApp, Telegram and iMessage read Open Graph tags from the HTML and run no
# JavaScript, so the server puts them in the SPA shell it returns for a share
# link. Only this share's recipe is described, and its image goes through the
# token-scoped image route above, so nothing else becomes public. An unknown or
# revoked token gets the same generic tags as no recipe at all.

_DEFAULT_DIST = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ui", "frontend", "dist")
_SITE = "Pick-a-Recipe"
_TITLE_TAG = re.compile(r"<title>.*?</title>", re.S)


def _public_base() -> str:
    return os.environ.get("PUBLIC_URL", "").strip().rstrip("/") or request.host_url.rstrip("/")


def _short(text: str, limit: int) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def preview_meta(token: str) -> dict[str, str]:
    """The Open Graph fields for a share link; generic when the token is not valid."""
    base = _public_base()
    meta = {
        "title": _SITE, "description": "A recipe shared from Pick-a-Recipe.",
        "url": base + "/", "image": "", "locale": "",
    }
    recipe_id = tokens.shared_recipe(token)
    if not recipe_id:
        return meta
    try:
        data = recipes.get_recipe(recipe_id)
    except recipes.RecipeNotFound:
        return meta
    summary = data["description"] or " · ".join(
        i["food"] for i in data["ingredients"] if i.get("food")
    )
    meta.update({
        "title": _short(data["name"], 120) or _SITE,
        "description": _short(summary, 200) or meta["description"],
        "url": f"{base}/s/{token}",
        "locale": "he_IL" if data["language"] == "he" else "",
    })
    if data["images"]:
        meta["image"] = f"{base}/api/public/share/{token}/images/{data['images'][0]['id']}"
    return meta


def _meta_tags(meta: dict[str, str]) -> str:
    def tag(attr: str, key: str, value: str) -> str:
        return f'<meta {attr}="{escape(key)}" content="{escape(value)}" />'

    tags = [
        f"<title>{escape(meta['title'])}</title>",
        tag("name", "description", meta["description"]),
        tag("name", "robots", "noindex"),
        tag("property", "og:type", "article"),
        tag("property", "og:site_name", _SITE),
        tag("property", "og:title", meta["title"]),
        tag("property", "og:description", meta["description"]),
        tag("property", "og:url", meta["url"]),
        tag("name", "twitter:card", "summary_large_image" if meta["image"] else "summary"),
        tag("name", "twitter:title", meta["title"]),
        tag("name", "twitter:description", meta["description"]),
    ]
    if meta["image"]:
        tags += [tag("property", "og:image", meta["image"]), tag("name", "twitter:image", meta["image"])]
    if meta["locale"]:
        tags.append(tag("property", "og:locale", meta["locale"]))
    return "\n    ".join(tags)


@bp.get("/s/<token>")
def share_page(token: str):
    """The SPA shell for a share link, with link-preview tags in its head."""
    dist = current_app.config.get("FRONTEND_DIST") or _DEFAULT_DIST
    try:
        with open(os.path.join(dist, "index.html"), encoding="utf-8") as fh:
            shell = fh.read()
    except OSError:
        return _not_found()
    tags = _meta_tags(preview_meta(token))
    if _TITLE_TAG.search(shell):
        shell = _TITLE_TAG.sub(lambda _m: tags, shell, count=1)
    else:
        shell = shell.replace("</head>", f"    {tags}\n  </head>", 1)
    response = Response(shell, mimetype="text/html")
    # Revoking a link must stop its preview too, and the token stays out of referrers.
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response
