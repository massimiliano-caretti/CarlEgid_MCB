"""
carlegid_client: a small Python client of CarlEgid's HTTP API (standard library only).

    from carlegid_client import CarlEgidClient

    client = CarlEgidClient()                       # this computer's engine (https, then http); CARLEGID_URL /
                                                    # CARLEGID_TOKEN if set
    client.login("username", "password")            # once, when no token is given
    answer = client.ask("Summarise README.md")
    print(answer.text)
"""

from carlegid_client.client import Answer, CarlEgidClient, CarlEgidError, detect_url

__all__ = ["Answer", "CarlEgidClient", "CarlEgidError", "__version__", "detect_url"]
__version__ = "1.0.0"                    # = carlegid_sdk.version (one distribution: carlegid-sdk)
