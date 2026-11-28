"""
CN-7 CRM / commerce: HubSpot, Salesforce, Odoo, and Stripe and Shopify (both read-only, always).

Endpoints from the services' documentation (read 2026-10-29):

  hubspot     developers.hubspot.com/docs/api-reference (CRM v3): https://api.hubapi.com with a private app's access
              token (Bearer; give it only the crm.objects.*.read scopes for read-only): GET /crm/v3/objects/{type},
              /crm/v3/objects/{type}/{id}, POST /crm/v3/objects/{type}/search (a read), GET /crm/v3/owners,
              /crm/v3/pipelines/{type}; PATCH /crm/v3/objects/{type}/{id} is the one write
  salesforce  developer.salesforce.com/docs/atlas.en-us.api_rest.meta: the org's My Domain address, an access token
              (Bearer, e.g. from `sf org display`; it expires), /services/data/{version}/query?q= (SOQL reads only),
              /search?q= (SOSL), /sobjects/{type}/{id}, /sobjects/{type}/describe, /limits; PATCH a record = the write
  odoo        odoo.com/documentation/19.0/developer/reference/external_api.html, the JSON-2 API (Odoo 19+; /xmlrpc and
              /jsonrpc are scheduled for removal in Odoo 22): POST /json/2/{model}/{method} with an API key (Bearer)
              and X-Odoo-Database when the server hosts several databases. Reads search_read, read, search_count,
              fields_get; writes create and write; unlink is NEVER offered (nothing is deleted from here)
  stripe      docs.stripe.com/api: https://api.stripe.com/v1 with a RESTRICTED key (rk_..., read permissions): list,
              retrieve and search of the main objects, the balance. READ-ONLY in CarlEgid whatever the key or
              `writes` allow (read_only): no payment, refund, payout or change can be sent from here
  shopify     shopify.dev/docs/api/admin-graphql (stable 2026-07): https://{shop}.myshopify.com/admin/api/{version}/
              graphql.json with header X-Shopify-Access-Token (a custom app's Admin API token, read_* scopes). Only
              the FIXED queries below are sent (the model fills their variables, never the GraphQL text): no mutation
              can ever leave CarlEgid. READ-ONLY like Stripe
"""

from __future__ import annotations

from typing import Any

from engine.integrations.connectors.spec import (
    COMMERCE, LIMIT, MAX_SEGMENT, Auth, ConnectorError, ConnectorSpec, Operation, choice, ident, number, text,
)

ID_ITEM = {"type": "string", "maxLength": MAX_SEGMENT}
HUBSPOT_TYPES = ["contacts", "companies", "deals", "tickets", "products", "line_items", "quotes", "calls", "emails",
                 "meetings", "notes", "tasks"]
HUBSPOT_TYPE = choice("Object type", HUBSPOT_TYPES)
PROPERTIES = {"type": "array", "items": ID_ITEM, "maxItems": 50, "description": "Properties to return"}
OBJECT_ID = ident("Object id")


def _hubspot_list(answer: Any) -> Any:
    if not isinstance(answer, dict) or "results" not in answer:
        return answer
    return {"results": [{"id": r.get("id"), "properties": r.get("properties")} for r in answer["results"]],
            "next": ((answer.get("paging") or {}).get("next") or {}).get("after"), "total": answer.get("total")}


