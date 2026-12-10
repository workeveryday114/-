"""Parse the Boolean subset used for local title and abstract screening."""
import re


SIGNAL = re.compile(r'\b(?:AND|OR|NOT)\b|[()"]|\b[A-Za-z_][\w-]*:|\[[A-Za-z ]+\]')
TOKEN = re.compile(r'"[^"]*"|["():]|[^"\s():]+')
FIELDS = {"title": ("title",), "abstract": ("abstract",), "title_abs": ("title", "abstract")}


def uses_syntax(text):
    return bool(SIGNAL.search(text))


class Parser:
    def __init__(self, text):
        self.tokens = TOKEN.findall(text)
        self.position = 0
        if len(self.tokens) > 128:
            raise ValueError("Boolean expression exceeds 128 tokens")

    def peek(self):
        return self.tokens[self.position] if self.position < len(self.tokens) else ""

    def take(self):
        token = self.peek()
        if token:
            self.position += 1
        return token

    def joined(self, operator, reader, fields):
        clauses = [reader(fields)]
        while self.peek() == operator:
            self.take()
            clauses.append(reader(fields))
        return clauses[0] if len(clauses) == 1 else {"op": operator, "clauses": clauses}

    def disjunction(self, fields):
        return self.joined("OR", self.conjunction, fields)

    def conjunction(self, fields):
        return self.joined("AND", self.unary, fields)

    def unary(self, fields):
        if self.peek() == "NOT":
            self.take()
            return {"op": "NOT", "clause": self.unary(fields)}

        if self.tokens[self.position + 1:self.position + 2] == [":"]:
            field = self.take().lower()
            self.take()
            if field not in FIELDS:
                raise ValueError(f"unsupported Boolean query field: {field}")
            fields = FIELDS[field]

        if self.peek() == "(":
            self.take()
            node = self.disjunction(fields)
            if self.take() != ")":
                raise ValueError("unclosed Boolean expression group")
            return node

        term = self.take()
        if term.startswith('"') and term.endswith('"') and len(term) > 2:
            term = term[1:-1]
        else:
            if not self.is_word(term):
                raise ValueError("expected a word or a quoted phrase")
            words = [term]
            while self.is_word(self.peek()):
                words.append(self.take())
            term = " ".join(words)
        return {"op": "term", "term": term, "fields": list(fields)}

    @staticmethod
    def is_word(token):
        return bool(token and token not in {"(", ")", ":", "AND", "OR", "NOT"}
                    and not token.startswith('"'))


def parse(text):
    if re.search(r"\[[A-Za-z ]+\]", text):
        raise ValueError("provider bracket field tags need an explicit local group plan")
    parser = Parser(text)
    node = parser.disjunction(FIELDS["title_abs"])
    if parser.peek():
        raise ValueError(f"unexpected Boolean token: {parser.peek()}")
    return node
