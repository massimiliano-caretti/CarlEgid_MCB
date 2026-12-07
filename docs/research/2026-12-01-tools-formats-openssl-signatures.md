# Signed files made by openssl, read by CarlEgid (2026-12-01, T45 in part)

Until now every signed sample in the tests was made by CarlEgid's own builder
(`tests/support/samples/signature_samples.py`). A reader and a writer from the same hands can share the same mistake.
This note covers the part of T45 that needs no real practice file: an independent program makes the files, CarlEgid
reads them, and the other way round. It follows the same approach as the SQLite and Parquet realfile tests.

The test is `tests/integration/test_realfile_signatures.py`. It is skipped when openssl is missing; the pdfsig test is
skipped when poppler's pdfsig is missing.

## Method

- **Programs:** OpenSSL 3.6.5 (the engine environment's) and pdfsig 26.01.0 (poppler).
- **The PKI** is made only with the openssl CLI, in a temporary folder:
  - an EC P-384 root;
  - an EC P-256 qualified CA;
  - an RSA-2048 signer with an Italian fiscal code, an organizationIdentifier, a QCP-n-qscd policy and QC statements.
    The QC statements are written by openssl's own ASN.1 generator from the config file, not by CarlEgid;
  - an EC second signer;
  - a time-stamp authority with a critical timeStamping EKU.
- **The content** is about 2 KB of binary data with CR LF, NUL and high bytes, signed with `-binary`.
- **What is checked:**
  - the signer's certificate facts;
  - the claimed signing time;
  - ESS signing-certificate v1 and v2;
  - the chain, anchored in a local trust list;
  - the content extracted byte-exact, through the `digital_signature` tool;
  - `inspect_file`;
  - tampered copies flagged: a changed content byte, a changed signature byte, a wrong detached file and a wrong
    stamped file.

## Files openssl made, read by CarlEgid

| File | How it was made | Result |
|---|---|---|
| .p7m CAdES-BES, DER | `cms -sign -cades -nodetach -binary -outform DER` | read correctly |
| .p7m BER, indefinite length | `... -stream` | read correctly |
| .p7m PEM | `-outform PEM` | read correctly |
| .p7m S/MIME message | `-outform SMIME` | **was refused; fixed** |
| .p7m with the signer named by key id | `-keyid` (CMS version 3) | read correctly |
| SHA-512, RSA-PSS, EC signer, no smimeCapabilities | `-md sha512`, `-keyopt rsa_padding_mode:pss`, `-nosmimecap` | read correctly |
| nested .p7m.p7m | two `cms -sign` runs | read correctly: 2 levels |
| two signers on one level | `cms -resign` | read correctly |
| detached .p7s | default `cms -sign -cades` | read correctly; the content is found next to it |
| .tsr / .tst, ESS v2 and v1, with nonce and TSA name | `ts -query -cert`, then `ts -reply [-token_out]` | read correctly |
| .tsr whose token has no TSA certificate | `ts -query` without `-cert` (the default) | **only "not checked" before; improved** |
| .tsd holding an openssl .p7m | the RFC 5544 envelope written in the test around an openssl token | read correctly |

openssl cannot write a .tsd. In the .tsd case only the envelope is CarlEgid's; the time-stamp token inside is
openssl's.

## CarlEgid's samples, read by the independent verifiers

- **pdfsig** reads the PAdES PDF from `signed_pdf()` as `Signature is Valid.` and `Total document signed`, with signer
  ROSSI MARIO and type ETSI.CAdES.detached:
  - after an incremental update, pdfsig says `Not total document signed`;
  - a changed byte inside the signed range makes the signature no longer valid.
- **openssl** verifies these samples, at the samples' own date:
  - `cms -verify` on the sample .p7m: the extracted content is byte-exact;
  - `cms -verify -content` on the sample .p7s;
  - `ts -verify` on the sample .tsr.

## Reader changes

1. **An S/MIME-wrapped .p7m** has MIME headers followed by base64. openssl `-outform SMIME` and mail clients save it
   that way. Before, it was refused with "not a CMS / PKCS#7 structure". Now `decode_container` unwraps a single-part
   `application/(x-)pkcs7-mime` or `pkcs7-signature` message:
   - multipart messages (PEC, .m7m, clear-signed mail) are never touched;
   - files that were already read go through the same code path as before.
2. **A time-stamp token without its TSA certificate.** This is RFC 3161 without certReq, the default of
   `openssl ts -query`. It always stays "not checked" on its own and is never called intact. When the local trust
   list holds that TSA's certificate, the certificate is now taken from the list:
   - the match must be exact: issuer + serial, or the key identifier, never the serial alone;
   - the check "TSA certificate source: not in the token: taken from the local trust list" says so;
   - EU trusted lists name the qualified TSAs, so this is the normal case for Italian .tsr files.

Without the fixes, two tests fail: the S/MIME form, and the token without a certificate. With them, all 17 tests in the
file pass. The 135 existing signature, PEC, PCT and legal tests and the 179 other tests that use the signature code
also pass.

## Still blocked (T45)

- real SDI invoices (FatturaPA);
- smart-card and remote signatures from a qualified provider;
- PEC receipts from a real provider;
- PCT deposits and their receipts;
- CBI / camt.053 statements;
- XBRL statements.

These files belong to the owner or need accounts. They cannot be made here.
