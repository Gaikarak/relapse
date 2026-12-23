"""python -m relapse up | bench"""

from __future__ import annotations

import argparse
import os
import time
from pathlib import Path


def load_env(path: Path = Path(".env")) -> None:
    if path.exists():
        for raw in path.read_text(encoding="utf-8-sig").splitlines():
            key, sep, value = raw.strip().removeprefix("export ").partition("=")
            if sep and not key.startswith("#"):
                os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


def main() -> None:
    load_env()
    p = argparse.ArgumentParser(prog="relapse", description="An on-call agent that remembers what broke last time.")
    sub = p.add_subparsers(dest="command", required=True)
    up = sub.add_parser("up", help="start the shop, the agent and the UI")
    up.add_argument("--host", default="127.0.0.1")
    up.add_argument("--port", type=int, default=int(os.getenv("PORT", "8000")))
    b = sub.add_parser("bench", help="measure the agent with and without memory")
    b.add_argument("--only", nargs="*", help="failure ids")
    b.add_argument("--seed", type=int, default=1)
    b.add_argument("--workers", type=int, default=3)
    b.add_argument("--memory", choices=["local", "cognee"], default="local")
    b.add_argument("--no-save", action="store_true")
    args = p.parse_args()

    if args.command == "up":
        import uvicorn

        print(f"Relapse is starting on http://{args.host}:{args.port}")
        uvicorn.run("relapse.server:create_app", factory=True, host=args.host, port=args.port, log_level="warning", timeout_graceful_shutdown=2)
        return

    from .bench import bench, markdown, save
    from .investigators import from_env

    root, options = Path(os.getenv("RELAPSE_DATA", "data")) / "bench", {}
    if args.memory == "cognee":
        from .cognee_memory import CogneeMemory

        store = CogneeMemory(root / f"cognee-{int(time.time())}")
        options = {"make_memory": store.scoped, "memory_name": "cognee"}
    result = bench(root, from_env(), **options, only=args.only, seed=args.seed, workers=args.workers)
    print("\n" + markdown(result))
    if not args.no_save:
        print("Saved", save(result, Path("results")))


if __name__ == "__main__":
    main()
