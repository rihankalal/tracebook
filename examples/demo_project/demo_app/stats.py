def average(values: list[float]) -> float:
    # Bug: an empty list divides by zero.
    return sum(values) / len(values)
