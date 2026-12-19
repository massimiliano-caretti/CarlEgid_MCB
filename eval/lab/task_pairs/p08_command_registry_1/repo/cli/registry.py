"""@command(name) registers a function; run(name, *args) calls it."""
COMMANDS: dict = {}


def command(name: str):
    def register(function):
        COMMANDS[name] = function
        return function
    return register


def run(name: str, *args):
    return COMMANDS[name](*args)