HUBSPOT = ConnectorSpec(
    name="hubspot", label="HubSpot CRM", group=COMMERCE,
    summary="contacts, companies, deals, tickets and their owners and pipelines",
    docs="https://developers.hubspot.com/docs/api-reference/crm-objects-v3", base_url="https://api.hubapi.com",
    secret_hint="a private app's access token (crm.objects.*.read scopes; .write ones only for update)",
    keywords=r"\bhubspot\b",
    operations=(
        Operation("list", "Objects of a type, page by page", path="/crm/v3/objects/{object_type}", args={
                  "object_type": HUBSPOT_TYPE, "limit": LIMIT, "after": ident("Page cursor"), "properties": PROPERTIES},
                  required=("object_type",), query=("limit", "after", "properties"), shape=_hubspot_list),
        Operation("get", "One object", path="/crm/v3/objects/{object_type}/{object_id}", args={
                  "object_type": HUBSPOT_TYPE, "object_id": OBJECT_ID, "properties": PROPERTIES},
                  required=("object_type", "object_id"), query=("properties",)),
        Operation("search", "Full-text search of a type", method="POST", path="/crm/v3/objects/{object_type}/search",
                  args={"object_type": HUBSPOT_TYPE, "query": text("Words"), "limit": LIMIT, "properties": PROPERTIES},
                  required=("object_type", "query"), body=("query", "limit", "properties"), shape=_hubspot_list),
        Operation("owners", "Owners (users) of the account", path="/crm/v3/owners", args={"limit": LIMIT},
                  query=("limit",)),
        Operation("pipelines", "Pipelines and stages of deals or tickets", path="/crm/v3/pipelines/{object_type}",
                  args={"object_type": choice("Object type", ("deals", "tickets"))}, required=("object_type",)),
        Operation("update", "Change properties of one object", method="PATCH",
                  path="/crm/v3/objects/{object_type}/{object_id}", args={
                  "object_type": HUBSPOT_TYPE, "object_id": OBJECT_ID,
                  "properties": {"type": "object", "maxProperties": 50, "description": "{property: new value}",
                                 "additionalProperties": {"type": "string", "maxLength": 2000}}},
                  required=("object_type", "object_id", "properties"), body=("properties",), write=True),
    ))

SALESFORCE_API = "{url}/services/data/{api_version}"
SOBJECT = ident("Object type, e.g. Account")
RECORD_ID = ident("Record id")


def _describe(answer: Any) -> Any:
    if not isinstance(answer, dict):
        return answer
    return {"name": answer.get("name"), "label": answer.get("label"),
            "fields": [{"name": f.get("name"), "type": f.get("type"), "label": f.get("label")}
                       for f in answer.get("fields") or []]}


SALESFORCE = ConnectorSpec(
    name="salesforce", label="Salesforce", group=COMMERCE,
    summary="records of the org: SOQL queries, SOSL search, describe, limits",
    docs="https://developer.salesforce.com/docs/atlas.en-us.api_rest.meta/api_rest/",
    default_url="https://<domain>.my.salesforce.com", defaults={"api_version": "v62.0"},
    auth=Auth(oauth_token_url="{url}/services/oauth2/token", oauth_authorize_url="{url}/services/oauth2/authorize",
              oauth_scope="api refresh_token"),
    secret_hint="an access token (e.g. from `sf org display`; it expires), or the refresh record of the sign-in "
                "through a connected app (Settings > Connectors)", keywords=r"\bsalesforce\b",
    notes="url: the org's My Domain address; options.api_version (default v62.0)",
    operations=(
        Operation("query", "SOQL query (reads only)", base=SALESFORCE_API, path="/query",
                  args={"soql": text("SELECT ...", maxLength=4000)}, required=("soql",), query=("soql=q",)),
        Operation("search", "SOSL search", base=SALESFORCE_API, path="/search",
                  args={"sosl": text("FIND {...}", maxLength=4000)}, required=("sosl",), query=("sosl=q",)),
        Operation("record", "One record", base=SALESFORCE_API, path="/sobjects/{sobject}/{record_id}",
                  args={"sobject": SOBJECT, "record_id": RECORD_ID}, required=("sobject", "record_id")),
        Operation("describe", "Fields of an object type", base=SALESFORCE_API, path="/sobjects/{sobject}/describe",
                  args={"sobject": SOBJECT}, required=("sobject",), shape=_describe),
        Operation("limits", "API limits of the org", base=SALESFORCE_API, path="/limits"),
        Operation("update", "Change fields of one record", method="PATCH", base=SALESFORCE_API,
                  path="/sobjects/{sobject}/{record_id}", args={
                  "sobject": SOBJECT, "record_id": RECORD_ID,
                  "fields": {"type": "object", "maxProperties": 50, "description": "{field: new value}"}},
                  required=("sobject", "record_id", "fields"), body_arg="fields", write=True),
    ))

ODOO_MODEL = ident("Model, e.g. res.partner")
DOMAIN = {"type": "array", "items": {"type": "array"}, "maxItems": 30,
          "description": "Domain, e.g. [[\"is_company\",\"=\",true]]"}
FIELDS = {"type": "array", "items": ID_ITEM, "maxItems": 60, "description": "Fields to return"}
IDS = {"type": "array", "items": {"type": "integer"}, "maxItems": 200, "description": "Record ids"}
VALUES = {"type": "object", "maxProperties": 60, "description": "{field: value}"}


