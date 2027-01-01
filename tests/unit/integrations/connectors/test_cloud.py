"""
The cloud connectors (engine/integrations/connectors/catalog_cloud.py, cloud.py, cloud_providers.py, cloud_auth.py),
offline: every service is an httpx.MockTransport that records the requests. Each request is the one of the provider's
reference (host, path, query, headers), its SigV4 signature is recomputed here from what was sent, the Shared Key
string to sign follows the documented layout, the Google JWT verifies with the key's public half, nothing but the
connector's hosts is reached, no secret reaches the model's text, and the settings checks name what is missing.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
from types import SimpleNamespace
from urllib.parse import parse_qs

import httpx
import pytest

from engine.integrations.connectors import catalog, catalog_cloud, cloud_auth, hub, sigv4
from engine.integrations.connectors.cloud import runner_for
from engine.integrations.connectors.config import Credential, ServiceConfig
from engine.integrations.connectors.rest import MAX_BYTES
from engine.integrations.connectors.tool import ConnectorTool

SECRET = "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"
KEY_ID = "AKIAIOSFODNN7EXAMPLE"


class Recorder:
    def __init__(self, answer=None):
        self.requests: list[httpx.Request] = []
        self.answer = answer or (lambda request: httpx.Response(200, text="<r/>"))

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.answer(request)

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)

    def last(self) -> httpx.Request:
        return self.requests[-1]


def tool(name, tmp_path, monkeypatch, recorder, secret=SECRET, **config) -> ConnectorTool:
    service = ServiceConfig(name=name, enabled=True, **config)
    if secret is None:
        monkeypatch.delenv(service.env_var, raising=False)
    else:
        monkeypatch.setenv(service.env_var, secret)
    return ConnectorTool(catalog.get(name), service, Credential(service, tmp_path), transport=recorder.transport)


def run(connector: ConnectorTool, operation: str, **args):
    return asyncio.run(connector.run({"operation": operation, "args": args}, None))


def call(connector: ConnectorTool, operation: str, **args):
    return asyncio.run(runner_for(connector).call(connector.spec.operation(operation), args))


def verify_sigv4(request: httpx.Request, secret: str, region: str, service: str) -> None:
    """Recompute the signature of a recorded request from what it carries (independent of the hook's code path)."""
    authorization = request.headers["authorization"]
    fields = dict(part.split("=", 1) for part in authorization.split(" ", 1)[1].split(", "))
    names = fields["SignedHeaders"].split(";")
    path, _, query = request.url.raw_path.decode().partition("?")
    payload = request.headers.get("x-amz-content-sha256") or sigv4.sha256_hex(request.content)
    canonical, signed = sigv4.canonical_request(request.method, path, query,
                                                {name: request.headers[name] for name in names}, payload,
                                                double_encode=service != "s3")
    when = request.headers["x-amz-date"]
    assert signed == fields["SignedHeaders"] and "host" in names and "x-amz-date" in names
    assert fields["Credential"] == f"{KEY_ID}/{when[:8]}/{region}/{service}/aws4_request"
    assert fields["Signature"] == sigv4.signature(secret, when, region, service, canonical)


# --------------------------------------------------------------------------- S3

LIST_XML = """<?xml version="1.0" encoding="UTF-8"?>
<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/"><Name>photos</Name><KeyCount>2</KeyCount>
<IsTruncated>true</IsTruncated><NextContinuationToken>1ueGcxLPRx1Tr/XYExHnhbYLgveDs2J/wm36Hy4vbOwM=</NextContinuationToken>
<Contents><Key>logs/a.txt</Key><LastModified>2026-10-01T10:00:00.000Z</LastModified><Size>12</Size>
<StorageClass>STANDARD</StorageClass></Contents>
<Contents><Key>logs/b.txt</Key><Size>7</Size></Contents>
<CommonPrefixes><Prefix>logs/2026/</Prefix></CommonPrefixes></ListBucketResult>"""


def test_s3_list_buckets_is_signed_sigv4_on_the_provider_host(tmp_path, monkeypatch):
    xml = ("<ListAllMyBucketsResult><Owner><ID>o1</ID><DisplayName>max</DisplayName></Owner><Buckets><Bucket>"
           "<Name>photos</Name><CreationDate>2026-01-01T00:00:00Z</CreationDate></Bucket></Buckets>"
           "</ListAllMyBucketsResult>")
    recorder = Recorder(lambda request: httpx.Response(200, text=xml))
    s3 = tool("s3", tmp_path, monkeypatch, recorder, account=KEY_ID, options={"region": "eu-west-1"})
    assert call(s3, "buckets") == {"buckets": [{"name": "photos", "created": "2026-01-01T00:00:00Z"}],
                                   "owner": "max"}
    request = recorder.last()
    assert str(request.url) == "https://s3.eu-west-1.amazonaws.com/" and request.method == "GET"
    assert request.headers["x-amz-content-sha256"] == sigv4.EMPTY_SHA256
    verify_sigv4(request, SECRET, "eu-west-1", "s3")


def test_s3_list_objects_v2_virtual_hosted_with_prefix_delimiter_and_continuation(tmp_path, monkeypatch):
    recorder = Recorder(lambda request: httpx.Response(200, text=LIST_XML))
    s3 = tool("s3", tmp_path, monkeypatch, recorder, account=KEY_ID)
    result = call(s3, "objects", bucket="photos", prefix="logs/", delimiter="/", continuation="abc=", limit=50)
    request = recorder.last()
    assert request.url.host == "photos.s3.us-east-1.amazonaws.com" and request.url.path == "/"
    assert request.url.raw_path == (b"/?list-type=2&prefix=logs%2F&delimiter=%2F&continuation-token=abc%3D"
                                    b"&max-keys=50")
    verify_sigv4(request, SECRET, "us-east-1", "s3")
    assert result["objects"][0] == {"key": "logs/a.txt", "size": 12, "modified": "2026-10-01T10:00:00.000Z",
                                    "storage_class": "STANDARD"}
    assert [item["key"] for item in result["objects"]] == ["logs/a.txt", "logs/b.txt"]
    assert result["prefixes"] == ["logs/2026/"] and result["truncated"] is True
    assert result["continuation"].startswith("1ueGcxLPRx1Tr")


def test_s3_path_style_for_a_custom_store_and_for_a_bucket_with_dots(tmp_path, monkeypatch):
    recorder = Recorder(lambda request: httpx.Response(200, text=LIST_XML))
    minio = tool("s3", tmp_path, monkeypatch, recorder, account=KEY_ID,
                 options={"provider": "custom", "endpoint": "http://minio.lan:9000"})
    call(minio, "objects", bucket="backups")
    assert str(recorder.last().url).startswith("http://minio.lan:9000/backups?list-type=2")
    verify_sigv4(recorder.last(), SECRET, "us-east-1", "s3")
    aws = tool("s3", tmp_path, monkeypatch, recorder, account=KEY_ID)
    call(aws, "objects", bucket="my.dotted.bucket")
    assert recorder.last().url.host == "s3.us-east-1.amazonaws.com"
    assert recorder.last().url.path == "/my.dotted.bucket"
    r2 = tool("s3", tmp_path, monkeypatch, recorder, account=KEY_ID,
              options={"provider": "r2", "account_id": "0123abcd", "style": "path"})
    call(r2, "buckets")
    assert recorder.last().url.host == "0123abcd.r2.cloudflarestorage.com"
    verify_sigv4(recorder.last(), SECRET, "auto", "s3")


def test_s3_get_reads_a_signed_range_as_text_or_base64(tmp_path, monkeypatch):
    payloads = iter([b"hello world", bytes(range(256))])
    recorder = Recorder(lambda request: httpx.Response(206, content=next(payloads), headers={
        "content-range": "bytes 0-99/5000", "content-type": "text/plain"}))
    s3 = tool("s3", tmp_path, monkeypatch, recorder, account=KEY_ID)
    text = call(s3, "get", bucket="photos", key="logs/2026 10/a+b.txt", length=100)
    request = recorder.last()
    assert request.url.raw_path == b"/logs/2026%2010/a%2Bb.txt" and request.headers["range"] == "bytes=0-99"
    assert "range" in request.headers["authorization"].split("SignedHeaders=")[1].split(",")[0].split(";")
    verify_sigv4(request, SECRET, "us-east-1", "s3")
    assert text["text"] == "hello world" and text["total"] == 5000 and text["offset"] == 0
    binary = call(s3, "get", bucket="photos", key="x.bin", offset=10, length=10 ** 9)
    assert recorder.last().headers["range"] == f"bytes=10-{10 + MAX_BYTES - 2}"         # cut to the answer cap
    assert binary["binary"] is True and base64.b64decode(binary["base64"]) == bytes(range(256))


def test_s3_head_returns_size_type_and_metadata(tmp_path, monkeypatch):
    recorder = Recorder(lambda request: httpx.Response(200, headers={
        "content-length": "4096", "content-type": "image/png", "etag": '"abc"', "x-amz-meta-camera": "x100"}))
    s3 = tool("s3", tmp_path, monkeypatch, recorder, account=KEY_ID)
    result = call(s3, "head", bucket="photos", key="a.png")
    assert recorder.last().method == "HEAD"
    assert result["size"] == 4096 and result["type"] == "image/png" and result["metadata"] == {"camera": "x100"}


def test_s3_refuses_unsafe_names_before_any_request(tmp_path, monkeypatch):
    recorder = Recorder()
    s3 = tool("s3", tmp_path, monkeypatch, recorder, account=KEY_ID)
    for args in ({"bucket": "photos", "key": "../etc"}, {"bucket": "photos", "key": "a/./b"},
                 {"bucket": "photos", "key": "/abs"}, {"bucket": "a/b", "key": "k"}, {"bucket": "..", "key": "k"},
                 {"bucket": "photos", "key": "a\nb"}):
        result = run(s3, "get", **args)
        assert not result.ok and result.error_kind == "invalid_input", args
    assert recorder.requests == []


def test_s3_errors_never_echo_the_secret_and_a_redirect_is_not_followed(tmp_path, monkeypatch):
    recorder = Recorder(lambda request: httpx.Response(403, text=f"<Error><Code>AccessDenied</Code>{SECRET}</Error>"))
    s3 = tool("s3", tmp_path, monkeypatch, recorder, account=KEY_ID)
    result = run(s3, "buckets")
    assert not result.ok and "HTTP 403" in result.output and SECRET not in result.output and "***" in result.output
    recorder.answer = lambda request: httpx.Response(301, headers={"location": "https://evil.example/"})
    result = run(s3, "buckets")
    assert "redirect, not followed" in result.output and len(recorder.requests) == 2


def test_s3_without_credential_or_key_id_is_refused_before_any_request(tmp_path, monkeypatch):
    recorder = Recorder()
    result = run(tool("s3", tmp_path, monkeypatch, recorder, secret=None, account=KEY_ID), "buckets")
    assert not result.ok and "CARLEGID_CONNECTOR_S3" in result.output
    result = run(tool("s3", tmp_path, monkeypatch, recorder), "buckets")              # no account
    assert not result.ok and "access key id" in result.output
    assert recorder.requests == []


def test_s3_json_secret_with_a_session_token_and_unsigned_payload(tmp_path, monkeypatch):
    recorder = Recorder()
    secret = json.dumps({"access_key_id": KEY_ID, "secret_access_key": SECRET, "session_token": "FwoGZXIvYXdzEX"})
    s3 = tool("s3", tmp_path, monkeypatch, recorder, secret=secret, options={"unsigned_payload": True})
    call(s3, "buckets")
    request = recorder.last()
    assert request.headers["x-amz-security-token"] == "FwoGZXIvYXdzEX"
    assert request.headers["x-amz-content-sha256"] == "UNSIGNED-PAYLOAD"
    verify_sigv4(request, SECRET, "us-east-1", "s3")


def test_s3_reaches_only_its_endpoint_and_bucket_hosts_over_https(tmp_path, monkeypatch):
    s3 = tool("s3", tmp_path, monkeypatch, Recorder(), account=KEY_ID, options={"region": "eu-west-1"})
    runner = runner_for(s3)
    check = lambda url: asyncio.run(runner._check(url))              # noqa: E731
    assert check("https://s3.eu-west-1.amazonaws.com/") is None
    assert check("https://photos.s3.eu-west-1.amazonaws.com/k") is None
    assert check("https://a.b.s3.eu-west-1.amazonaws.com/") is not None                 # two labels
    assert check("https://evil.example/") is not None
    assert check("http://photos.s3.eu-west-1.amazonaws.com/") is not None              # the provider: https only
    assert check("http://s3.eu-west-1.amazonaws.com/") is not None
    assert runner_for(s3) is runner                                                    # kept with the tool


# --------------------------------------------------------------------------- AWS

INSTANCES_XML = """<DescribeInstancesResponse xmlns="http://ec2.amazonaws.com/doc/2016-11-15/">
<reservationSet><item><instancesSet><item><instanceId>i-0abc</instanceId><instanceType>t3.micro</instanceType>
<instanceState><code>16</code><name>running</name></instanceState><placement><availabilityZone>eu-west-1a
</availabilityZone></placement><tagSet><item><key>Name</key><value>web</value></item></tagSet></item></instancesSet>
</item></reservationSet><nextToken>tok2</nextToken></DescribeInstancesResponse>"""


def test_aws_query_api_calls_are_signed_for_their_service_and_region(tmp_path, monkeypatch):
    answers = {"sts": ("<GetCallerIdentityResponse><GetCallerIdentityResult><Arn>arn:aws:iam::1:user/max</Arn>"
                       "<UserId>AID</UserId><Account>123456789012</Account></GetCallerIdentityResult>"
                       "</GetCallerIdentityResponse>"), "ec2": INSTANCES_XML}
    recorder = Recorder(lambda request: httpx.Response(200, text=answers[request.url.host.split(".")[0]]))
    aws = tool("aws", tmp_path, monkeypatch, recorder, account=KEY_ID, options={"region": "eu-west-1"})
    assert call(aws, "identity") == {"Account": "123456789012", "Arn": "arn:aws:iam::1:user/max", "UserId": "AID"}
    assert str(recorder.last().url) == ("https://sts.eu-west-1.amazonaws.com/?Action=GetCallerIdentity"
                                        "&Version=2011-06-15")
    verify_sigv4(recorder.last(), SECRET, "eu-west-1", "sts")
    result = call(aws, "instances", state="running", limit=50)
    params = parse_qs(recorder.last().url.query.decode())
    assert params["Action"] == ["DescribeInstances"] and params["Filter.1.Value.1"] == ["running"]
    assert params["MaxResults"] == ["50"]
    verify_sigv4(recorder.last(), SECRET, "eu-west-1", "ec2")
    assert result == {"instances": [{"id": "i-0abc", "type": "t3.micro", "state": "running", "zone": "eu-west-1a",
                                     "launched": None, "private_ip": None, "public_ip": None,
                                     "tags": {"Name": "web"}}], "next_token": "tok2"}
    call(aws, "instances", instance_ids=["i-1", "i-2"])
    params = parse_qs(recorder.last().url.query.decode())
    assert params["InstanceId.2"] == ["i-2"] and "MaxResults" not in params


def test_aws_cloudwatch_get_metric_data_builds_one_metric_query(tmp_path, monkeypatch):
    xml = ("<GetMetricDataResponse><GetMetricDataResult><MetricDataResults><member><Label>CPU</Label>"
           "<StatusCode>Complete</StatusCode><Timestamps><member>2026-10-29T10:00:00Z</member></Timestamps>"
           "<Values><member>12.5</member></Values></member></MetricDataResults></GetMetricDataResult>"
           "</GetMetricDataResponse>")
    recorder = Recorder(lambda request: httpx.Response(200, text=xml))
    aws = tool("aws", tmp_path, monkeypatch, recorder, account=KEY_ID, options={"region": "eu-west-1"})
    series = call(aws, "metric_data", namespace="AWS/EC2", metric="CPUUtilization", dimension="InstanceId",
                  value="i-0abc", start="2026-10-29T00:00:00Z", end="2026-10-29T12:00:00Z")
    params = parse_qs(recorder.last().url.query.decode())
    assert recorder.last().url.host == "monitoring.eu-west-1.amazonaws.com"
    assert params["MetricDataQueries.member.1.MetricStat.Metric.Dimensions.member.1.Value"] == ["i-0abc"]
    assert params["MetricDataQueries.member.1.MetricStat.Stat"] == ["Average"]
    verify_sigv4(recorder.last(), SECRET, "eu-west-1", "monitoring")
    assert series == [{"label": "CPU", "status": "Complete", "points": [["2026-10-29T10:00:00Z", 12.5]]}]


def test_aws_cost_explorer_is_a_signed_json_post_to_us_east_1(tmp_path, monkeypatch):
    recorder = Recorder(lambda request: httpx.Response(200, json={"ResultsByTime": [{"Total": {}}]}))
    aws = tool("aws", tmp_path, monkeypatch, recorder, account=KEY_ID, options={"region": "eu-west-1"})
    result = call(aws, "costs", start="2026-09-01", end="2026-10-01", group_by="SERVICE")
    request = recorder.last()
    assert request.method == "POST" and request.url.host == "ce.us-east-1.amazonaws.com"
    assert request.headers["x-amz-target"] == "AWSInsightsIndexService.GetCostAndUsage"
    assert json.loads(request.content) == {"TimePeriod": {"Start": "2026-09-01", "End": "2026-10-01"},
                                           "Granularity": "MONTHLY", "Metrics": ["UnblendedCost"],
                                           "GroupBy": [{"Type": "DIMENSION", "Key": "SERVICE"}]}
    assert "x-amz-target" in request.headers["authorization"]
    verify_sigv4(request, SECRET, "us-east-1", "ce")
    assert result == {"results": [{"Total": {}}], "next_token": None}
    bad = run(aws, "costs", start="last month", end="2026-10-01")
    assert not bad.ok and bad.error_kind == "invalid_input" and len(recorder.requests) == 1


# --------------------------------------------------------------------------- Azure

AZURE_RECORD = {"tenant_id": "contoso.onmicrosoft.com", "client_id": "app-1", "client_secret": "cs~SECRET~value"}


def azure_answer(request: httpx.Request) -> httpx.Response:
    if request.url.host == "login.microsoftonline.com":
        return httpx.Response(200, json={"access_token": "eyJ.arm.token", "expires_in": 3599})
    if request.url.host == "management.azure.com":
        return httpx.Response(200, json={"value": [{"subscriptionId": "s-1", "displayName": "Prod", "state":
                                                    "Enabled", "extra": 1}]})
    return httpx.Response(200, text="<EnumerationResults><Blobs><Blob><Name>a.csv</Name><Properties>"
                                    "<Content-Length>10</Content-Length></Properties></Blob><BlobPrefix>"
                                    "<Name>2026/</Name></BlobPrefix></Blobs><NextMarker/></EnumerationResults>")


def test_azure_resource_manager_uses_a_cached_client_credentials_token(tmp_path, monkeypatch):
    recorder = Recorder(azure_answer)
    azure = tool("azure", tmp_path, monkeypatch, recorder, secret=json.dumps(AZURE_RECORD),
                 options={"subscription_id": "s-1"})
    assert call(azure, "subscriptions") == {"items": [{"subscriptionId": "s-1", "displayName": "Prod",
                                                       "state": "Enabled"}], "more": False}
    login, arm = recorder.requests
    assert str(login.url) == "https://login.microsoftonline.com/contoso.onmicrosoft.com/oauth2/v2.0/token"
    assert parse_qs(login.content.decode()) == {"grant_type": ["client_credentials"], "client_id": ["app-1"],
                                                "client_secret": ["cs~SECRET~value"],
                                                "scope": ["https://management.azure.com/.default"]}
    assert str(arm.url) == "https://management.azure.com/subscriptions?api-version=2022-12-01"
    assert arm.headers["authorization"] == "Bearer eyJ.arm.token"
    call(azure, "resources", resource_group="web-rg", filter="resourceType eq 'Microsoft.Web/sites'", limit=5)
    assert len(recorder.requests) == 3                                                 # the token was kept
    assert recorder.last().url.raw_path == (b"/subscriptions/s-1/resourceGroups/web-rg/resources?api-version="
                                            b"2021-04-01&%24filter=resourceType%20eq%20%27Microsoft.Web%2Fsites%27"
                                            b"&%24top=5")
    bad = run(azure, "metrics", resource_id="/subscriptions/s-1/../x/y/z", metrics="Percentage CPU")
    assert not bad.ok and bad.error_kind == "invalid_input" and len(recorder.requests) == 3


def test_azure_refuses_a_secret_that_is_not_its_record(tmp_path, monkeypatch):
    recorder = Recorder(azure_answer)
    result = run(tool("azure", tmp_path, monkeypatch, recorder, secret="just-a-password"), "subscriptions")
    assert not result.ok and "tenant_id" in result.output and recorder.requests == []
    partial = json.dumps({"tenant_id": "t"})
    result = run(tool("azure", tmp_path, monkeypatch, recorder, secret=partial), "subscriptions")
    assert not result.ok and "client_secret" in result.output and recorder.requests == []


def test_the_shared_key_string_to_sign_follows_the_documented_layout():
    string = cloud_auth.shared_key_string("GET", {"x-ms-version": "2023-11-03", "x-ms-date": "Wed, 29 Oct 2026 "
                                                  "10:00:00 GMT", "Content-Length": "0", "Range": "bytes=0-9"},
                                          "myaccount", "/mycontainer/a%20b.txt", "comp=metadata&restype=x&b=2&b=1")
    assert string == ("GET\n\n\n\n\n\n\n\n\n\n\nbytes=0-9\n"
                      "x-ms-date:Wed, 29 Oct 2026 10:00:00 GMT\nx-ms-version:2023-11-03\n"
                      "/myaccount/mycontainer/a%20b.txt\nb:1,2\ncomp:metadata\nrestype:x")
    key = base64.b64encode(b"k" * 64).decode()
    expected = base64.b64encode(hmac.new(b"k" * 64, string.encode(), hashlib.sha256).digest()).decode()
    assert cloud_auth.shared_key_header("myaccount", key, string) == f"SharedKey myaccount:{expected}"


def test_azure_blob_storage_with_shared_key_sas_and_an_entra_token(tmp_path, monkeypatch):
    recorder = Recorder(azure_answer)
    key = base64.b64encode(b"storage-key-bytes").decode()
    shared = tool("azure", tmp_path, monkeypatch, recorder, secret=json.dumps({"storage_key": key}),
                  options={"storage_account": "carlegiddata"})
    result = call(shared, "blobs", container="reports", prefix="2026/", delimiter="/")
    request = recorder.last()
    assert request.url.host == "carlegiddata.blob.core.windows.net"
    assert request.url.raw_path == b"/reports?restype=container&comp=list&prefix=2026%2F&delimiter=%2F&maxresults=100"
    path, _, query = request.url.raw_path.decode().partition("?")
    string = cloud_auth.shared_key_string("GET", dict(request.headers), "carlegiddata", path, query)
    assert request.headers["authorization"] == cloud_auth.shared_key_header("carlegiddata", key, string)
    assert request.headers["x-ms-version"] == "2023-11-03" and request.headers["x-ms-date"].endswith("GMT")
    assert result == {"blobs": [{"name": "a.csv", "size": "10", "type": None, "modified": None}],
                      "prefixes": ["2026/"], "marker": None}
    sas = tool("azure", tmp_path, monkeypatch, recorder, options={"storage_account": "carlegiddata"},
               secret=json.dumps({"sas": "?sv=2022-11-02&ss=b&sp=rl&sig=AbC%2Bd%3D"}))
    call(sas, "containers")
    request = recorder.last()
    assert "authorization" not in request.headers
    assert parse_qs(request.url.query.decode())["sig"] == ["AbC+d="]
    entra = tool("azure", tmp_path, monkeypatch, recorder, secret=json.dumps(AZURE_RECORD),
                 options={"storage_account": "carlegiddata"})
    call(entra, "blob_read", container="reports", blob="2026/a.csv", length=10)
    login, read = recorder.requests[-2:]
    assert parse_qs(login.content.decode())["scope"] == ["https://storage.azure.com/.default"]
    assert read.headers["x-ms-range"] == "bytes=0-9" and read.headers["authorization"] == "Bearer eyJ.arm.token"
    bad = run(shared, "blobs", container="Bad_Name")
    assert not bad.ok and bad.error_kind == "invalid_input"


# --------------------------------------------------------------------------- Google Cloud


def service_account_key() -> tuple[str, object]:
    pytest.importorskip("cryptography")
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption()).decode()
    return json.dumps({"type": "service_account", "project_id": "carlegid-lab", "private_key_id": "kid1",
                       "private_key": pem, "client_email": "reader@carlegid-lab.iam.gserviceaccount.com"}), key


