"""From a CompanyGraph instance to Loopsmith: requirements and use cases become requirements and user stories; the
rules, decisions and terms behind them become context for the agents."""
from app.core import plugins

from .graph import Page

PRIORITY = {"must": "must", "should": "should", "may": "could"}
GUARANTEES = "#guarantees"  # key suffix of the requirement that holds a use case's guarantees


class Scope:
    """The pages that are about one product, or everything when no product is named."""
    def __init__(self, pages: list[Page], product: str = ""):
        self.pages = pages
        if product and product not in {p.name for p in self.of("products")}:
            known = ", ".join(p.name for p in self.of("products")) or "none"
            raise ValueError(f"no product called {product!r} (the instance has: {known})")
        self.product = product
        self.features = [f for f in self.of("features") if not product or product in f.many("products")]
        names = {f.name for f in self.features}
        self.use_cases = self._with_included([u for u in self.of("use-cases")
                                              if not product or names & set(u.many("features"))])
        subjects = {("product", product), *(("feature", n) for n in names),
                    *(("use-case", u.name) for u in self.use_cases)}
        self.requirements = [r for r in self.of("requirements")
                             if not product or subjects & {_subject(x) for x in r.rows("Applies to")}]

    def _with_included(self, use_cases: list[Page]) -> list[Page]:
        """Plus the use cases they include, which name no feature of their own."""
        by_name = {u.name: u for u in self.of("use-cases")}
        out = {u.name: u for u in use_cases}
        todo = list(use_cases)
        while todo:
            for n in todo.pop().many("includes"):
                if n in by_name and n not in out:
                    out[n] = by_name[n]
                    todo.append(by_name[n])
        return list(out.values())

    def of(self, type_: str) -> list[Page]:
        return [p for p in self.pages if p.type == type_]


def _subject(row: dict[str, str]) -> tuple[str, str]:
    return row.get("Type", ""), row.get("Entity", "")


def _requirement(r: Page) -> plugins.Requirement:
    return plugins.Requirement(
        r.key, r.name, r.items("Fit criterion"), "\n\n".join(x for x in (r.tagline, r.prose("Why")) if x),
        PRIORITY.get(r.text("modality"), "must"), "functional" if r.text("kind") == "functional" else "non_functional")


def _guarantees(u: Page) -> plugins.Requirement:
    """What a use case promises is verified like any other requirement."""
    return plugins.Requirement(
        u.key + GUARANTEES, u.name,
        [*u.items("Success guarantees"), *(f"However it ends: {x}" for x in u.items("Minimal guarantees"))],
        "\n".join([u.tagline, *(f"{s.get('Step', '')}. {s.get('Actor', '')}: {s.get('Action', '')}"
                               for s in u.rows("Main success scenario"))]))


def _story(u: Page, scope: Scope) -> plugins.Story:
    keys = {p.name: p.key for p in scope.use_cases}
    return plugins.Story(
        u.key, u.name, as_a=u.text("primary-actor"), i_want=u.name[:1].lower() + u.name[1:], so_that=u.tagline,
        requirements=[u.key + GUARANTEES, *(r.key for r in scope.requirements
                                            if ("use-case", u.name) in {_subject(x) for x in r.rows("Applies to")})],
        edge_cases=[f"{x.get('Condition', '')}: {x.get('Handling', '')}" for x in u.rows("Extensions")],
        depends_on=[keys[n] for n in u.many("includes") if n in keys])


def to_import(scope: Scope) -> plugins.Import:
    out = plugins.Import([_requirement(r) for r in scope.requirements] + [_guarantees(u) for u in scope.use_cases],
                         [_story(u, scope) for u in scope.use_cases])
    if not out.requirements:
        about = f" for {scope.product}" if scope.product else ""
        out.notes.append(f"the instance has no requirements or use cases{about} (its requirements pack adds them)")
    return out


def context(scope: Scope) -> str:
    """The rules the requirements follow, the decisions that still stand on the features, and the words they use.
    Company rules that no requirement carries are about the company's own work, not about the product."""
    followed = {n for r in scope.requirements for n in r.many("follows")}
    rules = [f"- {r.text('modality') or 'must'}: {r.tagline}" for r in scope.of("rules") if r.name in followed]
    superseded = {n for d in scope.of("decisions") for n in d.many("supersedes")}
    about = {("product", scope.product), *(("feature", f.name) for f in scope.features)}
    decisions = []
    for d in scope.of("decisions"):
        if d.name not in superseded and about & {_subject(x) for x in d.rows("Bears on")}:
            lost = "; ".join(x.get("Option", "") for x in d.rows("Alternatives"))
            decisions.append(f"- {d.name} ({d.text('status') or 'decided'}): {d.tagline}"
                             + (f" Rejected: {lost}." if lost else ""))
    used = {n for f in scope.features for n in f.many("concepts")}
    words = [f"- {c.name}: {c.tagline}" for c in scope.of("concepts") if c.name in used]
    parts = [("RULES THE PRODUCT CARRIES", rules), ("DECISIONS (do not reopen them)", decisions),
             ("TERMS (use these words with this meaning)", words)]
    return "\n\n".join(f"{title}:\n" + "\n".join(lines) for title, lines in parts if lines)
