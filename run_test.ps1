cd D:\personal-rag-assistant\backend
& .\.venv\Scripts\python.exe -m pytest app/tests/test_auth_extended.py -q --tb=short 2>&1 | Out-File -Encoding utf8 run.log