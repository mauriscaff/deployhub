$ErrorActionPreference = "Stop"

$repo = "C:\Users\mscaff\Desktop\deployhub"
Set-Location $repo

$env:DATABASE_URL = "sqlite+aiosqlite:///./deployhub-dev.db"
$env:PYTHONPATH = $repo

& "$repo\.venv\Scripts\python.exe" -m uvicorn app.main:app --host 127.0.0.1 --port 8012 --log-level info *>> "$repo\deployhub-8012.scheduled.log"
