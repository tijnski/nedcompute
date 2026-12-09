"""Public synthetic exercise for a fictional library."""

BOOKS = [
    {"title": "Cedar Atlas", "year": 2024},
    {"title": "A Moon for May", "year": 2023},
    {"title": "Bees in Winter", "year": 2023},
]


def by_year(books):
    return sorted(books, key=lambda book: book["year"])
