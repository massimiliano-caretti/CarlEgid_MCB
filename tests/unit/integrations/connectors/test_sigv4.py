"""
AWS Signature Version 4 (engine/integrations/connectors/sigv4.py) against the values AWS publishes:

  - the SigV4 test suite (aws-sig-v4-test-suite, credentials AKIDEXAMPLE, 2015-08-30T12:36:00Z, region us-east-1,
    service "service"): get-vanilla (canonical request, string to sign, Authorization header) and
    get-vanilla-query-order-key-case;
  - the IAM user guide: "derive a signing key" (2012-02-15, iam) and the GET ListUsers example;
  - the S3 API reference, "Signature calculations for the Authorization header" (sig-v4-header-based-auth): GET Object
    with a range, GET Bucket lifecycle, GET Bucket (list objects), credentials AKIAIOSFODNN7EXAMPLE, 2013-05-24.

Every expected value below is the one printed in those documents.
"""

from __future__ import annotations

from engine.integrations.connectors import sigv4

SUITE_KEYS = sigv4.AwsKeys("AKIDEXAMPLE", "wJalrXUtnFEMI/K7MDENG+bPxRfiCYEXAMPLEKEY")
SUITE_DATE = "20150830T123600Z"
S3_KEYS = sigv4.AwsKeys("AKIAIOSFODNN7EXAMPLE", "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY")
S3_DATE = "20130524T000000Z"
S3_HOST = "examplebucket.s3.amazonaws.com"


def suite_signature(query: str = "") -> str:
    canonical, _ = sigv4.canonical_request("GET", "/", query, {"Host": "example.amazonaws.com",
                                                               "X-Amz-Date": SUITE_DATE}, sigv4.EMPTY_SHA256)
    return sigv4.signature(SUITE_KEYS.secret_access_key, SUITE_DATE, "us-east-1", "service", canonical)


def s3_signature(path: str, query: str, extra: dict[str, str] | None = None) -> str:
    headers = {"host": S3_HOST, **(extra or {}), "x-amz-content-sha256": sigv4.EMPTY_SHA256, "x-amz-date": S3_DATE}
    canonical, _ = sigv4.canonical_request("GET", path, query, headers, sigv4.EMPTY_SHA256, double_encode=False)
    return sigv4.signature(S3_KEYS.secret_access_key, S3_DATE, "us-east-1", "s3", canonical)


def test_get_vanilla_canonical_request_string_to_sign_and_header():
    canonical, signed = sigv4.canonical_request("GET", "/", "", {"Host": "example.amazonaws.com",
                                                                 "X-Amz-Date": SUITE_DATE}, sigv4.EMPTY_SHA256)
    assert canonical == ("GET\n/\n\nhost:example.amazonaws.com\nx-amz-date:20150830T123600Z\n\nhost;x-amz-date\n"
                         "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855")
    assert signed == "host;x-amz-date"
    assert sigv4.string_to_sign(SUITE_DATE, "us-east-1", "service", canonical) == (
        "AWS4-HMAC-SHA256\n20150830T123600Z\n20150830/us-east-1/service/aws4_request\n"
        "bb579772317eb040ac9ed261061d46c1f17a8133879d6129b6e1c25292927e63")
    added = sigv4.sign("GET", "/", "", {"host": "example.amazonaws.com"}, b"", SUITE_KEYS, "us-east-1", "service",
                       when=SUITE_DATE)
    assert added["Authorization"] == (
        "AWS4-HMAC-SHA256 Credential=AKIDEXAMPLE/20150830/us-east-1/service/aws4_request, "
        "SignedHeaders=host;x-amz-date, Signature=5fa00fa31553b73ebf1942676e86291e8372ff2a2260956d9b8aae1d763fbf31")
    assert added["x-amz-date"] == SUITE_DATE and "x-amz-content-sha256" not in added


def test_get_vanilla_query_order_key_case():
    expected = "b97d918cfa904a5beff61c982a1b6f458b799221646efd99d3219ec94cdf2500"
    assert suite_signature("Param2=value2&Param1=value1") == expected
    assert suite_signature("Param1=value1&Param2=value2") == expected          # the order sent does not count


