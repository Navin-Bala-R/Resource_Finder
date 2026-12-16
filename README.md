# Resource Finder

Type a subject or upload up to 10 images, PDFs, text files, Word documents,
PowerPoint presentations, or Excel spreadsheets (up to 25 MB per file), then
select 2–5 language preferences. The AI tutor also accepts multiple attachments.
You can also copy a supported file and press Ctrl+V in the search area or AI
tutor to attach it directly.
Supported document extensions include `.docx`, `.pptx`, `.xlsx`, `.csv`, and
`.tsv`; legacy binary Office formats (`.doc`, `.ppt`, `.xls`) are not supported.
The AI tutor can generate a question- and answer-grounded visual when one helps
explain a concept. Generated images can be enlarged in the chat.
Tutor chat transcripts are saved in the History drawer on this device and, when
Supabase is configured, across devices.
Gemini identifies the subject and topics, while the app returns language-specific
videos, books, notes and curated sites.

## Run locally
    python -m venv venv && source venv/bin/activate   # Windows: venv\Scripts\activate
    pip install -r requirements.txt
    cp .env.example .env    # fill in the keys
    python app.py           # http://127.0.0.1:5000

## Setup
1. Supabase: create a project, run schema.sql in the SQL Editor, copy URL + key into .env. If the project is already set up, run the updated schema.sql again to create the AI tutor conversation table.
2. Gemini key: https://aistudio.google.com/apikey. The same `GEMINI_API_KEY`
   powers answer and image generation; `GEMINI_IMAGE_MODEL` defaults to
   `gemini-nano-banana-3` and can be changed in `.env`.
3. YouTube key: Google Cloud Console > enable "YouTube Data API v3" > create API key.

## Deploy (Render)
New Web Service > connect repo > Build: `pip install -r requirements.txt`
Start: `gunicorn app:app` > add the .env values as environment variables.
(Vercel suits static frontends; Flask runs more simply on Render.)
