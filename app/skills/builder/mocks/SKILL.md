---
description: A test fails on a Mock or a patch ("Mock object has no attribute", "object of type 'Mock' has no len()", "Expected 'x' to have been called", a patched function that still runs).
jobs: work
---
The fault is in how the test replaces a part more often than in the code. Read the test's setup before the code.

1. Patch the name where the code under test looks it up, not where it is defined. `service.py` has
   `from utils.scraping import scrape`: patch `service.scrape`. Patching `utils.scraping.scrape` leaves the name in
   service.py as it was, and the real function runs.
2. Set a chain exactly as the code calls it. The code calls `session.query(R).filter(x).all()`: the test sets
   `session.query.return_value.filter.return_value.all.return_value = [r1]`. One call more or fewer in the code (a
   second `.filter()`, an `.order_by()`) returns a new Mock: "has no len()", "is not iterable", a result
   `<Mock name='mock.query().filter()' id=...>`. The Mock's name in the failure is the chain the code really called.
3. "Mock object has no attribute 'save'": the mock has a `spec`, and that class has no such method. The code calls
   the wrong method, or the test gives the wrong class.
4. "Expected 'error' to have been called": the code never got to that line, or it calls another object (its own
   `logger = logging.getLogger(__name__)`, a helper that logs by itself). Patch the object the code really uses, or
   assert on what was logged with pytest's `caplog`.
5. For code of this project, the real thing in small beats a chain of mocks: a database is SQLAlchemy on
   `sqlite:///:memory:` with `Base.metadata.create_all(engine)`, files are `tmp_path`, an API is the framework's test
   client. Mock only what leaves the process: HTTP requests, the clock.
6. No `python -c` scripts that build mocks of their own: they test the script. Change the test's setup or the code,
   then run that one test with run_tests.
