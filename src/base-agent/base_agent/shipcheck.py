from .slots import ship_check

if __name__ == "__main__":
    b = ship_check()
    print("SHIPPABLE" if not b else "NOT SHIPPABLE\n" + "\n".join(" - " + x for x in b))
