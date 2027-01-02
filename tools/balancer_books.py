"""Blueprint books of all balancers as text files: everything, one for every colour of belts, one for every number of belts in, one for every size.

    python tools/balancer_books.py <folder>

The same layouts as in the tab: our own and those of players, only what Factorio was seen doing right."""

from __future__ import annotations

import argparse
from pathlib import Path

from bp_studio.balancers import known_book, page


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    folder = parser.parse_args().folder
    known_book.speak("pl")
    words = known_book.WORDS["pl"]
    every = page.layouts()
    (folder / "rozmiary").mkdir(parents=True, exist_ok=True)
    (folder / "wejscia").mkdir(exist_ok=True)

    def keep(name: str, text: str) -> None:
        (folder / name).write_text(text, encoding="ascii", newline="\n")

    everything = [r for rs in every.values() for r in rs]
    keep("wszystkie.txt", page.book())
    for tier in known_book.COLOURS:
        file = {"transport-belt": "zolte", "fast-transport-belt": "czerwone", "express-transport-belt": "niebieskie", "turbo-transport-belt": "zielone", "": "mieszane"}[tier]
        print(words[tier], len(known_book.coloured(everything, tier)))
        keep(f"{file}.txt", known_book.string(known_book.books(everything, f"Balancery: {words[tier].lower()}", words["book"], tier)))
    for n in sorted({n for n, _ in every}):
        mine = [r for (a, _), rs in every.items() if a == n for r in rs]
        keep(f"wejscia/{n}.txt", known_book.string(known_book.books(mine, f"Balancery, wejścia: {n}", words["book"])))
    for n, m in every:
        keep(f"rozmiary/{n}-{m}.txt", page.book(n, m))
    print(f"{sum(map(len, every.values()))} layouts, {len(every)} sizes")


if __name__ == "__main__":
    main()
