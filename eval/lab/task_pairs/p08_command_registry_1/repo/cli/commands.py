from cli.registry import command


@command("version")
def version() -> str:
    return "1.0"
