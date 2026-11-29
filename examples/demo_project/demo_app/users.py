def load_user(record: dict) -> dict:
    # Two different bugs in the same function, both KeyError. They must become two tickets.
    name = record["name"]
    email = record["email"]
    return {"name": name.title(), "email": email.lower()}
