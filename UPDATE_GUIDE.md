# Updating a running site (PythonAnywhere)

Your data lives in `plagiarism_system/instance` and is never overwritten by the zip.

1. Files tab: download the `plagiarism_system/instance` folder as a backup.
2. Files tab: upload the new `plagiarism_system.zip` to /home/YOURUSERNAME (replace the old zip).
3. Bash console:
   ```
   cd ~
   unzip -o plagiarism_system.zip
   workon plagenv
   cd ~/plagiarism_system
   pip install -r requirements.txt
   ```
4. Web tab -> WSGI configuration file: replace its contents with `pythonanywhere_wsgi.py`
   (change YOURUSERNAME). Save.
5. Web tab: click the green Reload button, then open the site.

On the first start the database upgrades itself (new columns/tables are added, old data is kept) and
earlier scans are queued once so they get their TF-IDF vectors. With no background thread, the queue
is processed while pages are open (submitting, or a student's status page refreshing), so just open
Submissions or Settings > Maintenance > Rescan and keep the page open for a moment.
