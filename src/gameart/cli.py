"""A small scriptable CLI. JSON inputs are files, never shell-interpolated bodies."""

import argparse
import base64
import json
import os
import sys
import time
from pathlib import Path

from pydantic import ValidationError

from .errors import ArtError
from .service import ArtService
from .storage import restore_backup


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def parser():
    p = argparse.ArgumentParser(prog="aiga", description="AI Game Art — art direction to engine-ready evidence")
    p.add_argument("--data", default=os.environ.get("AIGA_DATA_DIR", ".art-data"), help="Persistent workspace directory")
    sub = p.add_subparsers(dest="command", required=True)
    serve = sub.add_parser("serve", help="Run the local web studio and background worker")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=7890)
    sub.add_parser("demo", help="Create the explicit local recipe demonstration")
    sub.add_parser("projects")
    inspect = sub.add_parser("inspect")
    inspect.add_argument("project_id")
    for command in ("project-create", "style-publish", "asset-add", "generate", "review", "evaluate", "score"):
        cmd = sub.add_parser(command)
        if command != "project-create":
            cmd.add_argument("id", help="Project, asset, attempt or evaluation ID for this action")
        cmd.add_argument("--file", required=True, help="UTF-8 JSON request")
        if command == "generate":
            cmd.add_argument("--run", action="store_true", help="Execute once in this process after reservation")
    asset = sub.add_parser("asset")
    asset.add_argument("asset_id")
    brief = sub.add_parser("brief")
    brief.add_argument("asset_id")
    ingest = sub.add_parser("ingest")
    ingest.add_argument("attempt_id")
    ingest.add_argument("image")
    ingest.add_argument("--actor", default="cli")
    ingest.add_argument("--actual-cost", type=float)
    poll = sub.add_parser("poll")
    poll.add_argument("attempt_id")
    resolve = sub.add_parser("resolve")
    resolve.add_argument("attempt_id")
    resolve.add_argument("--note", required=True)
    resolve.add_argument("--actual-cost", type=float)
    rebase = sub.add_parser("rebase")
    rebase.add_argument("asset_id")
    rebase.add_argument("style_id")
    export = sub.add_parser("export")
    export.add_argument("project_id")
    export.add_argument("--target", choices=["godot", "phaser", "generic"], default="godot")
    export.add_argument("--assets", nargs="*", default=[])
    export.add_argument("--validate", action="store_true")
    export.add_argument("--zip", action="store_true")
    validate = sub.add_parser("validate-export")
    validate.add_argument("export_id")
    worker = sub.add_parser("worker")
    worker.add_argument("--once", action="store_true")
    backup = sub.add_parser("backup")
    backup.add_argument("destination")
    restore = sub.add_parser("restore")
    restore.add_argument("archive")
    sub.add_parser("providers")
    benchmark = sub.add_parser("benchmark", help="Summarize recorded trials without inventing winners")
    benchmark.add_argument("file", help="JSONL trial file")
    sub.add_parser("mcp", help="Serve Model Context Protocol over stdio")
    return p


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        if args.command == "restore":
            result = restore_backup(args.archive, args.data)
        elif args.command == "benchmark":
            from .benchmark import benchmark_file
            result = benchmark_file(args.file)
        elif args.command == "serve":
            if args.host not in ("127.0.0.1", "::1", "localhost") and not os.environ.get("AIGA_TOKEN"):
                raise ArtError("token_required", "Set AIGA_TOKEN before binding beyond loopback")
            import uvicorn
            from .api import create_app
            uvicorn.run(create_app(args.data), host=args.host, port=args.port, access_log=False)
            return
        elif args.command == "mcp":
            from .mcp_server import create_mcp
            create_mcp(args.data).run(transport="stdio")
            return
        else:
            service = ArtService(args.data)
            if args.command == "projects":
                result = service.list_projects()
            elif args.command == "inspect":
                result = service.project_detail(args.project_id)
            elif args.command == "project-create":
                result = service.create_project(read_json(args.file))
            elif args.command == "style-publish":
                result = service.publish_style(args.id, read_json(args.file))
            elif args.command == "asset-add":
                result = service.add_asset(args.id, read_json(args.file))
            elif args.command == "generate":
                result = service.queue_generation(args.id, read_json(args.file))
                if args.run:
                    result = service.run_attempt(result["id"])
            elif args.command == "review":
                result = service.review(args.id, read_json(args.file))
            elif args.command == "evaluate":
                result = service.create_evaluation(args.id, read_json(args.file))
            elif args.command == "score":
                result = service.score_evaluation(args.id, read_json(args.file))
            elif args.command == "asset":
                result = service.asset(args.asset_id)
            elif args.command == "brief":
                result = service.brief(args.asset_id)
            elif args.command == "ingest":
                path = Path(args.image)
                result = service.ingest_attempt(args.attempt_id, {
                    "filename": path.name, "data_base64": base64.b64encode(path.read_bytes()).decode(),
                    "actor": args.actor, "actual_cost": args.actual_cost})
            elif args.command == "poll":
                result = service.poll_attempt(args.attempt_id)
            elif args.command == "resolve":
                result = service.resolve_attempt(args.attempt_id, {"note": args.note, "actual_cost": args.actual_cost})
            elif args.command == "rebase":
                result = service.rebase_asset(args.asset_id, args.style_id)
            elif args.command == "export":
                result = service.create_export(args.project_id, {"target": args.target, "asset_ids": args.assets})
                if args.validate:
                    result = service.validate_export(result["id"])
                if args.zip:
                    result["archive"] = str(service.export_archive(result["id"]))
            elif args.command == "validate-export":
                result = service.validate_export(args.export_id)
            elif args.command == "demo":
                result = service.seed_demo()
            elif args.command == "providers":
                from .providers import provider_status
                result = provider_status()
            elif args.command == "backup":
                result = service.store.backup(args.destination)
            elif args.command == "worker":
                while True:
                    result = service.worker_once()
                    if args.once:
                        break
                    time.sleep(3 if result else 1)
            else:
                raise ArtError("command", "Unknown command")
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    except (ArtError, ValidationError, ValueError, OSError) as exc:
        if isinstance(exc, ArtError):
            error = {"error": exc.message, "code": exc.code}
        elif isinstance(exc, ValidationError):
            error = {"error": "Invalid input", "code": "validation",
                     "details": [{"field": ".".join(map(str, e["loc"])), "message": e["msg"]} for e in exc.errors()]}
        else:
            error = {"error": str(exc), "code": "input_error"}
        print(json.dumps(error, ensure_ascii=False), file=sys.stderr)
        raise SystemExit(2) from None
    except KeyboardInterrupt:
        raise SystemExit(130) from None


if __name__ == "__main__":
    main()
