import sys

from geo.distance import distance_km


def main(argv: list[str]) -> str:
    lat1, lon1, lat2, lon2 = map(float, argv)
    return f"{distance_km((lat1, lon1), (lat2, lon2)):.1f} km"


if __name__ == "__main__":
    print(main(sys.argv[1:]))