def test_the_iam_signing_key_and_list_users_examples():
    key = sigv4.signing_key("wJalrXUtnFEMI/K7MDENG+bPxRfiCYEXAMPLEKEY", "20120215", "us-east-1", "iam")
    assert key.hex() == "f4780e2d9f65fa895f9c67b32ce1baf0b0d8a43505a000a1a9e090d414db404d"
    canonical, _ = sigv4.canonical_request("GET", "/", "Action=ListUsers&Version=2010-05-08", {
        "content-type": "application/x-www-form-urlencoded; charset=utf-8", "host": "iam.amazonaws.com",
        "x-amz-date": SUITE_DATE}, sigv4.EMPTY_SHA256)
    assert sigv4.sha256_hex(canonical.encode()) == "f536975d06c0309214f805bb90ccff089219ecd68b2577efef23edd43b7e1a59"
    assert sigv4.signature(SUITE_KEYS.secret_access_key, SUITE_DATE, "us-east-1", "iam", canonical) == \
        "5d672d79c15b13162d9279b0855cfba6789a8edb4c82c400e06b5924a6f2b5d7"


def test_the_s3_get_object_example_with_a_range():
    canonical, signed = sigv4.canonical_request("GET", "/test.txt", "", {
        "host": S3_HOST, "range": "bytes=0-9", "x-amz-content-sha256": sigv4.EMPTY_SHA256, "x-amz-date": S3_DATE},
        sigv4.EMPTY_SHA256, double_encode=False)
    assert signed == "host;range;x-amz-content-sha256;x-amz-date"
    assert sigv4.sha256_hex(canonical.encode()) == "7344ae5b7ee6c3e7e6b0fe0640412a37625d1fbfff95c48bbb2dc43964946972"
    added = sigv4.sign("GET", "/test.txt", "", {"Host": S3_HOST, "Range": "bytes=0-9"}, b"", S3_KEYS, "us-east-1",
                       "s3", when=S3_DATE, content_header=True)
    assert added["x-amz-content-sha256"] == sigv4.EMPTY_SHA256
    assert added["Authorization"].endswith(
        "SignedHeaders=host;range;x-amz-content-sha256;x-amz-date, "
        "Signature=f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41")


def test_the_s3_lifecycle_and_list_objects_examples():
    assert s3_signature("/", "lifecycle") == "fea454ca298b7da1c68078a5d1bdbfbbe0d65c699e0f91ac7a200a0136783543"
    assert s3_signature("/", "max-keys=2&prefix=J") == \
        "34b48302e7b5fa45bde8084f4b7868a86f0a534bc59db6670ed5711ef69dc6f7"


def test_the_canonical_query_and_path_encoding():
    assert sigv4.canonical_query("b=2&a=x%20y&a=%7Ez&c") == "a=x%20y&a=~z&b=2&c="
    assert sigv4.uri_encode("logs/2026 10/a+b~.txt", keep_slash=True) == "logs/2026%2010/a%2Bb~.txt"
    assert sigv4.canonical_uri("/a%20b/c", double_encode=True) == "/a%2520b/c"       # non-S3 services
    assert sigv4.canonical_uri("/a%20b/c", double_encode=False) == "/a%20b/c"        # S3: as sent


def test_a_session_token_and_an_unsigned_payload_are_signed_headers():
    keys = sigv4.AwsKeys("AKID", "secret", "session-token-value")
    added = sigv4.sign("GET", "/k", "", {"host": "b.s3.amazonaws.com"}, b"", keys, "eu-west-1", "s3",
                       when=S3_DATE, unsigned=True, content_header=True)
    assert added["x-amz-security-token"] == "session-token-value"
    assert added["x-amz-content-sha256"] == sigv4.UNSIGNED
    assert "SignedHeaders=host;x-amz-content-sha256;x-amz-date;x-amz-security-token," in added["Authorization"]
    assert "secret" not in repr(keys) and "session" not in repr(keys)
