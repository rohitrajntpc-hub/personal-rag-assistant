@echo off
cd D:\personal-rag-assistant\backend
call .venv\Scripts\activate
python -m pytest app/tests --collect-only -q >..\collect_output.txt 2>&1
findstr /c:"test_" ..\collect_output.txt | find /v /c "" >..\test_count.txt
type ..\test_count.txt