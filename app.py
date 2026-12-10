"""root entrypoint for vercel flask runtime and local execution."""

from backend.app import app

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=False)
