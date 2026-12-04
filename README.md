# Pocket Deck

Turn any spare smartphone into a low-latency, programmable **Stream Deck** over your local network. Built with **FastAPI**, a config-driven execution engine, and a zero-dependency **PWA** interface.

## Quickstart
```bash
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
uvicorn server:app --host 0.0.0.0 --port 8000
```
