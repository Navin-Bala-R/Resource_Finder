# Resource Finder

Type a subject or upload an image/PDF, then select 2–5 language preferences.
Gemini identifies the subject and topics, while the app returns language-specific
videos, books, notes and curated sites.

## Run locally
    python -m venv venv && source venv/bin/activate   # Windows: venv\Scripts\activate
    pip install -r requirements.txt
    cp .env.example .env    # fill in the keys
    python app.py           # http://127.0.0.1:5000

## Setup
1. Supabase: create a project, run schema.sql in the SQL Editor, copy URL + key into .env.
2. Gemini key: https://aistudio.google.com/apikey
3. YouTube key: Google Cloud Console > enable "YouTube Data API v3" > create API key.

## Deploy (Render)
New Web Service > connect repo > Build: `pip install -r requirements.txt`
Start: `gunicorn app:app` > add the .env values as environment variables.
(Vercel suits static frontends; Flask runs more simply on Render.)
