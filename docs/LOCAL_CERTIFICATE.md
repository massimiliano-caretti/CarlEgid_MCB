# The local certificate authority

CarlEgid serves HTTPS on the home network (browsers give the microphone and the camera only to secure pages). With
`server.tls_local_authority: true` (the default) it creates, once, a certificate authority of its own on this
computer and signs with it the certificate of its addresses. Install the authority's **public** certificate once on
each device and the browser stops warning; when the computer's addresses change, CarlEgid signs a new server
certificate with the same authority and the devices keep trusting it.

- The certificate to install: `data/tls/authority/authority.pem`, also downloadable from any device at
  `https://<computer-address>:8781/api/tls/authority.crt`.
- Its private key `data/tls/authority/authority_key.pem` never leaves `data/tls/authority/` (mode 0600). Whoever had
  it could sign certificates your devices trust: never copy it anywhere.
- The server certificate lasts 825 days (the most Apple devices accept) and is signed again 30 days before its end.

## Installing it

| Device | How |
|---|---|
| Android | Download the `.crt`, then Settings > Security > Encryption & credentials > Install a certificate > CA certificate |
| iPhone / iPad | Open the `.crt` in Safari, Settings > Profile downloaded > Install; then Settings > General > About > Certificate Trust Settings > switch on "CarlEgid local authority" |
| Windows | Double-click the `.crt` > Install certificate > Local machine > "Trusted Root Certification Authorities" |
| macOS | Double-click the `.crt` (Keychain Access) > System keychain > open it > Trust > "Always trust" |
| Linux, Chrome / Chromium | `certutil -d sql:$HOME/.pki/nssdb -A -t "C,," -n "CarlEgid local authority" -i authority.pem` (package libnss3-tools) |
| Linux, Firefox | Settings > Privacy & Security > Certificates > View certificates > Authorities > Import |

Remove it the same way to stop trusting CarlEgid. `server.tls_local_authority: false` goes back to a self-signed
certificate (a warning on every device).

## A phone in a few seconds: QR codes and fingerprints

Settings > Users and network > **Invite codes and phone set-up** (the owner's) draws, on this computer, the QR codes
of CarlEgid's LAN address and of the authority's certificate, and shows the SHA-256 fingerprints of the server
certificate and of the authority. Before accepting a certificate warning on a phone, open the certificate's details
and check that its SHA-256 fingerprint is the one on the owner's page. An invite code made there carries its own QR
code: scanning it opens CarlEgid with the code filled in on the sign-up form. Whoever joins with a code is always an
ordinary user; `server.registration_invites: true` (the page's "Invite only") makes a code necessary for every account
created from the network.
