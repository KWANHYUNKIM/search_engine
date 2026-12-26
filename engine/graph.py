"""소셜 그래프 검색: 메타 Unicorn(VLDB 2013)의 질의 연산자를 구현한다.

간선도 term이다. 'friend:5'의 posting list는 5번의 친구 목록이다.
posting은 (sort-key 내림차순, id 오름차순)으로 정렬되어, 앞에서부터 읽으면 중요한 순서다.

  (term friend:5)  (and A B)  (or A B)  (difference A B)
  (weak-and A (term friend:5 :optional-hits 2))    2건까지는 friend:5가 아니어도 됨
  (strong-or A (term live-in:100 :optional-weight 0.2))  최소 20%는 live-in:100
  (apply friend: A)   A의 결과 각각에 friend:를 붙여 합집합 = 한 단계 더 건너가기
"""
import math
import re
from collections import Counter, defaultdict

TOKEN = re.compile(r"[()]|[^\s()]+")
APPLY_LIMIT = 5000  # apply 안쪽 결과가 너무 많으면 바깥 질의가 폭발하므로 자른다.
MAX_DEPTH = 50


def parse(source):
    tokens, i = TOKEN.findall(source), 0

    def read(depth=0):
        nonlocal i
        if i >= len(tokens):
            raise ValueError("질의가 끝나지 않았습니다")
        if depth > MAX_DEPTH:
            raise ValueError("질의가 너무 깊습니다")
        token = tokens[i]
        i += 1
        if token == ")":
            raise ValueError("닫는 괄호가 많습니다")
        if token != "(":
            return token
        node = []
        while i < len(tokens) and tokens[i] != ")":
            node.append(read(depth + 1))
        if i >= len(tokens):
            raise ValueError("괄호가 닫히지 않았습니다")
        i += 1
        return node

    tree = read()
    if i != len(tokens):
        raise ValueError("질의 뒤에 남은 내용이 있습니다")
    return tree


class GraphIndex:
    def __init__(self):
        self._sets = defaultdict(set)
        self._sorted = {}
        self.entities = {}  # id -> {"sort_key": int, "name": str}

    def add_entity(self, id, sort_key, name=""):
        self.entities[id] = {"sort_key": sort_key, "name": name}
        self._sorted.clear()

    def add(self, term, id):
        if id not in self.entities:
            raise ValueError(f"등록되지 않은 id: {id}")
        self._sets[term].add(id)
        self._sorted.pop(term, None)

    def _order(self, ids):
        return sorted(ids, key=lambda i: (-self.entities[i]["sort_key"], i))

    def _term(self, term):
        if term not in self._sorted:
            if term.endswith("*"):
                ids = set().union(*(ids for t, ids in self._sets.items()
                                    if t.startswith(term[:-1])))
            else:
                ids = self._sets.get(term, ())
            if len(self._sorted) > 10_000:
                self._sorted.clear()
            self._sorted[term] = self._order(ids)
        return self._sorted[term]

    def search(self, query, limit=20):
        return self._eval(parse(query), limit)[:limit]

    def _eval(self, node, limit):
        if isinstance(node, str):
            return self._term(node)
        if not node or not isinstance(node[0], str):
            raise ValueError("연산자가 필요합니다")
        op, args = node[0], node[1:]
        if op == "apply":
            if len(args) != 2 or not isinstance(args[0], str):
                raise ValueError("사용법: (apply prefix: 질의)")
            return self._apply(args[0], args[1])
        operands = [_options(a) for a in args]
        if op == "term" and len(operands) == 1 and isinstance(operands[0][0], str):
            return self._term(operands[0][0])
        if op not in ("and", "or", "difference", "weak-and", "strong-or"):
            raise ValueError(f"알 수 없는 연산자: {op}")
        if not operands:
            raise ValueError(f"{op}에는 피연산자가 필요합니다")
        # 안쪽 weak-and/strong-or의 비율은 바깥에서 걸러지기 전이므로 근사값이다.
        lists = [self._eval(a, limit) for a, _ in operands]
        sets = [set(x) for x in lists]
        if op == "and":
            return [i for i in lists[0] if all(i in s for s in sets[1:])]
        if op == "or":
            return self._order(set().union(*sets))
        if op == "difference":
            return [i for i in lists[0] if not any(i in s for s in sets[1:])]
        if op == "weak-and":
            return self._weak_and(sets, [o for _, o in operands], limit)
        return self._strong_or(sets, [o for _, o in operands], limit)

    def _weak_and(self, sets, options, limit):
        # 피연산자마다 '없어도 되는 횟수'를 들고, 중요한 순서로 훑으며 소진한다.
        misses = [o.get("hits", math.floor(o.get("weight", 0) * limit + 1e-9)) for o in options]
        result = []
        for i in self._order(set().union(*sets)):
            absent = [k for k, s in enumerate(sets) if i not in s]
            if len(absent) == len(sets) or any(misses[k] <= 0 for k in absent):
                continue
            for k in absent:
                misses[k] -= 1
            result.append(i)
            if len(result) == limit:
                break
        return result

    def _strong_or(self, sets, options, limit):
        ordered = self._order(set().union(*sets))
        # 채울 수 없는 할당량 때문에 자리를 비워 두지 않도록 실제 개수로 제한한다.
        need = [min(len(s), math.ceil(o.get("weight", 0) * limit - 1e-9))
                for s, o in zip(sets, options)]
        result = []
        for i in ordered:
            if len(result) == limit:
                break
            helps = [k for k, s in enumerate(sets) if need[k] > 0 and i in s]
            if helps or limit - len(result) > sum(need):
                result.append(i)
                for k in helps:
                    need[k] -= 1
        return result

    def _apply(self, prefix, inner):
        """몇 개의 안쪽 결과와 이어졌는지(공통 친구 수)가 많은 순서로 반환한다."""
        counts = Counter()
        for i in self._eval(inner, APPLY_LIMIT)[:APPLY_LIMIT]:
            counts.update(self._term(f"{prefix.rstrip(':')}:{i}"))
        return sorted(counts, key=lambda i: (-counts[i], -self.entities[i]["sort_key"], i))


