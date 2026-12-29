#!/usr/bin/env python3
"""Agent CLI entry point."""

import argparse
import json
import logging
import sys


def setup_logging(verbose: bool = False) -> None:
    """Configure logging for the application."""
    from core.paths import ensure_stdio_streams

    ensure_stdio_streams()
    level = logging.DEBUG if verbose else logging.WARNING
    fmt = "%(asctime)s %(levelname)-5s [%(name)s] %(message)s"
    datefmt = "%H:%M:%S"
    logging.basicConfig(level=level, format=fmt, datefmt=datefmt, stream=sys.stderr)
    # Quiet noisy libraries
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)


def main():
    from core.paths import ensure_stdio_streams

    ensure_stdio_streams()
    parser = argparse.ArgumentParser(description="波波蛋 - Local-first personal learning assistant")
    parser.add_argument(
        "-c", "--config",
        default="config.yaml",
        help="Path to config file (default: config.yaml)"
    )
    parser.add_argument(
        "-v", "--verbose",
        action="store_true",
        help="Enable verbose logging (DEBUG level)"
    )
    parser.add_argument(
        "--self-test",
        action="store_true",
        help="Run headless sandbox packaging gate checks and print JSON result",
    )
    subparsers = parser.add_subparsers(dest="command")
    library_parser = subparsers.add_parser("library", help="Manage portable Bobodan libraries")
    library_commands = library_parser.add_subparsers(dest="library_command", required=True)
    library_init = library_commands.add_parser("init", help="Initialize or register a library folder")
    library_init.add_argument("path", nargs="?", help="Library folder (omit with --default)")
    library_init.add_argument("--name")
    library_init.add_argument("--default", action="store_true",
                              help="Use the default folder (Documents/Bobodan 资料库)")
    library_sync = library_commands.add_parser("sync", help="Index changed original materials")
    library_sync.add_argument("path", nargs="?")
    library_commands.add_parser("list", help="List registered libraries")
    web_parser = subparsers.add_parser("web", help="Start the single-process local Web server (P5G.1)")
    from cli.web_serve import build_parser
    build_parser(web_parser)
    diagnose_parser = subparsers.add_parser(
        "diagnose",
        help="Print a redacted health report or export a diagnostic ZIP (read-only)",
    )
    from cli.diagnose import build_parser as build_diagnose_parser
    build_diagnose_parser(diagnose_parser)
    args = parser.parse_args()

    setup_logging(verbose=args.verbose)

    if args.self_test:
        from cli.self_test import run_self_test

        ok, payload = run_self_test()
        print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
        raise SystemExit(0 if ok else 1)

    if args.command == "diagnose":
        from cli.diagnose import run_diagnose
        raise SystemExit(run_diagnose(bundle_path=args.bundle))

    if args.command == "web":
        from cli.web_serve import run_web
        raise SystemExit(run_web(
            host=args.host,
            port=args.port,
            no_browser=args.no_browser,
            dev=args.dev,
            server_info=args.server_info,
        ))

    if args.command == "library":
        from providers.factory import ProviderFactory
        from service.library_service import LibraryService

        service = LibraryService()
        try:
            if args.library_command == "init":
                if args.default:
                    if args.path:
                        parser.error("--default 与 path 不能同时使用")
                    result = service.initialize(service.default_library_path(), name=args.name)
                else:
                    if not args.path:
                        parser.error("需要提供资料库路径，或用 --default 使用默认文件夹")
                    result = service.initialize(args.path, name=args.name)
            elif args.library_command == "sync":
                if args.path:
                    record = service.register(args.path, activate=True)
                    library_id = record["library_id"]
                else:
                    resolved = service.resolve()
                    if resolved is None:
                        parser.error("No active library. Pass a folder path first.")
                    library_id = resolved["library_id"]
                result = service.sync(library_id, ProviderFactory.load_config(args.config))
            else:
                result = service.list_libraries()
        except (OSError, ValueError) as exc:
            parser.error(str(exc))
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return

    parser.print_help()


if __name__ == "__main__":
    main()
