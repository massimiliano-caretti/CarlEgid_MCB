from cli.registry import command


@command("version")
def version() -> str:
    return "1.0"


@command("greet")
def greet(name: str) -> str:
    return f"Hello, {name}!"


@command("farewell")
def farewell(name: str) -> str:
    return f"Goodbye, {name}."
