"""
CN-3 cloud: S3 and the S3-compatible stores (AWS S3, MinIO, Backblaze B2, Cloudflare R2, Wasabi), AWS, Azure and
Google Cloud, read-only (TODO CN-3: signed HTTP calls, no vendor SDK). Every entry is `read_only` (no write
operation exists) and its operations are a small fixed list, never an arbitrary action: the runners (cloud.py,
cloud_providers.py) build each request from the operation's name, sign it (SigV4: sigv4.py; Entra ID, Shared Key,
SAS, the service-account JWT: cloud_auth.py) and read at most 2 MB of the answer.

Options (integrations.connectors.services.<name>.options):
    s3      provider: aws | r2 | b2 | wasabi | custom; region (aws, b2, wasabi; signed as "auto" for R2);
            account_id (R2); endpoint (custom: MinIO, Garage, a NAS; or `url`); style: virtual | path (virtual by
            default except custom; a bucket with a "." is addressed path style); unsigned_payload: true signs
            UNSIGNED-PAYLOAD instead of the body's hash
    aws     region (EC2, CloudWatch, STS; Cost Explorer lives in us-east-1)
    azure   subscription_id (the Resource Manager reads), storage_account (the Blob Storage reads)
    gcp     project (the service account's project_id when unset)

The provider endpoints are https on the provider's own hosts, through the pinned client; a custom S3 endpoint is the
owner's address (a private one allowed), checked by the SSRF guard like the other self-hosted services.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

from engine.integrations.connectors.spec import (
    INFRA, Auth, ConnectorSpec, Operation, choice, ident, number, strings, text,
)

CLOUD = "cloud"                         # the Operation runner of these entries (tool.py hands them to cloud.py)
S3_PROVIDERS = ("aws", "r2", "b2", "wasabi", "custom")
S3_HOSTS = {"aws": "s3.{region}.amazonaws.com", "r2": "{account_id}.r2.cloudflarestorage.com",
            "b2": "s3.{region}.backblazeb2.com", "wasabi": "s3.{region}.wasabisys.com"}
READ_CAP = 2_000_000 - 1                # one GetObject / blob read: at most the answer cap

BUCKET = ident("The bucket's name")
KEY = text("The object's key (a path such as logs/2026/10/app.log)", maxLength=1024)
PREFIX = text("Only the keys that start with this text")
DELIMITER = text("Groups the keys by this character (\"/\": one folder level)", maxLength=4)
OFFSET = number("First byte to read", minimum=0, default=0)
LENGTH = number("How many bytes to read", minimum=1, maximum=READ_CAP, default=100_000)
PAGE = number("How many results at most", minimum=1, maximum=1000, default=100)
TOKEN = text("The continuation token of the previous page")
SUBSCRIPTION = ident("The subscription id (options.subscription_id when empty)")
RESOURCE_GROUP = ident("The resource group")
CONTAINER = ident("The blob container")
BLOB = text("The blob's name (a path such as reports/2026.csv)", maxLength=1024)
WHEN = text("A time, ISO 8601 (2026-10-29T10:00:00Z)")


def _op(name: str, summary: str, args: dict[str, Any] | None = None, required: tuple[str, ...] = (),
        method: str = "GET") -> Operation:
    return Operation(name, summary, method=method, args=args or {}, required=required, runner=CLOUD)


S3 = ConnectorSpec(
    name="s3", label="S3", group=INFRA, read_only=True,
    summary="buckets and objects of AWS S3 or an S3-compatible store (MinIO, Backblaze B2, Cloudflare R2, Wasabi)",
    docs="https://docs.aws.amazon.com/AmazonS3/latest/API/", default_url="http://127.0.0.1:9000",
    auth=Auth(kind="sigv4"), account_hint="the access key id",
    secret_hint="the secret access key (or JSON with access_key_id, secret_access_key, session_token)",
    defaults={"provider": "aws", "region": "us-east-1"}, choices={"provider": S3_PROVIDERS},
    notes="read-only (ListBuckets, ListObjectsV2, HeadObject, GetObject with a byte range); give the key an "
          "s3:ListAllMyBuckets / s3:ListBucket / s3:GetObject policy only",
    operations=(
        _op("buckets", "The buckets of the account (ListBuckets)"),
        _op("objects", "The objects of a bucket, one page (ListObjectsV2)", {
            "bucket": BUCKET, "prefix": PREFIX, "delimiter": DELIMITER, "continuation": TOKEN,
            "start_after": text("List the keys after this one"), "limit": PAGE}, ("bucket",)),
        _op("head", "One object's size, type, date and metadata (HeadObject)", {"bucket": BUCKET, "key": KEY},
            ("bucket", "key"), method="HEAD"),
        _op("get", "Part of an object's content: text, or base64 for binary data (GetObject with a range)", {
            "bucket": BUCKET, "key": KEY, "offset": OFFSET, "length": LENGTH}, ("bucket", "key")),
    ))

AWS = ConnectorSpec(
    name="aws", label="AWS (read-only)", group=INFRA, read_only=True,
    summary="the owner's AWS account: who signs in, EC2 instances and regions, CloudWatch metrics, the costs",
    docs="https://docs.aws.amazon.com/", base_url="https://{service}.{region}.amazonaws.com",
    auth=Auth(kind="sigv4"), account_hint="the access key id",
    secret_hint="the secret access key of an IAM user with ReadOnlyAccess (or JSON with access_key_id, "
                "secret_access_key, session_token)",
    notes="options.region is required; the aws partition only (not China or GovCloud); Cost Explorer bills each "
          "request (USD 0.01)",
    operations=(
        _op("identity", "The account and user of the key (STS GetCallerIdentity)"),
        _op("regions", "The regions enabled for the account (EC2 DescribeRegions)"),
        _op("instances", "The EC2 instances of the region (DescribeInstances)", {
            "instance_ids": strings("Only these instance ids"),
            "state": choice("Only the instances in this state", ["pending", "running", "stopping", "stopped",
                                                                 "shutting-down", "terminated"]),
            "limit": number("How many results at most", minimum=5, maximum=1000, default=100), "next_token": TOKEN}),
        _op("metrics", "The CloudWatch metrics available (ListMetrics)", {
            "namespace": text("Namespace, e.g. AWS/EC2"), "metric": text("Metric name, e.g. CPUUtilization"),
            "dimension": text("A dimension name, e.g. InstanceId"), "value": text("That dimension's value"),
            "next_token": TOKEN}),
        _op("metric_data", "One metric's values over a time range (CloudWatch GetMetricData)", {
            "namespace": text("Namespace, e.g. AWS/EC2"), "metric": text("Metric name, e.g. CPUUtilization"),
            "dimension": text("A dimension name, e.g. InstanceId"), "value": text("That dimension's value"),
            "stat": choice("The statistic", ["Average", "Sum", "Minimum", "Maximum", "SampleCount", "p90", "p99"]),
            "period": number("Seconds per value (a multiple of 60)", minimum=1, maximum=86400, default=300),
            "start": WHEN, "end": WHEN}, ("namespace", "metric", "start", "end")),
        _op("costs", "The costs of a period (Cost Explorer GetCostAndUsage; billed per request)", {
            "start": text("First day, YYYY-MM-DD"), "end": text("Day after the last, YYYY-MM-DD"),
            "granularity": choice("Per day or per month", ["DAILY", "MONTHLY"]),
            "metric": choice("The cost measure", ["UnblendedCost", "BlendedCost", "AmortizedCost", "NetUnblendedCost",
                                                  "UsageQuantity"]),
            "group_by": choice("Split by", ["SERVICE", "LINKED_ACCOUNT", "REGION", "USAGE_TYPE"])},
            ("start", "end"), method="POST"),
    ))

AZURE = ConnectorSpec(
    name="azure", label="Azure (read-only)", group=INFRA, read_only=True,
    summary="the owner's Azure subscriptions, resources, virtual machines, metrics and Blob Storage, read-only",
    docs="https://learn.microsoft.com/rest/api/azure/", base_url="https://management.azure.com",
    auth=Auth(kind="oauth2-client"),
    secret_hint="JSON with tenant_id, client_id, client_secret (an app registration with the Reader role); for "
                "Blob Storage also storage_key (Shared Key) or sas (a SAS token), or the Storage Blob Data Reader "
                "role", scopes="https://management.azure.com/.default, https://storage.azure.com/.default",
    notes="Resource Manager reads need options.subscription_id (or the argument), Blob Storage reads "
          "options.storage_account",
    operations=(
        _op("subscriptions", "The subscriptions the app can read"),
        _op("resource_groups", "The resource groups of a subscription", {"subscription_id": SUBSCRIPTION}),
        _op("resources", "The resources of a subscription or of one resource group", {
            "subscription_id": SUBSCRIPTION, "resource_group": RESOURCE_GROUP,
            "filter": text("An OData $filter, e.g. resourceType eq 'Microsoft.Compute/virtualMachines'"),
            "limit": PAGE}),
        _op("virtual_machines", "The virtual machines of a subscription or of one resource group", {
            "subscription_id": SUBSCRIPTION, "resource_group": RESOURCE_GROUP}),
        _op("vm_status", "A virtual machine's power state and health (instanceView)", {
            "subscription_id": SUBSCRIPTION, "resource_group": RESOURCE_GROUP, "vm": ident("The VM's name")},
            ("resource_group", "vm")),
        _op("metrics", "A resource's Azure Monitor metrics", {
            "resource_id": text("The resource id, /subscriptions/.../providers/..."),
            "metrics": text("Metric names, comma separated, e.g. Percentage CPU"),
            "timespan": text("start/end, ISO 8601, e.g. 2026-10-28T00:00:00Z/2026-10-29T00:00:00Z"),
            "interval": text("Granularity, ISO 8601, e.g. PT1H"),
            "aggregation": text("e.g. Average,Maximum")}, ("resource_id", "metrics")),
        _op("containers", "The blob containers of the storage account", {"prefix": PREFIX, "marker": TOKEN,
                                                                         "limit": PAGE}),
        _op("blobs", "The blobs of a container, one page", {
            "container": CONTAINER, "prefix": PREFIX, "delimiter": DELIMITER, "marker": TOKEN, "limit": PAGE},
            ("container",)),
        _op("blob_properties", "One blob's size, type, date and metadata", {"container": CONTAINER, "blob": BLOB},
            ("container", "blob"), method="HEAD"),
        _op("blob_read", "Part of a blob's content: text, or base64 for binary data", {
            "container": CONTAINER, "blob": BLOB, "offset": OFFSET, "length": LENGTH}, ("container", "blob")),
    ))

GCP = ConnectorSpec(
    name="gcp", label="Google Cloud (read-only)", group=INFRA, read_only=True,
    summary="the owner's Google Cloud project: Cloud Storage, Compute Engine instances, Cloud Monitoring",
    docs="https://cloud.google.com/apis/docs/overview", base_url="https://{service}.googleapis.com",
    auth=Auth(kind="jwt"), dependency="cryptography", dependency_mb=4.5,
    secret_hint="the JSON key file of a service account with the Viewer role (roles/viewer)",
    scopes="https://www.googleapis.com/auth/cloud-platform.read-only",
    notes="signs its JWT (RS256) with the cryptography package; options.project (or the key's project_id)",
    operations=(
        _op("buckets", "The Cloud Storage buckets of the project", {"prefix": PREFIX, "page_token": TOKEN,
                                                                   "limit": PAGE}),
        _op("objects", "The objects of a bucket, one page", {
            "bucket": BUCKET, "prefix": PREFIX, "delimiter": DELIMITER, "page_token": TOKEN, "limit": PAGE},
            ("bucket",)),
        _op("object", "One object's size, type, dates and metadata", {"bucket": BUCKET, "name": KEY},
            ("bucket", "name")),
        _op("object_read", "Part of an object's content: text, or base64 for binary data", {
            "bucket": BUCKET, "name": KEY, "offset": OFFSET, "length": LENGTH}, ("bucket", "name")),
        _op("instances", "The Compute Engine instances (all zones, or one)", {
            "zone": ident("One zone, e.g. europe-west1-b"), "filter": text("A filter, e.g. status = RUNNING"),
            "page_token": TOKEN, "limit": number("How many results at most", minimum=1, maximum=500, default=100)}),
        _op("metric_descriptors", "The Cloud Monitoring metric types", {
            "filter": text("A filter, e.g. metric.type = starts_with(\"compute.googleapis.com\")"), "limit": PAGE}),
        _op("time_series", "One metric's time series over a time range (Cloud Monitoring)", {
            "filter": text("e.g. metric.type = \"compute.googleapis.com/instance/cpu/utilization\""),
            "start": WHEN, "end": WHEN, "alignment_period": text("e.g. 300s"),
            "aligner": choice("How the points of a period are combined", ["ALIGN_MEAN", "ALIGN_MAX", "ALIGN_MIN",
                                                                         "ALIGN_SUM", "ALIGN_RATE"]),
            "page_token": TOKEN, "limit": PAGE}, ("filter", "start", "end")),
    ))

CLOUD_SPECS = (S3, AWS, AZURE, GCP)


# --------------------------------------------------------------------------- settings checks (no I/O)


def options_of(spec: ConnectorSpec, config: Any) -> dict[str, Any]:
    return {**spec.defaults, **{k: v for k, v in config.options.items() if v not in (None, "")}}


def s3_endpoint(options: dict[str, Any], url: str) -> str:
    """The S3 endpoint (scheme://host[:port]) of the owner's provider; "" when what it needs is missing."""
    provider = str(options.get("provider") or "aws")
    if provider == "custom":
        address = str(options.get("endpoint") or url or "").strip()
        parts = urlsplit(address)
        return f"{parts.scheme}://{parts.netloc}" if parts.scheme in ("http", "https") and parts.netloc else ""
    template = S3_HOSTS.get(provider, "")
    try:
        return "https://" + template.format(**{key: str(value) for key, value in options.items()}) if template else ""
    except KeyError:
        return ""


def problem(spec: ConnectorSpec, config: Any) -> str:
    """Why an enabled cloud connector gets no tool ("" = it gets one); hub.problem_of asks it."""
    from engine.integrations.connectors.spec import ConnectorError, option_value

    options = options_of(spec, config)
    needed = {"s3": {"aws": ("region",), "b2": ("region",), "wasabi": ("region",), "r2": ("account_id",),
                     "custom": ()}.get(str(options.get("provider")), ()),
              "aws": ("region",)}.get(spec.name, ())
    if spec.name == "s3" and options.get("provider") not in S3_PROVIDERS:
        return f"options.provider must be one of {', '.join(S3_PROVIDERS)}"
    missing = [name for name in needed if not options.get(name)]
    if missing:
        return "no " + ", ".join(f"options.{name}" for name in missing) + " configured"
    try:
        for name in ("region", "account_id", "project", "storage_account", "subscription_id"):
            if options.get(name):
                option_value(name, options[name])
    except ConnectorError as exc:
        return str(exc)
    if spec.name == "s3" and not s3_endpoint(options, config.url):
        return "no endpoint (options.endpoint or url, e.g. http://127.0.0.1:9000) for provider custom"
    if spec.name == "s3" and options.get("style") not in (None, "virtual", "path"):
        return "options.style must be virtual or path"
    if spec.name == "gcp":
        from engine.integrations.connectors.cloud_auth import cryptography_installed
        if not cryptography_installed():
            return ("needs the Python library cryptography to sign its JWT (pip install cryptography, about "
                    f"{spec.dependency_mb:g} MB): not installed, ask the owner")
    return ""


def is_cloud_spec(spec: Any) -> bool:
    return any(op.runner == CLOUD for op in getattr(spec, "operations", ()))


def reached_address(spec: ConnectorSpec, config: Any) -> str:
    """The address the doctor judges for "goes online": the S3 endpoint (a custom one may be on the home network)."""
    return s3_endpoint(options_of(spec, config), config.url) if spec.name == "s3" else config.url
