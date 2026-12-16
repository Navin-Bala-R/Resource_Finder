import json
import math
import os
import uuid
from datetime import datetime, timezone
from io import BytesIO

import requests
import httpx
from dotenv import load_dotenv
from flask import Flask, jsonify, render_template, request
from google import genai
from google.genai import errors
from google.genai import types
from docx import Document
from openpyxl import load_workbook
from pptx import Presentation
from supabase import create_client

load_dotenv()
app = Flask(__name__)
MAX_UPLOAD_FILE_BYTES = 25 * 1024 * 1024
MAX_UPLOAD_FILES = 10
app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD_FILE_BYTES * MAX_UPLOAD_FILES + 128 * 1024

GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
GEMINI_IMAGE_MODEL = os.getenv("GEMINI_IMAGE_MODEL", "gemini-nano-banana-3")
gemini = genai.Client(
    api_key=os.environ["GEMINI_API_KEY"],
    http_options=types.HttpOptions(timeout=60_000),
)
YT_KEY = os.environ["YOUTUBE_API_KEY"]
db = None
if os.getenv("SUPABASE_URL") and os.getenv("SUPABASE_KEY"):
    db = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_KEY"])

with open("curated.json", encoding="utf-8") as f:
    CURATED = json.load(f)

UPLOAD_MIME_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".pdf": "application/pdf",
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".csv": "text/csv",
    ".tsv": "text/tab-separated-values",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}
LANGUAGES = {
    "English", "Hindi", "Bengali", "Tamil", "Telugu", "Marathi",
    "Gujarati", "Kannada", "Malayalam", "Spanish", "French", "German",
}
PROMPT = (
    "Identify the study subject in this input and break it into a comprehensive learning roadmap. "
    "Return JSON only with this exact schema: "
    '{"subject": "short name", '
    '"overview": "2 concise sentences explaining what this subject is about and how to approach it", '
    '"topics": ['
    '{"name": "specific topic title", '
    '"summary": "1-2 concise sentences explaining this topic", '
    '"key_concepts": ["3 to 5 key terms, formulas, or concepts"], '
    '"practice_hint": "1 short practical exercise or problem prompt for this topic"}'
    '], '
    '"level": "beginner|intermediate|advanced", '
    '"category": "one of: ' + ", ".join(CURATED.keys()) + '"}. '
    "Include 5 to 7 well-ordered topics."
)


def extract_topics(text=None, files=None):
    """Use Gemini to turn typed text or uploaded files into subject + structured topics."""
    parts = [uploaded_file_part(file) for file in (files or [])]
    parts.append(PROMPT)
    if text:
        parts.append(f"Input: {text}")
    resp = gemini.models.generate_content(
        model=GEMINI_MODEL,
        contents=parts,
        config=types.GenerateContentConfig(response_mime_type="application/json"),
    )
    return json.loads(resp.text)


def office_file_text(file, extension):
    data = file.read()
    if extension == ".docx":
        document = Document(BytesIO(data))
        content = [paragraph.text for paragraph in document.paragraphs if paragraph.text]
        content.extend(
            "\t".join(cell.text for cell in row.cells)
            for table in document.tables
            for row in table.rows
        )
    elif extension == ".pptx":
        presentation = Presentation(BytesIO(data))
        content = []
        for slide in presentation.slides:
            for shape in slide.shapes:
                if shape.has_text_frame and shape.text.strip():
                    content.append(shape.text.strip())
                if shape.has_table:
                    content.extend(
                        "\t".join(cell.text for cell in row.cells)
                        for row in shape.table.rows
                    )
    else:
        workbook = load_workbook(BytesIO(data), read_only=True, data_only=True)
        content = []
        for sheet in workbook.worksheets:
            content.append(f"Sheet: {sheet.title}")
            content.extend(
                "\t".join("" if value is None else str(value) for value in row)
                for row in sheet.iter_rows(values_only=True)
            )
        workbook.close()
    return "\n".join(content)


def uploaded_file_part(file):
    extension = os.path.splitext(file.filename)[1].lower()
    mime_type = UPLOAD_MIME_TYPES[extension]
    if extension in {".docx", ".pptx", ".xlsx"}:
        content = office_file_text(file, extension)
        return f"Content from {file.filename}:\n{content}"
    if extension in {".txt", ".md", ".csv", ".tsv"}:
        content = file.read().decode("utf-8-sig")
        return f"Content from {file.filename}:\n{content}"
    return types.Part.from_bytes(data=file.read(), mime_type=mime_type)