def b64url_json(part: str) -> dict:
    return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))


def test_gcp_signs_a_service_account_jwt_and_exchanges_it_once(tmp_path, monkeypatch):
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding

    secret, key = service_account_key()

    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "ya29.token", "expires_in": 3600})
        return httpx.Response(200, json={"items": [{"name": "a.txt", "size": "3", "selfLink": "x"}],
                                         "prefixes": ["logs/"], "nextPageToken": "p2"})

    recorder = Recorder(answer)
    gcp = tool("gcp", tmp_path, monkeypatch, recorder, secret=secret)
    result = call(gcp, "objects", bucket="lab-data", prefix="logs/", limit=10)
    exchange, listing = recorder.requests
    form = parse_qs(exchange.content.decode())
    assert str(exchange.url) == "https://oauth2.googleapis.com/token"
    assert form["grant_type"] == ["urn:ietf:params:oauth:grant-type:jwt-bearer"]
    header, claims, proof = form["assertion"][0].split(".")
    assert b64url_json(header) == {"alg": "RS256", "typ": "JWT", "kid": "kid1"}
    payload = b64url_json(claims)
    assert payload["iss"] == "reader@carlegid-lab.iam.gserviceaccount.com"
    assert payload["aud"] == "https://oauth2.googleapis.com/token" and payload["exp"] - payload["iat"] == 3600
    assert payload["scope"] == "https://www.googleapis.com/auth/cloud-platform.read-only"
    key.public_key().verify(base64.urlsafe_b64decode(proof + "=" * (-len(proof) % 4)),
                            f"{header}.{claims}".encode(), padding.PKCS1v15(), hashes.SHA256())
    assert str(listing.url) == ("https://storage.googleapis.com/storage/v1/b/lab-data/o?prefix=logs%2F"
                                "&maxResults=10")
    assert listing.headers["authorization"] == "Bearer ya29.token"
    assert result == {"objects": [{"name": "a.txt", "size": "3"}], "prefixes": ["logs/"], "page_token": "p2"}
    call(gcp, "buckets")
    assert len(recorder.requests) == 3 and parse_qs(recorder.last().url.query.decode())["project"] == ["carlegid-lab"]
    output = run(gcp, "object_read", bucket="lab-data", name="logs/a b.txt", length=5)
    assert "PRIVATE KEY" not in output.output and "ya29.token" not in output.output
    assert recorder.last().url.raw_path == b"/storage/v1/b/lab-data/o/logs%2Fa%20b.txt?alt=media"
    assert recorder.last().headers["range"] == "bytes=0-4"


