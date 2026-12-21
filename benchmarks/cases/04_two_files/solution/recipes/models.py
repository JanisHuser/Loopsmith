from dataclasses import dataclass, field


@dataclass
class Recipe:
    title: str
    ingredients: list[str] = field(default_factory=list)
    minutes: int = 0
    tags: list[str] = field(default_factory=list)