def _odoo(method: str) -> str:
    """JSON-2: POST /json/2/<model>/<method>, the method's named parameters in the body."""
    return f"/json/2/{{model}}/{method}"


ODOO = ConnectorSpec(
    name="odoo", label="Odoo", group=COMMERCE,
    summary="records of any model (partners, sales orders, invoices, products...) through the JSON-2 API",
    docs="https://www.odoo.com/documentation/19.0/developer/reference/external_api.html",
    default_url="https://erp.example.com", option_headers={"X-Odoo-Database": "database"},
    secret_hint="an API key (Preferences > Account Security)", keywords=r"\bodoo\b",
    notes="Odoo 19 or later (JSON-2); options.database only when the server hosts several databases; records are "
          "never deleted from here (no unlink)",
    operations=(
        Operation("search_read", "Records matching a domain", method="POST", path=_odoo("search_read"), args={
                  "model": ODOO_MODEL, "domain": DOMAIN, "fields": FIELDS, "limit": LIMIT,
                  "offset": number("Records to skip", minimum=0), "order": text("e.g. name asc")},
                  required=("model",), body=("domain", "fields", "limit", "offset", "order"),
                  prepare=lambda a: {"limit": 50, **a}),
        Operation("read", "Records by id", method="POST", path=_odoo("read"),
                  args={"model": ODOO_MODEL, "ids": IDS, "fields": FIELDS}, required=("model", "ids"),
                  body=("ids", "fields")),
        Operation("count", "How many records match a domain", method="POST", path=_odoo("search_count"),
                  args={"model": ODOO_MODEL, "domain": DOMAIN}, required=("model",), body=("domain",)),
        Operation("fields", "Fields of a model", method="POST", path=_odoo("fields_get"), args={"model": ODOO_MODEL},
                  required=("model",), fixed_body={"attributes": ["string", "type", "required"]}),
        Operation("create", "Create one record", method="POST", path=_odoo("create"),
                  args={"model": ODOO_MODEL, "values": VALUES}, required=("model", "values"),
                  body=("vals_list",), prepare=lambda a: {**a, "vals_list": [a["values"]]}, write=True),
        Operation("write", "Change records", method="POST", path=_odoo("write"),
                  args={"model": ODOO_MODEL, "ids": IDS, "values": VALUES}, required=("model", "ids", "values"),
                  body=("ids", "values=vals"), write=True),
    ))

STRIPE_OBJECTS = ["customers", "charges", "payment_intents", "invoices", "subscriptions", "products", "prices",
                  "payouts", "refunds", "disputes", "balance_transactions", "events", "checkout/sessions"]
STRIPE_SEARCHABLE = ["customers", "charges", "payment_intents", "invoices", "subscriptions", "products", "prices"]


def _stripe_list(answer: Any) -> Any:
    if isinstance(answer, dict) and isinstance(answer.get("data"), list):
        return {"data": answer["data"], "has_more": answer.get("has_more"), "next_page": answer.get("next_page")}
    return answer


def _stripe_object(allowed: list[str]):
    """The object kind checked against the closed list before it becomes the path (checkout/sessions has a '/')."""
    def prepare(arguments: dict) -> dict:
        if arguments.get("object") not in allowed:
            raise ConnectorError(f"object must be one of {', '.join(allowed)}", kind="invalid_input")
        return arguments
    return prepare


STRIPE = ConnectorSpec(
    name="stripe", label="Stripe (read-only)", group=COMMERCE,
    summary="customers, payments, invoices, subscriptions, payouts and the balance", docs="https://docs.stripe.com/api",
    base_url="https://api.stripe.com/v1", secret_hint="a RESTRICTED API key (rk_..., read permissions)",
    read_only=True, keywords=r"\bstripe\b",
    notes="read-only in CarlEgid: no payment, refund, payout or change is ever sent",
    operations=(
        Operation("balance", "The account balance", path="/balance"),
        Operation("list", "Objects of a kind, newest first", path="/{object}", args={
                  "object": choice("Object kind", STRIPE_OBJECTS), "limit": LIMIT,
                  "starting_after": ident("Last id of the previous page"), "customer": ident("Customer id")},
                  required=("object",), query=("limit", "starting_after", "customer"), slash_path=("object",),
                  prepare=_stripe_object(STRIPE_OBJECTS), shape=_stripe_list),
        Operation("get", "One object", path="/{object}/{id}", args={
                  "object": choice("Object kind", STRIPE_OBJECTS), "id": ident("Object id")},
                  required=("object", "id"), slash_path=("object",), prepare=_stripe_object(STRIPE_OBJECTS)),
        Operation("search", "Search with Stripe's query language, e.g. email:'a@b.c'", path="/{object}/search", args={
                  "object": choice("Object kind", STRIPE_SEARCHABLE), "query": text("Query"), "limit": LIMIT},
                  required=("object", "query"), query=("query", "limit"), slash_path=("object",),
                  prepare=_stripe_object(STRIPE_SEARCHABLE), shape=_stripe_list),
    ))

