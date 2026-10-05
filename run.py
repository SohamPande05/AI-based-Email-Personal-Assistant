'''Starts the FastAPI backend and Streamlit frontend together for local development.'''
import subprocess
import sys
import time

backend = subprocess.Popen([
    sys.executable, "-m", "uvicorn",
    "app.main:app", "--reload"
])

time.sleep(2)

frontend = subprocess.Popen([
    sys.executable, "-m", "streamlit",
    "run", "ui/streamlit_app.py"
])

try:
    backend.wait()
    frontend.wait()
except KeyboardInterrupt:
    print("\nStopping both servers...")
finally:
    backend.terminate()
    frontend.terminate()
    backend.wait()
    frontend.wait()
