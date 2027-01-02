"""Freeze the existing benchmark fixture at image build time. The Actor itself runs only Node.js."""
import json

from fixture import Site

SIZE = 10_000


def build():
    for path, page in Site(SIZE).pages.items():
        print(json.dumps([path, page.decode("utf-8")], ensure_ascii=False))


if __name__ == "__main__":
    build()
