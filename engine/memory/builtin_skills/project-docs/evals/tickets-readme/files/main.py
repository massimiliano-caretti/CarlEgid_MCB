import sys
from shop.orders import place_order

if __name__ == "__main__":
    print(place_order(sys.argv[1], int(sys.argv[2])))