def test_gcp_compute_instances_are_flattened_across_zones(tmp_path, monkeypatch):
    secret, _ = service_account_key()
    zones = {"items": {"zones/europe-west1-b": {"instances": [{
        "name": "vm1", "zone": "https://x/zones/europe-west1-b", "machineType": "https://x/machineTypes/e2-small",
        "status": "RUNNING", "networkInterfaces": [{"networkIP": "10.0.0.2"}]}]},
        "zones/us-east1-b": {"warning": {"code": "NO_RESULTS_ON_PAGE"}}}}
    recorder = Recorder(lambda request: httpx.Response(200, json={"access_token": "t", "expires_in": 3600})
                        if request.url.host == "oauth2.googleapis.com" else httpx.Response(200, json=zones))
    gcp = tool("gcp", tmp_path, monkeypatch, recorder, secret=secret, options={"project": "other-proj"})
    result = call(gcp, "instances")
    assert recorder.last().url.path == "/compute/v1/projects/other-proj/aggregated/instances"
    assert result["instances"] == [{"name": "vm1", "zone": "europe-west1-b", "machine": "e2-small",
                                    "status": "RUNNING", "created": None, "internal_ip": "10.0.0.2"}]
    call(gcp, "time_series", filter='metric.type = "x"', start="2026-10-29T00:00:00Z", end="2026-10-29T01:00:00Z",
         alignment_period="300s")
    params = parse_qs(recorder.last().url.query.decode())
    assert params["aggregation.perSeriesAligner"] == ["ALIGN_MEAN"] and params["interval.startTime"]
    assert recorder.last().url.host == "monitoring.googleapis.com"


