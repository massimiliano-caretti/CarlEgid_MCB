import sys


def main():
    with open("saluti/modelli/saluto.txt", encoding="utf-8") as file:
        print(file.read().strip().format(nome=sys.argv[1]))


if __name__ == "__main__":
    main()
