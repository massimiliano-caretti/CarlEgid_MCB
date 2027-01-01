"""The digest's renderer (slow in production: it loads the template and the week's articles every time)."""


class Renderer:
    def __init__(self):
        self.renders = 0

    def render(self, template: str, language: str) -> str:
        self.renders += 1
        return f"[{template}/{language}] This week's news"
