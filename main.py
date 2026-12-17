import sys

if __name__ == "__main__":
    if sys.argv[1:] == ["--worker"]:
        from core.server.worker import run
    else:
        from core.client.app import run
    try:
        run()
    except Exception:
        if not getattr(sys, "frozen", False):
            raise
        sys.exit(1)