def validate_uploads(files):
    if len(files) > MAX_UPLOAD_FILES:
        return f"Upload up to {MAX_UPLOAD_FILES} files at once."
    for file in files:
        extension = os.path.splitext(file.filename)[1].lower()
        if extension not in UPLOAD_MIME_TYPES:
            return "Upload PNG, JPG, WebP, PDF, TXT, MD, CSV, TSV, DOCX, PPTX or XLSX files."
        file.stream.seek(0, os.SEEK_END)
        size = file.stream.tell()
        file.stream.seek(0)
        if size > MAX_UPLOAD_FILE_BYTES:
            return "Each file must be 25 MB or smaller."
    return None


def create_chat_visual_plan(question, answer):
    prompt = (
        "Decide whether one AI-generated educational visual would materially improve this tutor answer. "
        "Skip greetings, simple facts, yes/no answers, and explanations that are already clear without a visual. "
        "For useful visuals, create a precise image-generation prompt grounded only in the question and answer. "
        "Choose a diagram, flowchart, scientific or technical illustration, architecture/workflow diagram, "
        "or step-by-step visual as appropriate. Do not add facts, components, or relationships not stated in "
        "the answer. Keep labels short and avoid dense or decorative text. Return JSON only with this schema: "
        '{"generate": true|false, "prompt": "image prompt or empty string", "alt": "concise accessible description"}.'
        f"\nQuestion:\n{question[:2500]}\n\nTutor answer:\n{answer[:7000]}"
    )
    try:
        response = gemini.models.generate_content(
            model=GEMINI_MODEL,
            contents=[prompt],
            config=types.GenerateContentConfig(response_mime_type="application/json"),
        )
        plan = json.loads(response.text or "")
    except (errors.APIError, httpx.RequestError, ValueError, TypeError) as exc:
        app.logger.warning("chat visual planning failed: %s", exc)
        return None, True

    if not isinstance(plan, dict):
        app.logger.warning("chat visual planning returned an invalid response")
        return None, True
    image_prompt = plan.get("prompt")
    if plan.get("generate") is not True:
        return None, False
    if not isinstance(image_prompt, str) or not image_prompt.strip():
        app.logger.warning("chat visual planning returned no image prompt")
        return None, True
    return {
        "prompt": image_prompt[:3000],
        "alt": str(plan.get("alt") or "AI-generated educational visual")[:240],
    }, False


def generate_chat_visual(question, answer):
    plan, failed = create_chat_visual_plan(question, answer)
    if not plan:
        return None, failed

    try:
        interaction = gemini.interactions.create(
            model=GEMINI_IMAGE_MODEL,
            input=plan["prompt"],
            response_format={
                "type": "image",
                "mime_type": "image/jpeg",
                "aspect_ratio": "4:3",
                "image_size": "1K",
            },
            timeout=90,
        )
    except (errors.APIError, httpx.RequestError) as exc:
        app.logger.warning("chat image generation failed: %s", exc)
        return None, True

    image = getattr(interaction, "output_image", None)
    image_data = getattr(image, "data", None)
    if not isinstance(image_data, str) or not image_data:
        app.logger.warning("chat image generation returned no image data")
        return None, True
    if len(image_data) > 6 * 1024 * 1024:
        app.logger.warning("chat image generation returned an oversized image")
        return None, True
    mime_type = getattr(image, "mime_type", None) or "image/jpeg"
    if mime_type not in {"image/jpeg", "image/png", "image/webp"}:
        app.logger.warning("chat image generation returned an unsupported image type")
        return None, True
    return {
        "data": image_data,
        "mime_type": mime_type,
        "alt": plan["alt"],
    }, False


