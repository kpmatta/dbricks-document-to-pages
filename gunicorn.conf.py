import os

host = "127.0.0.1" if os.environ.get("PDF_TO_GENIE_LOCAL_OAUTH") == "1" else "0.0.0.0"
bind = f"{host}:{os.environ.get('DATABRICKS_APP_PORT', '8000')}"
workers = 1
threads = 4
timeout = 120
