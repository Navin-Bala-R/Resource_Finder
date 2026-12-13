import json, math, os
import requests
from dotenv import load_dotenv
from flask import Flask, jsonify, render_template, request
from google import genai
from google.genai import types
from supabase import create_client

load_dotenv()
app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 10 * 1024 * 1024  # 10 MB uploads

GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
gemini = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
YT_KEY = os.environ["YOUTUBE_API_KEY"]
db = None
if os.getenv("SUPABASE_URL") and os.getenv("SUPABASE_KEY"):
    db = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_KEY"])

with open("curated.json", encoding="utf-8") as f:
    CURATED = json.load(f)

ALLOWED = {"image/png", "image/jpeg", "image/webp", "application/pdf", "text/plain"}
LANGUAGES = {
    "English", "Hindi", "Bengali", "Tamil", "Telugu", "Marathi",
    "Gujarati", "Kannada", "Malayalam", "Spanish", "French", "German",
}
PROMPT = (
    "Identify the study subject in this input. Return JSON only: "
    '{"subject": "short name", "topics": ["up to 5 specific topics worth learning"], '
    '"level": "beginner|intermediate|advanced", "category": "one of: '
    + ", ".join(CURATED.keys()) + '"}'
)


def extract_topics(text=None, file=None):
    """Use Gemini to turn typed text or an uploaded file into subject + topics."""
    parts = [PROMPT]
    if file is not None:
        parts.insert(0, types.Part.from_bytes(data=file.read(), mime_type=file.mimetype))
    if text:
        parts.append(f"Input: {text}")
    resp = gemini.models.generate_content(
        model=GEMINI_MODEL,
        contents=parts,
        config=types.GenerateContentConfig(response_mime_type="application/json"),
    )
    return json.loads(resp.text)


def youtube_videos(query, limit=6):
    s = requests.get(
        "https://www.googleapis.com/youtube/v3/search",
        params={"part": "snippet", "q": query + " tutorial", "type": "video",
                "maxResults": 12, "videoEmbeddable": "true", "key": YT_KEY},
        timeout=10,
    ).json()
    ids = [i["id"]["videoId"] for i in s.get("items", [])]
    if not ids:
        return []
    v = requests.get(
        "https://www.googleapis.com/youtube/v3/videos",
        params={"part": "snippet,statistics", "id": ",".join(ids), "key": YT_KEY},
        timeout=10,
    ).json()
    out = []
    for it in v.get("items", []):
        st = it["statistics"]
        views, likes = int(st.get("viewCount", 0)), int(st.get("likeCount", 0))
        score = math.log10(views + 1) * (likes / views if views else 0) * 100
        out.append({
            "id": it["id"],
            "title": it["snippet"]["title"],
            "channel": it["snippet"]["channelTitle"],
            "thumb": it["snippet"]["thumbnails"]["medium"]["url"],
            "views": views,
            "url": f"https://www.youtube.com/watch?v={it['id']}",
            "score": round(score, 2),
        })
    return sorted(out, key=lambda x: x["score"], reverse=True)[:limit]


def curated_sites(category, subject):
    sites = CURATED.get(category) or CURATED["general"]
    return [{"name": s["name"], "desc": s["desc"],
             "url": s["url"].replace("{q}", requests.utils.quote(subject))} for s in sites]


def language_books(subject, topic, language):
    """Create language-specific book searches without requiring another API key."""
    query = f"{subject} {topic} {language}"
    return [
        {
            "name": "Google Books",
            "description": f"Books in {language}",
            "url": f"https://books.google.com/books?q={requests.utils.quote(query)}",
        },
        {
            "name": "Open Library",
            "description": f"Free and borrowable books in {language}",
            "url": f"https://openlibrary.org/search?q={requests.utils.quote(query)}",
        },
    ]


def language_notes(subject, topic, language):
    """Create language-specific note and study-material searches."""
    query = f"{subject} {topic} study notes"
    return [
        {
            "name": "Google Search",
            "description": f"{language} notes and PDFs",
            "url": f"https://www.google.com/search?q={requests.utils.quote(query + ' ' + language + ' PDF')}",
        },
        {
            "name": "Internet Archive",
            "description": f"Archived {language} study material",
            "url": f"https://archive.org/search?query={requests.utils.quote(query + ' ' + language)}",
        },
    ]


def build_response(info, languages):
    subject = info.get("subject", "")
    topics = info.get("topics", [])
    topic_names = topics[:4]
    books = [
        {
            "language": language,
            "items": [
                item
                for topic in topic_names
                for item in language_books(subject, topic, language)
            ],
        }
        for language in languages
    ]
    notes = [
        {
            "language": language,
            "items": [
                item
                for topic in topic_names
                for item in language_notes(subject, topic, language)
            ],
        }
        for language in languages
    ]
    return {
        "subject": subject,
        "level": info.get("level"),
        "languages": languages,
        "topics": [
            {
                "name": t,
                "videos": youtube_videos(f"{subject} {t} {' '.join(languages)}", 3),
            }
            for t in topic_names
        ],
        "videos": youtube_videos(f"{subject} {' '.join(languages)}"),
        "sites": curated_sites(info.get("category", "general"), subject),
        "books": books,
        "notes": notes,
    }


def save_search(kind, query, result):
    if not db:
        return
    try:
        db.table("searches").insert({"kind": kind, "query": query, "result": result}).execute()
    except Exception as e:  # saving history must never break a search
        app.logger.warning("Supabase save failed: %s", e)


@app.get("/")
def index():
    return render_template("index.html")


@app.post("/api/search")
def search():
    text = (request.form.get("text") or "").strip()
    file = request.files.get("file")
    languages = [
        language.strip()
        for language in request.form.get("languages", "").split(",")
        if language.strip()
    ]
    unknown_languages = sorted(set(languages) - LANGUAGES)
    if unknown_languages:
        return jsonify(error="One or more language preferences are not supported."), 400
    if len(languages) < 2 or len(languages) > 5:
        return jsonify(error="Select between 2 and 5 language preferences."), 400
    if len(set(languages)) != len(languages):
        return jsonify(error="Select each language preference only once."), 400
    if not text and not file:
        return jsonify(error="Enter a subject or upload a file."), 400
    if file and file.mimetype not in ALLOWED:
        return jsonify(error="Upload a PNG, JPG, WebP, PDF or TXT file."), 400
    try:
        info = extract_topics(text or None, file)
        result = build_response(info, languages)
    except Exception as e:
        app.logger.exception("search failed")
        return jsonify(error="Could not find resources. Try again in a moment."), 500
    save_search("file" if file else "text", text or file.filename, result)
    return jsonify(result)


@app.get("/api/history")
def history():
    if not db:
        return jsonify([])
    rows = db.table("searches").select("id,kind,query,created_at").order(
        "created_at", desc=True).limit(10).execute()
    return jsonify(rows.data)


if __name__ == "__main__":
    app.run(debug=True)
