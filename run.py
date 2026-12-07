"""Start the Plagiarism System:  python run.py   ->  http://127.0.0.1:5000"""
import os
from app import create_app

app = create_app()

if __name__ == "__main__":
    # use_reloader=False keeps a single background scan worker per process
    app.run(host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", 5000)),
            threaded=True, use_reloader=False, debug=False)
