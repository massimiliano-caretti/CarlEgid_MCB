"""
The AWS, Azure and Google Cloud runners (catalog_cloud.py; the shared runner and S3 are cloud.py). Each operation
is a fixed, read-only request of the provider's REST reference (read 2026-10-29):

    AWS     STS GetCallerIdentity, EC2 DescribeRegions / DescribeInstances (Query API, 2016-11-15), CloudWatch
            ListMetrics / GetMetricData (Query API, 2010-08-01), Cost Explorer GetCostAndUsage (JSON 1.1, us-east-1)
    Azure   Resource Manager: subscriptions, resource groups, resources, virtual machines and their instance view,
            Azure Monitor metrics; Blob Storage (2023-11-03): containers, blobs, properties, a ranged read
    GCP     Cloud Storage JSON API v1 (buckets, objects, one object, a ranged read), Compute Engine v1 instances
            (aggregated or one zone), Cloud Monitoring v3 (metric descriptors, time series)
"""

from __future__ import annotations

import json
import re
from email.utils import formatdate
from typing import Any
from urllib.parse import quote

import httpx

from engine.integrations.connectors.cloud import (Call, CloudRunner, as_list, byte_range, content_of, dig,
                                                   object_path, query_string, with_query, xml_data)
from engine.integrations.connectors.cloud_auth import (
    AZURE_ARM_SCOPE, AZURE_STORAGE_SCOPE, GOOGLE_TOKEN, JWT_GRANT, azure_token_request, google_assertion, record,
    sas_pairs, service_account, shared_key_header, shared_key_string,
)
from engine.integrations.connectors.spec import ConnectorError, Operation, identifier, option_value

DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
ARM = "https://management.azure.com"
BLOB_VERSION = "2023-11-03"
CONTAINER_NAME = re.compile(r"^[a-z0-9](?:[a-z0-9]|-(?=[a-z0-9])){2,62}$")
STORAGE_ACCOUNT = re.compile(r"^[a-z0-9]{3,24}$")
GOOGLE_HOSTS = ("storage", "compute", "monitoring")


def _limit(arguments: dict[str, Any], default: int = 100, top: int = 1000) -> int:
    try:
        return min(max(int(arguments.get("limit") or default), 1), top)
    except (TypeError, ValueError):
        return default


def _keep(item: Any, keys: tuple[str, ...]) -> Any:
    return {key: item.get(key) for key in keys if key in item} if isinstance(item, dict) else item


# --------------------------------------------------------------------------- AWS


