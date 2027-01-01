# Security policy

## Reporting a vulnerability

Please report security vulnerabilities privately, not in public issues. Use GitHub's private vulnerability
reporting: **Security > Report a vulnerability** on this repository.

Please include:

- what is affected (version from Settings > Updates, or the commit);
- how to reproduce it;
- what an attacker could do with it;
- whether you know of it being exploited.

## What to expect

CarlEgid is free software maintained on a voluntary, best-effort basis, outside any commercial activity (see the
[legal notices](legal/DISCLAIMER.md)).

- Reports are read when possible. There is no commitment to answer, to fix, or to fix within any time.
- Fixes, when made, ship as a normal update on the `main` branch (Settings > Updates).
- Please give a reasonable time for a fix before making a report public.

## Supported versions

Only the latest version on the `main` branch is maintained. Older versions are not. Update before reporting.

## Scope

In scope: the code in this repository, its installers and its extensions.

Out of scope: third-party models, packages, programs and services. Examples are Ollama, llama.cpp, ComfyUI, Python
packages and cloud providers. Report their vulnerabilities to their maintainers.

## Safe use

Keep CarlEgid on your own computer or a trusted local network:

- do not expose its ports to the Internet;
- do not run it with administrator rights;
- keep the defaults that ask before an agent acts;
- review what you approve.

Read section 6 of the [legal notices](legal/DISCLAIMER.md).
