from app import app


def test_health():
    assert app.handle("GET", "/health") == (200, {"status": "ok"})


def test_get_item():
    assert app.handle("GET", "/items/2") == (200, {"id": 2, "name": "sugar", "grams": 250})
    assert app.handle("GET", "/items/9")[0] == 404


def test_export():
    status, body = app.handle("GET", "/items/export")
    assert status == 200
    assert body == "id,name,grams\n1,flour,500\n2,sugar,250\n3,salt,20"


def test_the_other_routes_are_as_they_were():
    assert app.handle("GET", "/items")[1][0]["name"] == "flour"
    assert app.handle("GET", "/items/abc") == (404, {"error": "no item abc"})
    assert app.handle("GET", "/nothing") == (404, {"error": "no such route"})
