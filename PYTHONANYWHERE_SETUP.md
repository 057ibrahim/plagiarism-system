# Deploying on PythonAnywhere (free plan)

1. Sign up at pythonanywhere.com (Beginner/free). Your site will be https://YOURUSERNAME.pythonanywhere.com
2. **Files** tab -> upload `plagiarism_system.zip` to your home folder.
3. **Consoles** -> Bash:
   ```
   unzip plagiarism_system.zip
   mkvirtualenv --python=python3.12 plagenv      # use python3.13 if 3.12 isn't listed
   cd ~/plagiarism_system
   pip install -r requirements.txt
   ```
4. **Web** tab -> Add a new web app -> Manual configuration -> same Python version as step 3.
5. Web tab settings:
   * Virtualenv: `/home/YOURUSERNAME/.virtualenvs/plagenv`
   * Static files: URL `/static/`  ->  Directory `/home/YOURUSERNAME/plagiarism_system/app/static`
   * WSGI configuration file: open it, delete everything, paste the contents of `pythonanywhere_wsgi.py`
     and change YOURUSERNAME. (It sets PLAG_SCAN_MODE=inline so scanning needs no background thread.)
   * Force HTTPS: ON
6. Click the green **Reload** button, then open your site. Log in `admin` / `admin123` and set a new password.
7. Admin > Settings: untick "Let students create their own accounts" if you want only registered users.

Monthly: free web apps expire - open the Web tab and click "Run until 1 month from today".
Backup: download the `plagiarism_system/instance` folder (database, uploads, secret key).
Errors: Web tab -> Error log.