class AwsRunner(CloudRunner):
    QUERY_VERSIONS = {"sts": "2011-06-15", "ec2": "2016-11-15", "monitoring": "2010-08-01"}

    def region(self) -> str:
        region = self.options().get("region")
        if not region:
            raise ConnectorError("AWS: no options.region configured", kind="invalid_input")
        return option_value("region", region)

    def host(self, service: str) -> str:
        return "https://ce.us-east-1.amazonaws.com" if service == "ce" else \
            f"https://{service}.{self.region()}.amazonaws.com"

    def origins(self) -> list[str]:
        return [self.host(service) for service in (*self.QUERY_VERSIONS, "ce")]

    async def query_api(self, operation: Operation, service: str, action: str,
                        pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        url = with_query(self.host(service) + "/", [("Action", action), ("Version", self.QUERY_VERSIONS[service]),
                                                    *pairs])
        _, raw = await self.fetch(operation, Call("GET", url, sign=self.aws_signer(self.region(), service)))
        return xml_data(raw)

    async def op_identity(self, operation: Operation, arguments: dict[str, Any]) -> Any:
        data = await self.query_api(operation, "sts", "GetCallerIdentity", [])
        return _keep(dig(data, "GetCallerIdentityResult") or {}, ("Account", "Arn", "UserId"))

    async def op_regions(self, operation: Operation, arguments: dict[str, Any]) -> Any:
        data = await self.query_api(operation, "ec2", "DescribeRegions", [])
        return [_keep(item, ("regionName", "regionEndpoint", "optInStatus"))
                for item in as_list(dig(data, "regionInfo", "item"))]

    async def op_instances(self, operation: Operation, arguments: dict[str, Any]) -> Any:
        ids = [str(item) for item in arguments.get("instance_ids") or []][:200]
        pairs: list[tuple[str, Any]] = [(f"InstanceId.{index}", value) for index, value in enumerate(ids, 1)]
        if arguments.get("state"):
            pairs += [("Filter.1.Name", "instance-state-name"), ("Filter.1.Value.1", arguments["state"])]
        if not ids:                                       # MaxResults cannot go with instance ids
            pairs.append(("MaxResults", max(_limit(arguments), 5)))
        pairs.append(("NextToken", arguments.get("next_token")))
        data = await self.query_api(operation, "ec2", "DescribeInstances", pairs)
        instances = []
        for reservation in as_list(dig(data, "reservationSet", "item")):
            for item in as_list(dig(reservation, "instancesSet", "item")):
                if not isinstance(item, dict):
                    continue
                instances.append({
                    "id": item.get("instanceId"), "type": item.get("instanceType"),
                    "state": dig(item, "instanceState", "name"), "zone": dig(item, "placement", "availabilityZone"),
                    "launched": item.get("launchTime"), "private_ip": item.get("privateIpAddress"),
                    "public_ip": item.get("ipAddress"),
                    "tags": {tag.get("key"): tag.get("value") for tag in as_list(dig(item, "tagSet", "item"))
                             if isinstance(tag, dict)}})
        return {"instances": instances, "next_token": data.get("nextToken") or None}

    @staticmethod
    def _dimension(prefix: str, arguments: dict[str, Any]) -> list[tuple[str, Any]]:
        if not arguments.get("dimension"):
            return []
        return [(f"{prefix}Dimensions.member.1.Name", arguments["dimension"]),
                (f"{prefix}Dimensions.member.1.Value", arguments.get("value"))]

    async def op_metrics(self, operation: Operation, arguments: dict[str, Any]) -> Any:
        pairs = [("Namespace", arguments.get("namespace")), ("MetricName", arguments.get("metric")),
                 *self._dimension("", arguments), ("NextToken", arguments.get("next_token"))]
        data = await self.query_api(operation, "monitoring", "ListMetrics", pairs)
        result = data.get("ListMetricsResult") or {}
        return {"metrics": [{"namespace": item.get("Namespace"), "metric": item.get("MetricName"),
                             "dimensions": {dimension.get("Name"): dimension.get("Value")
                                            for dimension in as_list(dig(item, "Dimensions", "member"))
                                            if isinstance(dimension, dict)}}
                            for item in as_list(dig(result, "Metrics", "member")) if isinstance(item, dict)],
                "next_token": result.get("NextToken") or None}

    async def op_metric_data(self, operation: Operation, arguments: dict[str, Any]) -> Any:
        base = "MetricDataQueries.member.1."
        pairs = [(base + "Id", "m1"), (base + "MetricStat.Metric.Namespace", arguments.get("namespace")),
                 (base + "MetricStat.Metric.MetricName", arguments.get("metric")),
                 *self._dimension(base + "MetricStat.Metric.", arguments),
                 (base + "MetricStat.Period", int(arguments.get("period") or 300)),
                 (base + "MetricStat.Stat", arguments.get("stat") or "Average"),
                 ("StartTime", arguments.get("start")), ("EndTime", arguments.get("end")),
                 ("ScanBy", "TimestampAscending")]
        data = await self.query_api(operation, "monitoring", "GetMetricData", pairs)
        series = []
        for item in as_list(dig(data, "GetMetricDataResult", "MetricDataResults", "member")):
            if isinstance(item, dict):
                times, values = as_list(dig(item, "Timestamps", "member")), as_list(dig(item, "Values", "member"))
                series.append({"label": item.get("Label"), "status": item.get("StatusCode"),
                               "points": [[when, float(value)] for when, value in zip(times, values)]})
        return series

    async def op_costs(self, operation: Operation, arguments: dict[str, Any]) -> Any:
        start, end = str(arguments.get("start") or ""), str(arguments.get("end") or "")
        if not (DAY.match(start) and DAY.match(end)):
            raise ConnectorError("start and end must be days, YYYY-MM-DD", kind="invalid_input")
        body: dict[str, Any] = {"TimePeriod": {"Start": start, "End": end},
                                "Granularity": arguments.get("granularity") or "MONTHLY",
                                "Metrics": [arguments.get("metric") or "UnblendedCost"]}
        if arguments.get("group_by"):
            body["GroupBy"] = [{"Type": "DIMENSION", "Key": arguments["group_by"]}]
        call = Call("POST", self.host("ce") + "/", body=json.dumps(body).encode(), sign=self.aws_signer(
                    "us-east-1", "ce"), headers={"Content-Type": "application/x-amz-json-1.1",
                                                 "X-Amz-Target": "AWSInsightsIndexService.GetCostAndUsage"})
        _, raw = await self.fetch(operation, call)
        data = json.loads(raw or b"{}")
        return {"results": data.get("ResultsByTime", []), "next_token": data.get("NextPageToken")}


# --------------------------------------------------------------------------- Azure


class AzureRunner(CloudRunner):
    def storage_account(self) -> str:
        account = str(self.options().get("storage_account") or "")
        if not STORAGE_ACCOUNT.match(account):
            raise ConnectorError("Azure: options.storage_account must be the storage account's name (3-24 lower-case "
                                 "letters and digits)", kind="invalid_input")
        return account

    def blob_base(self) -> str:
        return f"https://{self.storage_account()}.blob.core.windows.net"

    def origins(self) -> list[str]:
        origins = [ARM]
        if STORAGE_ACCOUNT.match(str(self.options().get("storage_account") or "")):
            origins.append(self.blob_base())
        return origins

    def record(self) -> dict[str, Any]:
        data = record(self.secret())
        if not data:
            raise ConnectorError("Azure: the secret must be JSON (tenant_id, client_id, client_secret; storage_key "
                                 "or sas for Blob Storage)", kind="refused")
        self.hide(*(str(data.get(key) or "") for key in ("client_secret", "storage_key", "sas")))
        return data

    async def bearer(self, scope: str) -> dict[str, str]:
        endpoint, form = azure_token_request(self.record(), scope, "Azure")
        return {"Authorization": "Bearer " + await self.token(scope, endpoint, form)}

    # ------------------------------------------------------------------ Resource Manager

    def subscription(self, arguments: dict[str, Any]) -> str:
        value = arguments.get("subscription_id") or self.options().get("subscription_id")
        if not value:
            raise ConnectorError("Azure: no subscription (options.subscription_id or the subscription_id argument; "
                                 "the subscriptions operation lists them)", kind="invalid_input")
        return identifier("subscription_id", value)

    def scope_path(self, arguments: dict[str, Any]) -> str:
        path = f"/subscriptions/{self.subscription(arguments)}"
        if arguments.get("resource_group"):
            path += f"/resourceGroups/{identifier('resource_group', arguments['resource_group'])}"
        return path

    async def arm(self, operation: Operation, path: str, pairs: list[tuple[str, Any]]) -> Any:
        call = Call("GET", with_query(ARM + path, pairs), headers=await self.bearer(AZURE_ARM_SCOPE))
        _, raw = await self.fetch(operation, call)
        return json.loads(raw or b"{}")

    @staticmethod
    def page(data: Any, keys: tuple[str, ...]) -> dict[str, Any]:
        items = [_keep(item, keys) for item in as_list(data.get("value"))] if isinstance(data, dict) else data
        more = isinstance(data, dict) and bool(data.get("nextLink"))
        return {"items": items, "more": more}

    async def op_subscriptions(self, operation: Operation, arguments: dict[str, Any]) -> Any:
        data = await self.arm(operation, "/subscriptions", [("api-version", "2022-12-01")])
        return self.page(data, ("subscriptionId", "displayName", "state"))

    async def op_resource_groups(self, operation: Operation, arguments: dict[str, Any]) -> Any:
        data = await self.arm(operation, f"/subscriptions/{self.subscription(arguments)}/resourcegroups",
                              [("api-version", "2021-04-01")])
        return self.page(data, ("name", "location", "tags"))

    async def op_resources(self, operation: Operation, arguments: dict[str, Any]) -> Any:
        data = await self.arm(operation, self.scope_path(arguments) + "/resources", [
            ("api-version", "2021-04-01"), ("$filter", arguments.get("filter")), ("$top", _limit(arguments))])
        return self.page(data, ("id", "name", "type", "location", "kind", "sku", "tags"))

    async def op_virtual_machines(self, operation: Operation, arguments: dict[str, Any]) -> Any:
        data = await self.arm(operation, self.scope_path(arguments) + "/providers/Microsoft.Compute/virtualMachines",
                              [("api-version", "2024-07-01")])
        if isinstance(data, dict):
            data["value"] = [{"id": item.get("id"), "name": item.get("name"), "location": item.get("location"),
                              "size": dig(item, "properties", "hardwareProfile", "vmSize"),
                              "state": dig(item, "properties", "provisioningState")}
                             for item in as_list(data.get("value")) if isinstance(item, dict)]
        return self.page(data, ("id", "name", "location", "size", "state"))

    async def op_vm_status(self, operation: Operation, arguments: dict[str, Any]) -> Any:
        path = (self.scope_path(arguments) + "/providers/Microsoft.Compute/virtualMachines/"
                + identifier("vm", arguments.get("vm")) + "/instanceView")
        data = await self.arm(operation, path, [("api-version", "2024-07-01")])
        return {"statuses": [_keep(item, ("code", "displayStatus", "time")) for item in as_list(data.get("statuses"))],
                "agent": dig(data, "vmAgent", "statuses")}

    async def op_metrics(self, operation: Operation, arguments: dict[str, Any]) -> Any:
        resource = str(arguments.get("resource_id") or "").strip().rstrip("/")
        parts = resource.split("/")[1:]
        if not resource.startswith("/subscriptions/") or len(parts) < 4 or any(
                part in ("", ".", "..") or any(ord(char) < 32 for char in part) for part in parts):
            raise ConnectorError("resource_id must be a resource's id, /subscriptions/.../providers/...",
                                 kind="invalid_input")
        path = "/" + "/".join(quote(part, safe="") for part in parts) + "/providers/Microsoft.Insights/metrics"
        return await self.arm(operation, path, [
            ("api-version", "2023-10-01"), ("metricnames", arguments.get("metrics")),
            ("timespan", arguments.get("timespan")), ("interval", arguments.get("interval")),
            ("aggregation", arguments.get("aggregation"))])

    # ------------------------------------------------------------------ Blob Storage

    async def blob_call(self, method: str, path: str, pairs: list[tuple[str, Any]],
                        headers: dict[str, str] | None = None) -> Call:
        """A Blob Storage request with the record's sign-in: Shared Key, else SAS, else an Entra ID token."""
        data, account = self.record(), self.storage_account()
        headers = {"x-ms-version": BLOB_VERSION, **(headers or {})}
        if data.get("storage_key"):
            key = str(data["storage_key"])

            async def sign(request: httpx.Request) -> None:
                request.headers["x-ms-date"] = formatdate(usegmt=True)
                raw_path, _, raw_query = request.url.raw_path.decode("ascii").partition("?")
                string = shared_key_string(request.method, dict(request.headers), account, raw_path, raw_query)
                request.headers["Authorization"] = shared_key_header(account, key, string)
            return Call(method, with_query(self.blob_base() + path, pairs), headers=headers, sign=sign)
        if data.get("sas"):
            url = with_query(self.blob_base() + path, pairs)
            sas = query_string(sas_pairs(str(data["sas"])))
            return Call(method, url + ("&" if "?" in url else "?") + sas, headers=headers)
        return Call(method, with_query(self.blob_base() + path, pairs),
                    headers={**headers, **await self.bearer(AZURE_STORAGE_SCOPE)})

    def container(self, arguments: dict[str, Any]) -> str:
        name = str(arguments.get("container") or "")
        if not CONTAINER_NAME.match(name) and name != "$root":
            raise ConnectorError("container: not a container name (3-63 lower-case letters, digits and -)",
                                 kind="invalid_input")
        return quote(name, safe="")

    async def op_containers(self, operation: Operation, arguments: dict[str, Any]) -> Any:
        call = await self.blob_call("GET", "/", [("comp", "list"), ("prefix", arguments.get("prefix")),
                                                 ("marker", arguments.get("marker")),
                                                 ("maxresults", _limit(arguments))])
        _, raw = await self.fetch(operation, call)
        data = xml_data(raw)
        return {"containers": [{"name": item.get("Name"), "modified": dig(item, "Properties", "Last-Modified")}
                               for item in as_list(dig(data, "Containers", "Container")) if isinstance(item, dict)],
                "marker": data.get("NextMarker") or None}

    async def op_blobs(self, operation: Operation, arguments: dict[str, Any]) -> Any:
        call = await self.blob_call("GET", "/" + self.container(arguments), [
            ("restype", "container"), ("comp", "list"), ("prefix", arguments.get("prefix")),
            ("delimiter", arguments.get("delimiter")), ("marker", arguments.get("marker")),
            ("maxresults", _limit(arguments))])
        _, raw = await self.fetch(operation, call)
        data = xml_data(raw)
        blobs = dig(data, "Blobs") or {}
        return {"blobs": [{"name": item.get("Name"), "size": dig(item, "Properties", "Content-Length"),
                           "type": dig(item, "Properties", "Content-Type"),
                           "modified": dig(item, "Properties", "Last-Modified")}
                          for item in as_list(blobs.get("Blob")) if isinstance(item, dict)],
                "prefixes": [item.get("Name") for item in as_list(blobs.get("BlobPrefix")) if isinstance(item, dict)],
                "marker": data.get("NextMarker") or None}

    def blob_path(self, arguments: dict[str, Any]) -> str:
        return f"/{self.container(arguments)}/{object_path('blob', arguments.get('blob'))}"

    async def op_blob_properties(self, operation: Operation, arguments: dict[str, Any]) -> Any:
        headers, _ = await self.fetch(operation, await self.blob_call("HEAD", self.blob_path(arguments), []))
        return {"blob": arguments.get("blob"), "size": int(headers.get("content-length") or 0),
                "type": headers.get("content-type", ""), "modified": headers.get("last-modified", ""),
                "etag": headers.get("etag", ""), "blob_type": headers.get("x-ms-blob-type", ""),
                "tier": headers.get("x-ms-access-tier", ""),
                "metadata": {name[len("x-ms-meta-"):]: value for name, value in headers.items()
                             if name.lower().startswith("x-ms-meta-")}}

    async def op_blob_read(self, operation: Operation, arguments: dict[str, Any]) -> Any:
        first, last = byte_range(arguments)
        call = await self.blob_call("GET", self.blob_path(arguments), [], {"x-ms-range": f"bytes={first}-{last}"})
        headers, raw = await self.fetch(operation, call)
        return {"blob": arguments.get("blob"), **content_of(raw[:last - first + 1], headers, first)}


# --------------------------------------------------------------------------- Google Cloud


class GcpRunner(CloudRunner):
    def account(self) -> dict[str, str]:
        account = service_account(self.secret())
        self.hide(account["private_key"])
        return account

    def project(self) -> str:
        value = self.options().get("project") or self.account().get("project_id")
        if not value:
            raise ConnectorError("Google Cloud: no project (options.project, or project_id in the key file)",
                                 kind="invalid_input")
        return option_value("project", value)

    def origins(self) -> list[str]:
        return [f"https://{host}.googleapis.com" for host in GOOGLE_HOSTS]

    async def bearer(self) -> dict[str, str]:
        assertion = google_assertion(self.account())
        self.hide(assertion)
        token = await self.token("google", GOOGLE_TOKEN, {"grant_type": JWT_GRANT, "assertion": assertion})
        return {"Authorization": "Bearer " + token}

    async def get(self, operation: Operation, url: str, headers: dict[str, str] | None = None
                  ) -> tuple[httpx.Headers, bytes]:
        return await self.fetch(operation, Call("GET", url, headers={**(headers or {}), **await self.bearer()}))

    async def get_json(self, operation: Operation, url: str) -> Any:
        _, raw = await self.get(operation, url)
        return json.loads(raw or b"{}")

    def object_url(self, arguments: dict[str, Any]) -> str:
        object_path("name", arguments.get("name"))                  # the same checks as an S3 key
        return (f"https://storage.googleapis.com/storage/v1/b/{identifier('bucket', arguments.get('bucket'))}/o/"
                + quote(str(arguments.get("name")), safe=""))

    async def op_buckets(self, operation: Operation, arguments: dict[str, Any]) -> Any:
        data = await self.get_json(operation, with_query("https://storage.googleapis.com/storage/v1/b", [
            ("project", self.project()), ("prefix", arguments.get("prefix")),
            ("pageToken", arguments.get("page_token")), ("maxResults", _limit(arguments))]))
        return {"buckets": [_keep(item, ("name", "location", "storageClass", "timeCreated", "updated"))
                            for item in as_list(data.get("items"))], "page_token": data.get("nextPageToken")}

    async def op_objects(self, operation: Operation, arguments: dict[str, Any]) -> Any:
        bucket = identifier("bucket", arguments.get("bucket"))
        data = await self.get_json(operation, with_query(f"https://storage.googleapis.com/storage/v1/b/{bucket}/o", [
            ("prefix", arguments.get("prefix")), ("delimiter", arguments.get("delimiter")),
            ("pageToken", arguments.get("page_token")), ("maxResults", _limit(arguments))]))
        return {"objects": [_keep(item, ("name", "size", "contentType", "updated", "storageClass"))
                            for item in as_list(data.get("items"))],
                "prefixes": as_list(data.get("prefixes")), "page_token": data.get("nextPageToken")}

    async def op_object(self, operation: Operation, arguments: dict[str, Any]) -> Any:
        data = await self.get_json(operation, self.object_url(arguments))
        return _keep(data, ("name", "bucket", "size", "contentType", "timeCreated", "updated", "storageClass",
                            "md5Hash", "crc32c", "metadata"))

    async def op_object_read(self, operation: Operation, arguments: dict[str, Any]) -> Any:
        first, last = byte_range(arguments)
        headers, raw = await self.get(operation, with_query(self.object_url(arguments), [("alt", "media")]),
                                      {"Range": f"bytes={first}-{last}"})
        return {"name": arguments.get("name"), **content_of(raw[:last - first + 1], headers, first)}

    async def op_instances(self, operation: Operation, arguments: dict[str, Any]) -> Any:
        base = f"https://compute.googleapis.com/compute/v1/projects/{self.project()}"
        zone = arguments.get("zone")
        path = f"/zones/{identifier('zone', zone)}/instances" if zone else "/aggregated/instances"
        data = await self.get_json(operation, with_query(base + path, [
            ("filter", arguments.get("filter")), ("pageToken", arguments.get("page_token")),
            ("maxResults", _limit(arguments, top=500))]))
        found = as_list(data.get("items")) if zone else [
            item for group in (data.get("items") or {}).values() if isinstance(group, dict)
            for item in as_list(group.get("instances"))]
        return {"instances": [{"name": item.get("name"), "zone": str(item.get("zone", "")).rsplit("/", 1)[-1],
                               "machine": str(item.get("machineType", "")).rsplit("/", 1)[-1],
                               "status": item.get("status"), "created": item.get("creationTimestamp"),
                               "internal_ip": dig((item.get("networkInterfaces") or [{}])[0], "networkIP")}
                              for item in found if isinstance(item, dict)],
                "page_token": data.get("nextPageToken")}

    async def op_metric_descriptors(self, operation: Operation, arguments: dict[str, Any]) -> Any:
        url = f"https://monitoring.googleapis.com/v3/projects/{self.project()}/metricDescriptors"
        data = await self.get_json(operation, with_query(url, [("filter", arguments.get("filter")),
                                                               ("pageSize", _limit(arguments))]))
        return [_keep(item, ("type", "displayName", "metricKind", "valueType", "unit"))
                for item in as_list(data.get("metricDescriptors"))]

    async def op_time_series(self, operation: Operation, arguments: dict[str, Any]) -> Any:
        url = f"https://monitoring.googleapis.com/v3/projects/{self.project()}/timeSeries"
        pairs = [("filter", arguments.get("filter")), ("interval.startTime", arguments.get("start")),
                 ("interval.endTime", arguments.get("end")), ("pageSize", _limit(arguments)),
                 ("pageToken", arguments.get("page_token"))]
        if arguments.get("alignment_period"):
            pairs += [("aggregation.alignmentPeriod", arguments["alignment_period"]),
                      ("aggregation.perSeriesAligner", arguments.get("aligner") or "ALIGN_MEAN")]
        data = await self.get_json(operation, with_query(url, pairs))
        return {"series": data.get("timeSeries", []), "page_token": data.get("nextPageToken")}
