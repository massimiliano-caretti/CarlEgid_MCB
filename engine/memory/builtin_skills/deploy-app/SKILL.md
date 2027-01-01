---
name: deploy-app
description: "Puts an app online or on a server and keeps it running: production build, container or service, data outside, backup, encryption, a way back, checks from outside. Use for hosting, Docker, a server or a home computer that must serve an app."
when_to_use: "The user wants an app put online, on a server or in containers, and kept running."
license: "Apache-2.0"
compatibility: "Written for CarlEgid's tools; the steps hold for any agent with files, a shell and a browser."
user-invocable: false
metadata:
  carlegid-trial: "true"
  carlegid-examples: |
    put my app online
    deploy this project with Docker
    metti in linea il mio sito su un server
    prepara il dockerfile e il compose
    Ho un piccolo server a casa e vorrei che questa applicazione partisse da sola all'accensione e fosse raggiungibile dagli altri pc
    Get this service running on my rented machine with https and make it come back after a reboot
    my service works on my laptop, now it must be reachable from the internet
    voglio mettere l'app su una macchina in affitto
    I need it behind a reverse proxy with a certificate, logs that rotate and an automatic restart
    Il programma gira solo quando tengo acceso il mio computer: mettilo in un container sul server dell'ufficio così resta sempre attivo
---

# An app that others can reach

Not for: a package to install (skill package-release), automatic checks (skill ci-pipeline).

1. Where, who may reach it, how many people, which cost, which name? No server yet: two options with the price. Only for
   the house: no door open to the Internet.
2. Does it run HERE as in production: built, no development server, no debug, settings from the environment?
3. A container: small base image with a fixed version, build and run in two stages, a user that is not root,
   `.dockerignore` (git, secrets, data), locked libraries, a health check. Build and start it here first. No container: a
   systemd service with its own user and restart on failure.
4. The data live outside the container, in a volume. A backup BEFORE every update, and one restore really tried.
5. In front: https with automatic certificates (Caddy, or nginx), only the doors that serve; the database never. Secrets
   in the environment of the server, not in the image and not in git.
6. Write the steps as a script, and the way back (the image before, the data before) BEFORE the first time.
7. Whatever touches a server, a domain or money: shown first, one at a time, after a yes. Never delete a volume.
8. Check from OUTSIDE: the health address, the main path in the `browser`, the log. Restart the machine or the service:
   does it come back alone, with the data?
9. Afterwards: size of the logs limited, free disk, end of the certificate, who gets the alarm.

Done when: the app answered from another place and after a restart, a backup was restored once; or, without a server, the
image was built and started here and the answer says "not online yet" with the exact steps that are left.

A tool named here that is not in your list: `find_tools` with its name.
