import sys


def main(argv):
    if len(argv) != 3 or argv[0] not in ("add", "sub"):
        print("usage: calc.py <add|sub> A B", file=sys.stderr)
        return 2
    try:
        a, b = int(argv[1]), int(argv[2])
    except ValueError:
        print("error: A and B must be integers", file=sys.stderr)
        return 2
    print(a + b if argv[0] == "add" else a - b)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