SHOPIFY_QUERIES = {
    "shop": "query { shop { name email myshopifyDomain currencyCode plan { displayName } } }",
    "products": ("query($first: Int!, $query: String) { products(first: $first, query: $query) { edges { node { "
                 "id title handle status vendor productType totalInventory updatedAt } } } }"),
    "product": ("query($id: ID!) { product(id: $id) { id title handle status vendor descriptionHtml tags "
                "variants(first: 50) { edges { node { id title sku price inventoryQuantity } } } } }"),
    "orders": ("query($first: Int!, $query: String) { orders(first: $first, query: $query, reverse: true) { edges { "
               "node { id name createdAt displayFinancialStatus displayFulfillmentStatus "
               "totalPriceSet { shopMoney { amount currencyCode } } } } } }"),
    "customers": ("query($first: Int!, $query: String) { customers(first: $first, query: $query) { edges { node { "
                  "id displayName email numberOfOrders createdAt } } } }"),
}


def _shopify(name: str):
    """The FIXED query `name` with the model's values as its variables (never GraphQL text from the model)."""
    def prepare(arguments: dict) -> dict:
        variables: dict[str, Any] = {}
        if name in ("products", "orders", "customers"):
            variables = {"first": int(arguments.get("first") or 20)}
            if arguments.get("query"):
                variables["query"] = str(arguments["query"])
        elif name == "product":
            variables = {"id": str(arguments["id"])}
        return {"graphql": SHOPIFY_QUERIES[name], "variables": variables}
    return prepare


def _edges(answer: Any) -> Any:
    if isinstance(answer, dict) and answer.get("errors") and not answer.get("data"):
        raise ConnectorError(f"Shopify: {str(answer['errors'])[:300]}")
    data = answer.get("data") if isinstance(answer, dict) else None
    if not isinstance(data, dict):
        return answer
    return {key: [edge.get("node") for edge in value["edges"]] if isinstance(value, dict) and "edges" in value
            else value for key, value in data.items()}


def _shopify_read(name: str, summary: str, args: dict | None = None, required: tuple[str, ...] = ()) -> Operation:
    return Operation(name, summary, method="POST", path="/graphql.json", args=args or {}, required=required,
                     body=("graphql=query", "variables"), prepare=_shopify(name), shape=_edges)


SHOPIFY_LIST = {"first": number("How many (max 100)", minimum=1, maximum=100), "query": text("Shopify search syntax")}
SHOPIFY = ConnectorSpec(
    name="shopify", label="Shopify (read-only)", group=COMMERCE, summary="the store's products, orders and customers",
    docs="https://shopify.dev/docs/api/admin-graphql",
    base_url="https://{shop}.myshopify.com/admin/api/{api_version}",
    auth=Auth(kind="header", header="X-Shopify-Access-Token"), defaults={"api_version": "2026-07"},
    secret_hint="a custom app's Admin API access token (read_* scopes)", read_only=True, keywords=r"\bshopify\b",
    notes="options.shop: the store's myshopify subdomain; only fixed read queries are sent",
    operations=(
        _shopify_read("shop", "The store"),
        _shopify_read("products", "Products", SHOPIFY_LIST),
        _shopify_read("product", "One product with its variants", {"id": ident("gid://shopify/Product/...")},
                      ("id",)),
        _shopify_read("orders", "Orders, newest first", SHOPIFY_LIST),
        _shopify_read("customers", "Customers", SHOPIFY_LIST),
    ))

COMMERCE_SPECS = (HUBSPOT, SALESFORCE, ODOO, STRIPE, SHOPIFY)
