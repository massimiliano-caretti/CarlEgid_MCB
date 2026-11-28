"""
Algorithms of the signatures: digests and public-key verification through `cryptography`, by OID (CMS) or by URI
(XML signatures). verify_signature() returns True / False and raises UnsupportedAlgorithm for what it cannot check,
so a report says "not verified (algorithm X)" instead of "invalid".
"""

from __future__ import annotations

import hashlib

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import dsa, ec, ed448, ed25519, padding, rsa
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

from engine.formats.signatures import asn1


class UnsupportedAlgorithm(ValueError):
    """An algorithm this verifier does not implement (reported as "not verified", never as invalid)."""


DIGESTS = {   # OID -> hashlib name
    "1.3.14.3.2.26": "sha1", "2.16.840.1.101.3.4.2.4": "sha224", "2.16.840.1.101.3.4.2.1": "sha256",
    "2.16.840.1.101.3.4.2.2": "sha384", "2.16.840.1.101.3.4.2.3": "sha512", "2.16.840.1.101.3.4.2.7": "sha3_224",
    "2.16.840.1.101.3.4.2.8": "sha3_256", "2.16.840.1.101.3.4.2.9": "sha3_384", "2.16.840.1.101.3.4.2.10": "sha3_512",
    "1.2.840.113549.2.5": "md5",
}
DIGEST_OIDS = {name: oid for oid, name in DIGESTS.items()}
CRYPTO_HASHES = {"sha1": hashes.SHA1, "sha224": hashes.SHA224, "sha256": hashes.SHA256, "sha384": hashes.SHA384,
                 "sha512": hashes.SHA512, "sha3_224": hashes.SHA3_224, "sha3_256": hashes.SHA3_256,
                 "sha3_384": hashes.SHA3_384, "sha3_512": hashes.SHA3_512, "md5": hashes.MD5}
WEAK_DIGESTS = {"md5", "sha1"}

RSA_PKCS1 = {   # signature OID -> digest (None: the digest algorithm of the signer)
    "1.2.840.113549.1.1.1": None, "1.2.840.113549.1.1.5": "sha1", "1.2.840.113549.1.1.14": "sha224",
    "1.2.840.113549.1.1.11": "sha256", "1.2.840.113549.1.1.12": "sha384", "1.2.840.113549.1.1.13": "sha512",
    "1.2.840.113549.1.1.4": "md5", "2.16.840.1.101.3.4.3.13": "sha3_224", "2.16.840.1.101.3.4.3.14": "sha3_256",
    "2.16.840.1.101.3.4.3.15": "sha3_384", "2.16.840.1.101.3.4.3.16": "sha3_512",
}
ECDSA = {"1.2.840.10045.2.1": None, "1.2.840.10045.4.1": "sha1", "1.2.840.10045.4.3.1": "sha224",
         "1.2.840.10045.4.3.2": "sha256", "1.2.840.10045.4.3.3": "sha384", "1.2.840.10045.4.3.4": "sha512",
         "2.16.840.1.101.3.4.3.10": "sha3_256", "2.16.840.1.101.3.4.3.11": "sha3_384",
         "2.16.840.1.101.3.4.3.12": "sha3_512"}
DSA = {"1.2.840.10040.4.1": None, "1.2.840.10040.4.3": "sha1", "2.16.840.1.101.3.4.3.2": "sha256"}
RSA_PSS = "1.2.840.113549.1.1.10"
ED25519, ED448 = "1.3.101.112", "1.3.101.113"
NAMES = {"1.2.840.113549.1.1.1": "RSA", RSA_PSS: "RSA-PSS", ED25519: "Ed25519", ED448: "Ed448",
         **{oid: f"RSA with {name.upper()}" for oid, name in RSA_PKCS1.items() if name},
         **{oid: f"ECDSA with {name.upper()}" for oid, name in ECDSA.items() if name}, "1.2.840.10045.2.1": "ECDSA"}

# XML signatures (XMLDSig / XAdES)
XML_DIGESTS = {
    "http://www.w3.org/2000/09/xmldsig#sha1": "sha1", "http://www.w3.org/2001/04/xmldsig-more#sha224": "sha224",
    "http://www.w3.org/2001/04/xmlenc#sha256": "sha256", "http://www.w3.org/2001/04/xmldsig-more#sha384": "sha384",
    "http://www.w3.org/2001/04/xmlenc#sha512": "sha512", "http://www.w3.org/2007/05/xmldsig-more#sha3-256": "sha3_256",
    "http://www.w3.org/2007/05/xmldsig-more#sha3-512": "sha3_512",
}
XML_SIGNATURES = {   # URI -> (family, digest)
    "http://www.w3.org/2000/09/xmldsig#rsa-sha1": ("rsa", "sha1"),
    "http://www.w3.org/2001/04/xmldsig-more#rsa-sha224": ("rsa", "sha224"),
    "http://www.w3.org/2001/04/xmldsig-more#rsa-sha256": ("rsa", "sha256"),
    "http://www.w3.org/2001/04/xmldsig-more#rsa-sha384": ("rsa", "sha384"),
    "http://www.w3.org/2001/04/xmldsig-more#rsa-sha512": ("rsa", "sha512"),
    "http://www.w3.org/2007/05/xmldsig-more#sha256-rsa-MGF1": ("rsa-pss", "sha256"),
    "http://www.w3.org/2007/05/xmldsig-more#sha384-rsa-MGF1": ("rsa-pss", "sha384"),
    "http://www.w3.org/2007/05/xmldsig-more#sha512-rsa-MGF1": ("rsa-pss", "sha512"),
    "http://www.w3.org/2001/04/xmldsig-more#ecdsa-sha1": ("ecdsa-raw", "sha1"),
    "http://www.w3.org/2001/04/xmldsig-more#ecdsa-sha256": ("ecdsa-raw", "sha256"),
    "http://www.w3.org/2001/04/xmldsig-more#ecdsa-sha384": ("ecdsa-raw", "sha384"),
    "http://www.w3.org/2001/04/xmldsig-more#ecdsa-sha512": ("ecdsa-raw", "sha512"),
    "http://www.w3.org/2000/09/xmldsig#dsa-sha1": ("dsa-raw", "sha1"),
}