def youtube_videos(query, limit=6):
    try:
        s = requests.get(
            "https://www.googleapis.com/youtube/v3/search",
            params={
                "part": "snippet",
                "q": f"{query} tutorial",
                "type": "video",
                "maxResults": max(12, limit * 2),
                "videoEmbeddable": "true",
                "key": YT_KEY,
            },
            timeout=10,
        ).json()
    except requests.RequestException:
        return []

    ids = [i["id"]["videoId"] for i in s.get("items", []) if i.get("id", {}).get("videoId")]
    if not ids:
        return []

    try:
        v = requests.get(
            "https://www.googleapis.com/youtube/v3/videos",
            params={"part": "snippet,statistics", "id": ",".join(ids[:20]), "key": YT_KEY},
            timeout=10,
        ).json()
    except requests.RequestException:
        return []

    out = []
    for it in v.get("items", []):
        st = it.get("statistics", {})
        views, likes = int(st.get("viewCount", 0)), int(st.get("likeCount", 0))
        score = math.log10(views + 1) * (likes / views if views else 0) * 100
        thumbs = it.get("snippet", {}).get("thumbnails", {})
        thumb_url = (thumbs.get("medium") or thumbs.get("default") or {}).get("url", "")
        out.append({
            "id": it["id"],
            "title": it["snippet"]["title"],
            "channel": it["snippet"]["channelTitle"],
            "thumb": thumb_url,
            "views": views,
            "url": f"https://www.youtube.com/watch?v={it['id']}",
            "score": round(score, 2),
        })
    return sorted(out, key=lambda x: x["score"], reverse=True)[:limit]


def multi_lang_videos(base_query, languages, limit=6):
    """Query YouTube cleanly per language and deduplicate so results stay relevant and plentiful."""
    seen = {}
    lang_list = languages[:3] if languages else []
    for lang in lang_list:
        q = base_query if lang == "English" else f"{base_query} {lang}"
        for vid in youtube_videos(q, limit=limit):
            if vid["id"] not in seen or vid["score"] > seen[vid["id"]]["score"]:
                seen[vid["id"]] = vid
    if len(seen) < limit:
        for vid in youtube_videos(base_query, limit=limit):
            if vid["id"] not in seen:
                seen[vid["id"]] = vid
    return sorted(seen.values(), key=lambda x: x["score"], reverse=True)[:limit]


def curated_sites(category, subject):
    sites = CURATED.get(category) or CURATED["general"]
    return [
        {
            "name": s["name"],
            "desc": s["desc"],
            "url": s["url"].replace("{q}", requests.utils.quote(subject)),
        }
        for s in sites
    ]


def language_books(subject, topic, language):
    """Create language-specific book searches without requiring another API key."""
    lang_suffix = "" if language == "Any Language" else f" {language}"
    query = f"{subject} {topic}{lang_suffix}"
    q_enc = requests.utils.quote(query)
    return [
        {
            "name": "Google Books",
            "topic": topic,
            "description": f"{topic} books ({language})",
            "url": f"https://books.google.com/books?q={q_enc}",
        },
        {
            "name": "Open Library",
            "topic": topic,
            "description": f"Free & borrowable books on {topic} ({language})",
            "url": f"https://openlibrary.org/search?q={q_enc}",
        },
        {
            "name": "Internet Archive Books",
            "topic": topic,
            "description": f"Digital textbooks on {topic} ({language})",
            "url": f"https://archive.org/search?query={q_enc}&and[]=mediatype%3A%22texts%22",
        },
    ]


def language_notes(subject, topic, language):
    """Create language-specific note, article, and study-material searches."""
    lang_suffix = "" if language == "Any Language" else f" {language}"
    query = f"{subject} {topic} study notes"
    q_pdf = requests.utils.quote(f"{query}{lang_suffix} PDF")
    q_arch = requests.utils.quote(f"{query}{lang_suffix}")
    q_scholar = requests.utils.quote(f"{subject} {topic}")
    q_slides = requests.utils.quote(f"{subject} {topic} lecture slides filetype:pdf")
    return [
        {
            "name": "PDF Notes & Handouts",
            "topic": topic,
            "description": f"{topic} PDF notes ({language})",
            "url": f"https://www.google.com/search?q={q_pdf}",
        },
        {
            "name": "Lecture Slides",
            "topic": topic,
            "description": f"University slide decks for {topic}",
            "url": f"https://www.google.com/search?q={q_slides}",
        },
        {
            "name": "Internet Archive",
            "topic": topic,
            "description": f"Archived {language} study material for {topic}",
            "url": f"https://archive.org/search?query={q_arch}",
        },
        {
            "name": "Google Scholar",
            "topic": topic,
            "description": f"Academic papers & surveys on {topic}",
            "url": f"https://scholar.google.com/scholar?q={q_scholar}",
        },
    ]


