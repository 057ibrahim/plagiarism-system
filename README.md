# Automated Plagiarism Detection System

A browser-based system with Admin, Lecturer and Student dashboards. Submissions are
checked automatically in the background against every file already in the database.

## Quick start
```
pip install -r requirements.txt
python run.py              # open http://127.0.0.1:5000
python seed_demo.py        # optional: demo data (lecturer EMP-001, students CS-21B-45..70, password: password123)
python tests/smoke_test.py # optional: end-to-end test
```
First admin login: **admin / admin123** (you are forced to change the password at first login).

## Workflow
1. Admin creates departments, courses (assigning a lecturer), and registers students/lecturers
   (students can also self-register if enabled in Settings).
2. Lecturer creates an assignment for one of their courses (instructions file, deadline, flag threshold,
   whether students see their similarity %).
3. Student (sees assignments of their department's courses) uploads a file.
4. The web request only saves the file and queues it. A background worker thread claims queued
   rows from the database, extracts text, fingerprints it and compares it with ALL stored submissions
   (scope configurable: all / course / assignment), then writes the similarity, matches and status.
   Pages auto-refresh when the scan finishes.
5. Lecturer/Admin open reports: copying groups (any number of students, found via connected
   matches), the copying pattern map, side-by-side highlighted comparison; then approve or reject.

Each submission records: student ID, assignment ID, submission date, uploaded document,
similarity percentage and status (queued / scanning / awaiting review / approved / rejected / failed).

## Detection method (text based)
Two scores are computed for every pair of documents and combined (Admin > Settings > score method):
1. **TF-IDF + cosine similarity**: documents become TF-IDF vectors (words for prose, 4-token shingles for
   code, IDF computed over all stored documents) and are compared by cosine similarity.
2. **Winnowed k-gram fingerprints**: exact shared passages (also used for the highlighted side-by-side view).
Every submission is also compared with the **reference documents** (model answers, textbook extracts, past
work) lecturers add under *Reference Documents*.

### Details of the fingerprint method
Text extraction (txt, md, code, PDF, DOCX) -> tokens -> k-gram hashes -> winnowing fingerprints,
stored in an inverted index table. Source code ignores comments and normalises identifiers/numbers
so renaming variables doesn't hide copying. Text from the lecturer's instruction/starter file is
not counted as copying. Similarity = shared fingerprints / fingerprints of the smaller file.
Tune k-gram sizes, thresholds and scope in Admin > Settings.

## Scanning modes
`PLAG_SCAN_MODE=thread` (default): a background thread scans queued files.
`PLAG_SCAN_MODE=inline`: no thread; the request that needs it scans (used on PythonAnywhere).

## Evaluating the system
`python evaluate.py` measures accuracy (precision, recall, F1 for each score method), speed and reliability on a
built-in labelled dataset; `--dataset folder` uses your own files with a labels.csv. See `evaluation_results_sample.md`.
Tests: `python tests/smoke_test.py`, `tests/feature_test.py`, `tests/inline_test.py`.

## Notes
* Scanned-image PDFs have no text (no OCR). Deadlines use the server's local time.
* Production: `gunicorn -w 1 --threads 8 wsgi:app` behind HTTPS; set a persistent `instance/` folder.
  Multiple processes are safe (jobs are claimed atomically) but one worker is recommended.
* Data lives in `instance/` (SQLite DB, uploads, secret key). Back it up.