def digest(name: str, data: bytes) -> bytes:
    try:
        return hashlib.new(name, data).digest()
    except ValueError as exc:
        raise UnsupportedAlgorithm(f"digest {name}") from exc


def digest_name(oid: str) -> str:
    name = DIGESTS.get(oid)
    if name is None:
        raise UnsupportedAlgorithm(f"digest algorithm {oid}")
    return name


def algorithm_name(oid: str) -> str:
    return NAMES.get(oid) or (DIGESTS[oid].upper().replace("_", "-") if oid in DIGESTS else oid)


def _pss_parameters(params: asn1.Node | None) -> tuple[str, str, int]:
    """(hash, MGF1 hash, salt length) of RSASSA-PSS-params (defaults: SHA-1, MGF1 SHA-1, 20)."""
    hash_name, mgf_hash, salt = "sha1", "sha1", 20
    if params is None or not params.constructed:
        return hash_name, mgf_hash, salt
    for child in params.children:
        if child.is_context(0):
            hash_name = digest_name(child[0][0].oid())
        elif child.is_context(1):
            mgf = child[0]
            if len(mgf.children) > 1:
                mgf_hash = digest_name(mgf[1][0].oid())
        elif child.is_context(2):
            salt = child[0].integer()
    return hash_name, mgf_hash, salt


def verify_signature(public_key, algorithm_oid: str, params: asn1.Node | None, signature: bytes, data: bytes,
                     digest_oid: str = "") -> bool:
    """The CMS / X.509 signature over data with public_key (True / False; UnsupportedAlgorithm when unknown)."""
    try:
        if algorithm_oid in RSA_PKCS1 and isinstance(public_key, rsa.RSAPublicKey):
            name = RSA_PKCS1[algorithm_oid] or digest_name(digest_oid)
            public_key.verify(signature, data, padding.PKCS1v15(), CRYPTO_HASHES[name]())
        elif algorithm_oid == RSA_PSS and isinstance(public_key, rsa.RSAPublicKey):
            name, mgf_name, salt = _pss_parameters(params)
            public_key.verify(signature, data, padding.PSS(padding.MGF1(CRYPTO_HASHES[mgf_name]()), salt),
                              CRYPTO_HASHES[name]())
        elif algorithm_oid in ECDSA and isinstance(public_key, ec.EllipticCurvePublicKey):
            name = ECDSA[algorithm_oid] or digest_name(digest_oid)
            public_key.verify(signature, data, ec.ECDSA(CRYPTO_HASHES[name]()))
        elif algorithm_oid in DSA and isinstance(public_key, dsa.DSAPublicKey):
            name = DSA[algorithm_oid] or digest_name(digest_oid)
            public_key.verify(signature, data, CRYPTO_HASHES[name]())
        elif algorithm_oid == ED25519 and isinstance(public_key, ed25519.Ed25519PublicKey):
            public_key.verify(signature, data)
        elif algorithm_oid == ED448 and isinstance(public_key, ed448.Ed448PublicKey):
            public_key.verify(signature, data)
        else:
            raise UnsupportedAlgorithm(f"signature algorithm {algorithm_name(algorithm_oid)} with a "
                                       f"{type(public_key).__name__} key")
    except InvalidSignature:
        return False
    except KeyError as exc:
        raise UnsupportedAlgorithm(f"digest {exc}") from exc
    return True


def verify_xml_signature(public_key, method: str, signature: bytes, data: bytes) -> bool:
    """An XMLDSig SignatureValue (ECDSA / DSA values are r || s, converted to DER here)."""
    if method not in XML_SIGNATURES:
        raise UnsupportedAlgorithm(f"signature method {method}")
    family, name = XML_SIGNATURES[method]
    hash_algorithm = CRYPTO_HASHES[name]()
    try:
        if family == "rsa" and isinstance(public_key, rsa.RSAPublicKey):
            public_key.verify(signature, data, padding.PKCS1v15(), hash_algorithm)
        elif family == "rsa-pss" and isinstance(public_key, rsa.RSAPublicKey):
            public_key.verify(signature, data, padding.PSS(padding.MGF1(hash_algorithm), hash_algorithm.digest_size),
                              hash_algorithm)
        elif family in ("ecdsa-raw", "dsa-raw") and isinstance(public_key, (ec.EllipticCurvePublicKey,
                                                                              dsa.DSAPublicKey)):
            half = len(signature) // 2
            der = encode_dss_signature(int.from_bytes(signature[:half], "big"), int.from_bytes(signature[half:], "big"))
            if isinstance(public_key, ec.EllipticCurvePublicKey):
                public_key.verify(der, data, ec.ECDSA(hash_algorithm))
            else:
                public_key.verify(der, data, hash_algorithm)
        else:
            raise UnsupportedAlgorithm(f"signature method {method} with a {type(public_key).__name__} key")
    except InvalidSignature:
        return False
    return True
