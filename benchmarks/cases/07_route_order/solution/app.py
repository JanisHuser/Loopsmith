"""A tiny web app. Routes are tried in the order they are declared: the first whose pattern fits answers."""
import re
from collections.abc import Callable

ITEMS = {
    1: {"id": 1, "name": "flour", "grams": 500},
    2: {"id": 2, "name": "sugar", "grams": 250},
    3: {"id": 3, "name": "salt", "grams": 20},
}


class App:
    def __init__(self) -> None:
        self.routes: list[tuple[str, re.Pattern, Callable]] = []

    def get(self, pattern: str) -> Callable:
        def register(handler: Callable) -> Callable:
            regex = re.compile("^" + re.sub(r"\{(\w+)\}", r"(?P<\1>[^/]+)", pattern) + "$")
            self.routes.append(("GET", regex, handler))
            return handler
        return register

    def handle(self, method: str, path: str) -> tuple[int, object]:
        for verb, regex, handler in self.routes:
            match = regex.match(path)
            if verb == method and match:
                return handler(**match.groupdict())
        return 404, {"error": "no such route"}


app = App()


@app.get("/health")
def health() -> tuple[int, object]:
    return 200, {"status": "ok"}


@app.get("/items")
def list_items() -> tuple[int, object]:
    return 200, sorted(ITEMS.values(), key=lambda item: item["id"])

@app.get("/items/export")
def export_items() -> tuple[int, object]:
    """200 and the items as CSV text: a first line `id,name,grams`, then one line per item by id, joined by newlines."""
    rows = [f"{item['id']},{item['name']},{item['grams']}" for _, item in sorted(ITEMS.items())]
    return 200, "\n".join(["id,name,grams", *rows])


@app.get("/items/{item_id}")
def get_item(item_id: str) -> tuple[int, object]:
    if not item_id.isdigit() or int(item_id) not in ITEMS:
        return 404, {"error": f"no item {item_id}"}
    return 200, ITEMS[int(item_id)]