def topic_study_links(subject, topic_name, category, primary_language):
    """Provide rich per-topic articles, notes, books, and practice problem links."""
    q_topic = requests.utils.quote(f"{subject} {topic_name}")
    q_practice = requests.utils.quote(f"{subject} {topic_name} practice problems with solutions")
    q_cheatsheet = requests.utils.quote(f"{subject} {topic_name} cheat sheet summary PDF")
    lang_part = "" if primary_language == "Any Language" else f" {primary_language}"
    q_books = requests.utils.quote(f"{subject} {topic_name}{lang_part}")

    links = [
        {
            "type": "Reference",
            "name": "Wikipedia Guide",
            "description": f"Structured encyclopedic overview of {topic_name}",
            "url": f"https://en.wikipedia.org/w/index.php?search={q_topic}",
        },
        {
            "type": "Notes",
            "name": "Cheat Sheet & Notes PDF",
            "description": f"Quick revision sheets and summary PDFs for {topic_name}",
            "url": f"https://www.google.com/search?q={q_cheatsheet}",
        },
        {
            "type": "Practice",
            "name": "Worked Problems & Exercises",
            "description": f"Practice questions and worked solutions on {topic_name}",
            "url": f"https://www.google.com/search?q={q_practice}",
        },
        {
            "type": "Papers",
            "name": "Google Scholar",
            "description": f"Academic articles and deep dives on {topic_name}",
            "url": f"https://scholar.google.com/scholar?q={q_topic}",
        },
        {
            "type": "Books",
            "name": "Open Library",
            "description": f"Free digital chapters & textbooks on {topic_name}",
            "url": f"https://openlibrary.org/search?q={q_books}",
        },
        {
            "type": "Books",
            "name": "Google Books",
            "description": f"Book previews and references on {topic_name}",
            "url": f"https://books.google.com/books?q={q_books}",
        },
    ]

    if category == "programming":
        links.append({
            "type": "Practice",
            "name": "GeeksforGeeks Examples",
            "description": f"Code walkthroughs & exercises for {topic_name}",
            "url": f"https://www.geeksforgeeks.org/search/?q={q_topic}",
        })
    elif category in {"science", "engineering", "mathematics"}:
        links.append({
            "type": "Courseware",
            "name": "MIT OpenCourseWare",
            "description": f"University lectures and problem sets for {topic_name}",
            "url": f"https://ocw.mit.edu/search/?q={q_topic}",
        })
    else:
        links.append({
            "type": "Lessons",
            "name": "Khan Academy",
            "description": f"Guided interactive lessons on {topic_name}",
            "url": f"https://www.khanacademy.org/search?page_search_query={q_topic}",
        })

    return links


def normalize_topic(raw):
    if isinstance(raw, dict):
        return {
            "name": str(raw.get("name", "")).strip(),
            "summary": str(raw.get("summary", "")).strip(),
            "key_concepts": [str(c).strip() for c in raw.get("key_concepts", []) if str(c).strip()][:5],
            "practice_hint": str(raw.get("practice_hint", "")).strip(),
        }
    return {
        "name": str(raw).strip(),
        "summary": "",
        "key_concepts": [],
        "practice_hint": "",
    }


