"""Start the API and the UI together:  python run.py"""
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
API_URL = "http://127.0.0.1:8000"


def wait_for_api(process: subprocess.Popen, seconds: int = 60) -> bool:
    for _ in range(seconds):
        if process.poll() is not None:
            return False
        try:
            urllib.request.urlopen(f"{API_URL}/health", timeout=2).close()
            return True
        except OSError:
            time.sleep(1)
    return False


def main() -> int:
    api = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port", "8000"], cwd=ROOT)
    ui = None
    try:
        if not wait_for_api(api):
            print("The API did not start. See the error above.")
            return 1
        ui = subprocess.Popen([sys.executable, "-m", "streamlit", "run", "ui/streamlit_app.py",
                               "--server.port", "8501", "--server.headless", "true",
                               "--browser.gatherUsageStats", "false"],
                              cwd=ROOT, env={**os.environ, "API_URL": API_URL})
        print(f"\n  UI:       http://localhost:8501\n  API docs: {API_URL}/docs\n  Stop with Ctrl+C\n")
        while api.poll() is None and ui.poll() is None:
            time.sleep(1)
        return 1
    except KeyboardInterrupt:
        return 0
    finally:
        for process in (ui, api):
            if process and process.poll() is None:
                process.terminate()


if __name__ == "__main__":
    sys.exit(main())
