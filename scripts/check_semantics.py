"""Check optional data-dd graph references in one diagram per file."""
from html.parser import HTMLParser
from pathlib import Path
import sys


class Graph(HTMLParser):
    def __init__(self):
        super().__init__()
        self.roles = {}
        self.refs = []
        self.parents = {}
        self.depth = 0

    def handle_endtag(self, tag):
        if tag == "svg":
            self.depth = max(0, self.depth - 1)

    def handle_starttag(self, tag, attrs):
        if tag == "svg":
            self.depth += 1
        data = {k[8:]: v or "" for k, v in attrs if k.startswith("data-dd-")}
        if not self.depth or not data:
            return
        line = self.getpos()[0]
        if len(data) != sum(k.startswith("data-dd-") for k, _ in attrs):
            raise ValueError(f"line {line}: duplicate annotation")
        role = data.get("role")
        if role == "decor":
            return
        if role == "label":
            self.refs.append((line, data.get("for"), {"node", "zone", "edge"}))
            return
        if role not in {"node", "zone", "edge"}:
            raise ValueError(f"line {line}: invalid role")
        key = data.get("id", "")
        if not key.strip() or key in self.roles:
            raise ValueError(f"line {line}: missing or duplicate ID {key!r}")
        self.roles[key] = role
        if role == "edge":
            for field in ("from", "to"):
                self.refs.append((line, data.get(field), {"node"}))
        elif "parent" in data:
            self.parents[key] = data["parent"]
            self.refs.append((line, data["parent"], {"zone", "node"}))

    def validate(self):
        for line, key, allowed in self.refs:
            if self.roles.get(key) not in allowed:
                raise ValueError(f"line {line}: invalid reference {key!r}")
        checked = set()
        for key in self.parents:
            path = set()
            while key in self.parents and key not in checked:
                if key in path:
                    raise ValueError(f"parent cycle at {key!r}")
                path.add(key)
                key = self.parents[key]
            checked.update(path)


def check(html):
    graph = Graph()
    graph.feed(html)
    graph.close()
    graph.validate()
    return len(graph.roles)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit("usage: check_semantics.py drawing.html ...")
    for arg in sys.argv[1:]:
        try:
            print(arg, check(Path(arg).read_text(encoding="utf-8")), "entities")
        except (ValueError, OSError) as error:
            sys.exit(f"{arg}: {error}")
