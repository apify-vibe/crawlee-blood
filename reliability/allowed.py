"""Checks docs/allowed-differences.md against what BLOOD and Crawlee for JavaScript do.

The table under "Scenarios" has every scenario in which the two differ, with its kind and the entry that explains it.
The entry has to stand in the table under the heading of that kind.
"""
import re

KINDS = {
    "Optimization": "Optimizations",
    "Probable JS bug": "Probable JS bugs",
    "Better idiomatic way": "Much better idiomatic ways",
    "Extra": "Extras",
    "To fix": "Differences to fix",
}
COUNTS = "Of the {total} scenarios, {same} do the same as Crawlee for JavaScript, and {different} don't."


def tables(text):
    """Heading of level 2 -> the rows of the tables below it, without the head of each table."""
    found = {}
    heading, head = None, False
    for line in text.splitlines():
        if line.startswith("## "):
            heading, head = line[3:].strip(), False
            found.setdefault(heading, [])
        elif heading and line.startswith("|"):
            cells = [cell.strip() for cell in re.split(r"(?<!\\)\|", line)[1:-1]]
            if all(re.fullmatch(r":?-+:?", cell) for cell in cells):
                head = True
            elif head:
                found[heading].append(cells)
        else:
            head = False
    return found


def check(text, found, names=None):
    """What is wrong with the document. `found` is scenario -> client -> outcome. `names` is what the document may
    list besides `found`, for a run of only some scenarios."""
    wrong = []
    sections = tables(text)
    entries = {}
    for kind, heading in KINDS.items():
        if heading not in sections:
            wrong.append(f"the heading {heading!r} is missing")
        rows = sections.get(heading, [])
        for row in rows:
            if not row[0] or not row[-1]:
                wrong.append(f"{heading}: the row {' | '.join(row)[:80]!r} needs a name and a reason")
        entries[kind] = [row[0] for row in rows]
        for entry in {entry for entry in entries[kind] if entries[kind].count(entry) > 1}:
            wrong.append(f"{heading}: {entry!r} stands there twice")

    listed = set()
    for row in sections.get("Scenarios", []):
        name = row[0]
        if len(row) != 3:
            wrong.append(f"{name}: needs a scenario, a kind and an entry")
            continue
        if name in listed:
            wrong.append(f"{name}: listed twice")
        listed.add(name)
        if row[1] not in KINDS:
            wrong.append(f"{name}: the kind {row[1]!r} isn't one of {', '.join(KINDS)}")
        elif row[2] not in entries[row[1]]:
            wrong.append(f"{name}: no entry {row[2]!r} under {KINDS[row[1]]!r}")

    different = {name for name, seen in found.items() if seen["blood"] != seen["js"]}
    wrong += [f"{name}: differs from JavaScript, but isn't listed" for name in sorted(different - listed)]
    wrong += [f"{name}: listed, but does the same as JavaScript now" for name in sorted((listed & found.keys()) - different)]
    wrong += [f"{name}: listed, but there is no such scenario" for name in sorted(listed - set(names or found))]
    if names is None:
        counts = COUNTS.format(total=len(found), same=len(found) - len(different), different=len(different))
        if counts not in " ".join(text.split()):
            wrong.append(f"the sentence {counts!r} is missing")
    return [f"docs/allowed-differences.md: {line}" for line in wrong]
