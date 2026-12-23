import argparse
import json
import sys
from typing import Any, NoReturn

from . import __version__, mcp, service, watch
from .commands import COMMANDS
from .errors import TerminalError
from .terminal import Terminal


class Parser(argparse.ArgumentParser):
    """Mistyped commands get an answer in JSON too."""

    def error(self, message: str) -> NoReturn:
        raise TerminalError("bad_request", f"{message}. See: {self.prog} --help")


def parser() -> Parser:
    top = Parser(prog="agent-terminal",
                                  description="A trading terminal for AI agents. Every answer is JSON.")
    top.add_argument("--version", action="version", version=__version__)
    commands = top.add_subparsers(dest="command", required=True, metavar="command")
    for command in COMMANDS.values():
        sub = commands.add_parser(command.name, help=command.about, description=command.about)
        for arg in command.args:
            about = arg.about + (f" (default {arg.default})" if arg.default not in (None, False) else "")
            choices: dict[str, Any] = {"choices": arg.choices} if arg.choices else {}
            if arg.type is bool:
                sub.add_argument(f"--{arg.name}", action="store_true", help=about)
            elif arg.required:
                sub.add_argument(arg.name, help=about, **choices)
            elif command.name == "watch" and arg.name == "target":
                sub.add_argument("target", nargs="?", help=about)
            else:
                sub.add_argument(f"--{arg.name}", type=arg.type, default=arg.default, help=about, **choices)
    serve = commands.add_parser("serve", help="Keep checking watches, and answer other programs on this computer.")
    serve.add_argument("--port", type=int, default=service.PORT)
    commands.add_parser("mcp", help="Run as an MCP server. Your agent starts this itself.")
    return top


def main() -> int:
    try:
        given = vars(parser().parse_args())
        name = given.pop("command")
        terminal = Terminal()
        if name == "serve":
            service.serve(terminal, given["port"])
        elif name == "mcp":
            mcp.run(terminal)
        else:
            answer = json.dumps(COMMANDS[name](terminal, given), indent=2)
            if not sys.stdout:
                return 1
            try:
                print(answer, flush=True)
            except OSError:
                return 1
            watch.passed_on(terminal)
        return 0
    except TerminalError as error:
        print(json.dumps(error.as_dict(), indent=2))
        return 1
    except Exception as error:
        print(json.dumps({"error": "bug", "message": f"Something broke: {type(error).__name__}: {error}"}, indent=2))
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