def build_response(info, languages):
    subject = info.get("subject", "")
    category = info.get("category", "general")
    raw_topics = info.get("topics", [])
    topics = [normalize_topic(t) for t in raw_topics if (t.get("name") if isinstance(t, dict) else t)][:7]
    topic_names = [t["name"] for t in topics]

    resource_languages = languages if languages else ["Any Language"]
    primary_language = resource_languages[0]

    books = [
        {
            "language": language,
            "items": [
                item
                for topic in topic_names
                for item in language_books(subject, topic, language)
            ],
        }
        for language in resource_languages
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
        for language in resource_languages
    ]
    return {
        "subject": subject,
        "overview": info.get("overview", ""),
        "level": info.get("level"),
        "category": category,
        "languages": languages,
        "topics": [
            {
                "name": t["name"],
                "summary": t["summary"],
                "key_concepts": t["key_concepts"],
                "practice_hint": t["practice_hint"],
                "videos": multi_lang_videos(f"{subject} {t['name']}", languages, limit=6),
                "resources": topic_study_links(subject, t["name"], category, primary_language),
            }
            for t in topics
        ],
        "videos": multi_lang_videos(subject, languages, limit=10),
        "sites": curated_sites(category, subject),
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


def save_chat(conversation_id, title, subject, topic, level, languages, messages):
    if not db:
        return None
    try:
        db.table("ai_conversations").upsert({
            "id": conversation_id,
            "title": title,
            "subject": subject,
            "topic": topic,
            "level": level,
            "languages": languages,
            "messages": messages,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }).execute()
    except Exception as e:
        app.logger.warning("Supabase chat history save failed: %s", e)
        return False
    return True


@app.get("/")
def index():
    return render_template("index.html")


@app.post("/api/search")
def search():
    text = (request.form.get("text") or "").strip()
    files = [
        file
        for file in request.files.getlist("files") + request.files.getlist("file")
        if file.filename
    ]
    languages = list(dict.fromkeys(
        language.strip()
        for language in request.form.get("languages", "").split(",")
        if language.strip()
    ))
    unknown_languages = sorted(set(languages) - LANGUAGES)
    if unknown_languages:
        return jsonify(error="One or more language preferences are not supported."), 400
    if not text and not files:
        return jsonify(error="Enter a subject or upload a file."), 400
    upload_error = validate_uploads(files)
    if upload_error:
        return jsonify(error=upload_error), 400
    try:
        info = extract_topics(text or None, files)
        result = build_response(info, languages)
    except Exception:
        app.logger.exception("search failed")
        return jsonify(error="Could not find resources. Try again in a moment."), 500
    query = text or ", ".join(file.filename for file in files)
    save_search("file" if files else "text", query, result)
    return jsonify(result)


@app.post("/api/chat")
def chat():
    """Interactive AI study tutor that solves problems and answers questions."""
    if request.is_json:
        payload = request.get_json(silent=True) or {}
        message = (payload.get("message") or "").strip()
        subject = (payload.get("subject") or "").strip()
        topic = (payload.get("topic") or "").strip()
        level = (payload.get("level") or "").strip()
        languages = payload.get("languages") or []
        history = payload.get("history") or []
        conversation_id = (payload.get("conversation_id") or "").strip()
        files = []
    else:
        message = (request.form.get("message") or "").strip()
        subject = (request.form.get("subject") or "").strip()
        topic = (request.form.get("topic") or "").strip()
        level = (request.form.get("level") or "").strip()
        languages = [l.strip() for l in (request.form.get("languages") or "").split(",") if l.strip()]
        try:
            history = json.loads(request.form.get("history") or "[]")
        except json.JSONDecodeError:
            history = []
        conversation_id = (request.form.get("conversation_id") or "").strip()
        files = [
            file
            for file in request.files.getlist("files") + request.files.getlist("file")
            if file.filename
        ]

    if not message and not files:
        return jsonify(error="Ask a question or attach a problem image/file."), 400
    upload_error = validate_uploads(files)
    if upload_error:
        return jsonify(error=upload_error), 400

    if not isinstance(history, list):
        history = []
    history = [
        {
            "role": "user" if turn.get("role") == "user" else "model",
            "text": str(turn.get("text") or "").strip(),
            "attachmentName": str(turn.get("attachmentName") or "").strip(),
        }
        for turn in history
        if isinstance(turn, dict) and str(turn.get("text") or "").strip()
    ]

    context_bits = []
    if subject:
        context_bits.append(f"Active subject: {subject}")
    if topic:
        context_bits.append(f"Focused topic: {topic}")
    if level:
        context_bits.append(f"Student level: {level}")
    if languages:
        context_bits.append(f"Preferred languages: {', '.join(languages)}")

    system_prompt = (
        "You are StudyMATE AI, a friendly, rigorous academic tutor and problem-solving assistant. "
        "Help the student understand concepts, solve homework or exam questions step by step, "
        "verify their work, and provide clear examples. Format equations, code, and steps cleanly. "
        "Keep answers concise but thorough, and end with a helpful follow-up suggestion when appropriate."
    )
    if context_bits:
        system_prompt += "\nContext: " + " | ".join(context_bits)

    parts = [system_prompt]
    for turn in history[-8:]:
        role = "Student" if turn.get("role") == "user" else "Tutor"
        text = str(turn.get("text") or "").strip()
        if text:
            parts.append(f"{role}: {text}")

    for file in files:
        parts.append(uploaded_file_part(file))
    parts.append(f"Student: {message or 'Please analyze and solve the attached material step by step.'}")

    try:
        resp = gemini.models.generate_content(model=GEMINI_MODEL, contents=parts)
    except Exception:
        app.logger.exception("chat failed")
        return jsonify(error="StudyMATE AI could not answer right now. Try again in a moment."), 500
    reply = resp.text or ""
    image, image_error = generate_chat_visual(
        message or "Explain the attached study material",
        reply,
    )
    conversation_id = conversation_id or uuid.uuid4().hex
    user_message = message or "Please help me solve the attached problem."
    messages = history + [{
        "role": "user",
        "text": user_message,
        "attachmentName": ", ".join(file.filename for file in files),
    }, {"role": "model", "text": reply}]
    title = next(
        (turn["text"] for turn in messages if turn["role"] == "user"),
        "AI Tutor chat",
    )[:120]
    history_saved = save_chat(
        conversation_id,
        title,
        subject,
        topic,
        level,
        languages,
        messages,
    )
    return jsonify(
        reply=reply,
        images=[image] if image else [],
        image_error=image_error,
        conversation_id=conversation_id,
        history_saved=history_saved,
    )


@app.errorhandler(413)
def request_too_large(_error):
    return jsonify(error="Upload up to 10 files, each no larger than 25 MB."), 413


@app.post("/api/quiz")
def quiz():
    """Generate a short 5-question multiple-choice check for a completed topic."""
    payload = request.get_json(silent=True) or {}
    subject = (payload.get("subject") or "").strip()
    topic = (payload.get("topic") or "").strip()
    level = (payload.get("level") or "intermediate").strip()
    key_concepts = payload.get("key_concepts") or []
    languages = payload.get("languages") or []

    if not topic:
        return jsonify(error="Topic is required to generate a test."), 400

    concepts_str = ", ".join(str(c) for c in key_concepts[:6]) if key_concepts else "core principles"
    lang_hint = f" Write questions in {languages[0]} if natural, otherwise clear English." if languages else ""

    quiz_prompt = (
        f"Create a concise 5-question multiple-choice mini-test to verify mastery of the topic '{topic}' "
        f"(within subject '{subject or topic}', level '{level}', covering: {concepts_str}).{lang_hint} "
        "Mix conceptual understanding and practical problem-solving. Return JSON only with this exact schema: "
        '{"topic": "topic name", "questions": ['
        '{"question": "clear question text", '
        '"options": ["option A", "option B", "option C", "option D"], '
        '"correct_index": 0, '
        '"explanation": "1-2 sentences explaining why the correct answer is right"}'
        "]}"
    )

    try:
        resp = gemini.models.generate_content(
            model=GEMINI_MODEL,
            contents=[quiz_prompt],
            config=types.GenerateContentConfig(response_mime_type="application/json"),
        )
        data = json.loads(resp.text)
        raw_qs = data.get("questions") or []
        questions = []
        for q in raw_qs[:5]:
            opts = [str(o) for o in (q.get("options") or [])][:4]
            if len(opts) < 2:
                continue
            idx = int(q.get("correct_index", 0))
            if idx < 0 or idx >= len(opts):
                idx = 0
            questions.append({
                "question": str(q.get("question", "")).strip(),
                "options": opts,
                "correct_index": idx,
                "explanation": str(q.get("explanation", "")).strip(),
            })
        if not questions:
            raise ValueError("Empty quiz returned")
        return jsonify(topic=data.get("topic") or topic, questions=questions)
    except Exception:
        app.logger.exception("quiz generation failed")
        return jsonify(error="Could not generate the topic test right now. Try again."), 500


@app.get("/api/history")
def history():
    if not db:
        return jsonify([])
    rows = db.table("searches").select("id,kind,query,created_at").order(
        "created_at", desc=True).limit(10).execute()
    return jsonify(rows.data)


@app.get("/api/chats")
def chat_history():
    if not db:
        return jsonify([])
    try:
        rows = db.table("ai_conversations").select(
            "id,title,subject,topic,created_at,updated_at"
        ).order("updated_at", desc=True).limit(20).execute()
    except Exception:
        app.logger.exception("chat history load failed")
        return jsonify(error="Could not load tutor chat history."), 500
    return jsonify(rows.data)


@app.get("/api/chats/<conversation_id>")
def chat_history_item(conversation_id):
    if not db:
        return jsonify(error="Tutor chat history is not configured."), 404
    try:
        rows = db.table("ai_conversations").select(
            "id,title,subject,topic,level,languages,messages,created_at,updated_at"
        ).eq("id", conversation_id).limit(1).execute()
    except Exception:
        app.logger.exception("tutor chat load failed")
        return jsonify(error="Could not load this tutor chat."), 500
    if not rows.data:
        return jsonify(error="Tutor chat not found."), 404
    return jsonify(rows.data[0])


if __name__ == "__main__":
    app.run(debug=True)
