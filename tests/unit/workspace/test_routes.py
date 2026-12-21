from app.workspace import routes

APP = '''from fastapi import FastAPI
app = FastAPI()


@app.get("/api/v1/recipes")
def all_recipes():
    return []


@app.get("/api/v1/recipes/{recipe_id}", response_model=dict)
def read_recipe(recipe_id: str):
    return {}


@app.delete("/api/v1/recipes/{recipe_id}")
def delete_recipe(recipe_id: str):
    return {}


@app.get("/api/v1/recipes/search")
def search():
    return []


@app.post("/api/v1/recipes/import/web")
def import_web():
    return {}


@app.get("/api/v1/recipes/import/history")
def history():
    return []
'''
PAGE = '''

@app.get("/api/v1/recipes/import")
async def import_page():
    return "page"
'''


def test_a_route_declared_after_one_that_matches_its_url_is_never_reached():
    """The recipe manager's GET /api/v1/recipes/import, below /api/v1/recipes/{recipe_id}: four leaves' tests got
    that route's 500, three of them were FAILED for the user."""
    found = routes.shadowed(APP + PAGE)
    assert [(s.method, s.path, s.line) for s in found] == [("GET", "/api/v1/recipes/search", 20),
                                                           ("GET", "/api/v1/recipes/import", 35)]
    page = found[1]
    assert (page.by, page.by_line, page.param, page.value) == ("/api/v1/recipes/{recipe_id}", 10, "recipe_id", "import")
    told = routes.note("src/app/main.py", page)
    assert told.startswith("src/app/main.py:35: GET /api/v1/recipes/import is never reached. GET /api/v1/recipes/{")
    assert 'recipe_id = "import"' in told and "above line 10" in told  # what happens, and what to do


def test_routes_that_are_reached_are_not_named():
    for text in (
            '@app.get("/recipes/search")\ndef a(): ...\n@app.get("/recipes/{rid}")\ndef b(): ...\n',  # the right order
            '@app.get("/recipes/{rid}")\ndef a(): ...\n@app.post("/recipes/search")\ndef b(): ...\n',  # other method
            '@app.get("/recipes/{rid}")\ndef a(): ...\n@app.get("/recipes/import/web")\ndef b(): ...\n',  # more parts
            '@app.get("/recipes/{rid:int}")\ndef a(): ...\n@app.get("/recipes/search")\ndef b(): ...\n',  # a converter
            '@app.get("/recipes/{rid}")\ndef a(): ...\n@other.get("/recipes/search")\ndef b(): ...\n',  # other router
            '@app.get("/recipes/{rid}")\ndef a(): ...\n@app.get("/recipes/{name}")\ndef b(): ...\n',  # no fixed text
            '@app.route("/recipes/<rid>")\ndef a(): ...\n@app.get("/recipes/search")\ndef b(): ...\n',  # Flask sorts
            "x = 1\n", ""):
        assert routes.shadowed(text) == [], text


def test_a_router_and_a_path_keyword_are_read_too():
    text = ('@router.put(path="/{item_id}/tags/{tag}")\nasync def a(): ...\n\n'
            "@router.put('/{item_id}/tags/all')\nasync def b(): ...\n")
    s, = routes.shadowed(text)
    assert (s.method, s.path, s.line, s.by_line, s.param, s.value) == ("PUT", "/{item_id}/tags/all", 4, 1, "tag", "all")


def test_only_the_routes_a_write_added_are_its_own():
    assert [s.path for s in routes.added(APP, APP + PAGE)] == ["/api/v1/recipes/import"]  # not the old /search
    assert routes.added(APP + PAGE, APP + PAGE) == [] and len(routes.added("", APP)) == 1


def test_the_routes_never_reached_in_a_workspace(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src/main.py").write_text(APP + PAGE)
    (tmp_path / "src/ok.py").write_text("x = 1\n")
    (tmp_path / "notes.md").write_text(APP)
    (tmp_path / "bad.py").write_bytes(b"\xff\xfe@app.get")
    found = routes.in_files(tmp_path, ["src/main.py", "src/ok.py", "notes.md", "bad.py", "gone.py"])
    assert [(f, s.path) for f, s in found] == [("src/main.py", "/api/v1/recipes/search"),
                                              ("src/main.py", "/api/v1/recipes/import")]
