from config_loader import load_config


def main():
    config = load_config("settings.ini")
    print(config)

main()