def test_gcp_refuses_a_secret_that_is_not_a_service_account_key(tmp_path, monkeypatch):
    recorder = Recorder()
    result = run(tool("gcp", tmp_path, monkeypatch, recorder, secret='{"type": "authorized_user"}'), "buckets")
    assert not result.ok and "service account" in result.output and recorder.requests == []


# --------------------------------------------------------------------------- catalogue, settings, doctor


def settings_with(tmp_path, services: dict):
    return SimpleNamespace(integrations={"connectors": {"services": services}},
                           paths=SimpleNamespace(data_dir=tmp_path))


def test_the_cloud_entries_are_read_only_and_native():
    for name in ("s3", "aws", "azure", "gcp"):
        spec = catalog.get(name)
        assert spec.status == "native" and spec.read_only and not any(op.write for op in spec.operations)
        assert catalog_cloud.is_cloud_spec(spec)
    rows = {row["name"]: row for row in catalog.catalogue_rows()}
    assert rows["s3"]["reads"] == ["buckets", "objects", "head", "get"] and rows["s3"]["writes"] == []
    assert rows["gcp"]["dependency"] == "cryptography"


def test_settings_problems_name_what_is_missing(tmp_path, monkeypatch):
    def problem(name, **values):
        return hub.problem_of(ServiceConfig.from_settings(name, {"enabled": True, **values}))

    assert problem("s3") == ""                                                     # aws, us-east-1
    assert "options.account_id" in problem("s3", options={"provider": "r2"})
    assert "no endpoint" in problem("s3", options={"provider": "custom"})
    assert problem("s3", options={"provider": "custom"}, url="http://minio.lan:9000") == ""
    assert "one of" in problem("s3", options={"provider": "gcs"})
    assert "options.region" in problem("aws") and problem("aws", options={"region": "eu-west-1"}) == ""
    assert "plain name" in problem("aws", options={"region": "eu-west-1.evil.com/x"})
    assert problem("azure") == ""
    monkeypatch.setattr(cloud_auth, "cryptography_installed", lambda: False)
    assert "cryptography" in problem("gcp") and "pip install cryptography" in problem("gcp")