def _options(node):
    """(term x :optional-hits 2) -> ((term x), {"hits": 2})"""
    if isinstance(node, str):
        return node, {}
    rest, options, i = [], {}, 0
    while i < len(node):
        if node[i] in (":optional-hits", ":optional-weight"):
            if i + 1 >= len(node) or not isinstance(node[i + 1], str):
                raise ValueError(f"{node[i]} 뒤에 숫자가 필요합니다")
            hits = node[i] == ":optional-hits"
            value = int(node[i + 1]) if hits else float(node[i + 1])
            if value < 0 or (not hits and not value <= 1):
                raise ValueError(f"{node[i]} 값이 범위를 벗어났습니다")
            options["hits" if hits else "weight"] = value
            i += 2
        else:
            rest.append(node[i])
            i += 1
    return rest, options


def demo_graph():
    """실제 인물과 무관한 가상의 예시 그래프."""
    g = GraphIndex()
    people = {1: ("하늘", 90), 2: ("바다", 80), 3: ("나무", 70), 4: ("별", 60),
              5: ("구름", 50), 6: ("달", 40), 7: ("강", 30), 8: ("숲", 20)}
    cities = {100: ("서울", 0), 101: ("부산", 0)}
    pages = {200: ("검색엔진 스터디", 50), 201: ("등산 모임", 40), 202: ("커피 연구회", 30)}
    for id, (name, key) in (people | cities | pages).items():
        g.add_entity(id, key, name)
        g.add(f"name:{name}", id)
    for a, b in [(1, 2), (1, 3), (2, 3), (2, 4), (3, 5), (4, 5), (5, 6), (6, 7), (7, 8), (3, 6)]:
        g.add(f"friend:{a}", b)
        g.add(f"friend:{b}", a)
    for person in people:
        g.add(f"live-in:{100 + person % 2}", person)
    for person, page in [(2, 200), (3, 200), (3, 201), (4, 201), (5, 202), (6, 202), (6, 200)]:
        g.add(f"likes:{person}", page)
        g.add(f"likers:{page}", person)
    return g