def test_install_and_the_doctor_rows(tmp_path, monkeypatch):
    from engine.security.permissions.permission_manager import PermissionManager
    from engine.tools.framework.registry import ToolRegistry

    for name in ("S3", "AWS", "AZURE", "GCP"):
        monkeypatch.delenv(f"CARLEGID_CONNECTOR_{name}", raising=False)
    monkeypatch.setattr(cloud_auth, "cryptography_installed", lambda: False)
    services = {"s3": {"enabled": True, "writes": True, "options": {"provider": "custom",
                                                                    "endpoint": "http://192.168.1.5:9000"}},
                "aws": {"enabled": True, "options": {"region": "eu-west-1"}}, "gcp": {"enabled": True},
                "azure": {"enabled": False}}
    settings = settings_with(tmp_path, services)
    registry = ToolRegistry([])
    assert hub.install(registry, PermissionManager({}), settings) == ["connector_s3", "connector_aws"]
    assert all(tool.read_only for tool in registry.all())                         # writes: true changes nothing
    rows = {name: (level, detail) for name, level, _, detail in hub.connector_rows(settings)}
    assert rows["gcp"][0] == "warn" and "needs the Python library cryptography" in rows["gcp"][1]
    assert rows["s3"][0] == "warn" and "CARLEGID_CONNECTOR_S3" in rows["s3"][1]
    assert "CARLEGID_CONNECTOR_AWS" in rows["aws"][1]
    (tmp_path / "secrets").mkdir()
    (tmp_path / "secrets" / "connector_s3").write_text(SECRET)
    monkeypatch.setenv("CARLEGID_CONNECTOR_AWS", SECRET)
    rows = {name: (level, detail) for name, level, _, detail in hub.connector_rows(settings)}
    assert rows["s3"] == ("ok", "ready (read-only (writes: true ignored: read-only in CarlEgid))")  # LAN MinIO
    assert rows["aws"] == ("ok", "ready (read-only, online)") and SECRET not in str(rows)
    assert rows["online"] == ("info", "These connectors talk to services on the Internet: AWS (read-only)")
