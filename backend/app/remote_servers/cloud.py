"""Cloud provider REST adapters (AWS EC2, Google Compute Engine, Azure, DigitalOcean):
check identity, list VMs and start one. Signing is done by hand over httpx so the
image needs no cloud SDKs (AWS SigV4 and the GCP JWT: keep the canonical formats
exact). All calls are blocking; callers run them through ``asyncio.to_thread``.

``ref`` formats: AWS ``region/id``, GCP ``zone/name``, Azure the full ARM id,
DigitalOcean the droplet id. Each instance's ``config`` fills the server form fields
named by the provider's ``match``.
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import hmac
import json
import re
import time
from typing import Any, Dict, List, Optional
from urllib.parse import quote, urlsplit

import httpx

TIMEOUT = 20


class CloudError(RuntimeError):
    pass


def _http(method: str, url: str, **kw: Any) -> httpx.Response:
    try:
        return httpx.request(method, url, timeout=TIMEOUT, **kw)
    except httpx.HTTPError as exc:
        raise CloudError(f"{method} {url.split('?')[0]} failed: {exc}") from exc


def _json_error(resp: httpx.Response) -> str:
    try:
        data = resp.json()
    except ValueError:
        return (resp.text or f"HTTP {resp.status_code}")[:300]
    err = data.get("error") if isinstance(data, dict) else None
    if isinstance(err, dict):
        msg = err.get("message") or err.get("code") or json.dumps(err)
    elif isinstance(err, str):
        msg = data.get("error_description") or data.get("message") or err
    else:
        msg = (data.get("message") if isinstance(data, dict) else None) or json.dumps(data)
    return str(msg)[:300]


def _require(values: Dict[str, Any], *keys: str) -> None:
    missing = [k for k in keys if not str(values.get(k) or "").strip()]
    if missing:
        raise CloudError("Missing: " + ", ".join(missing))


def _instance(ref: str, name: str, state: Optional[str], public_ip: Optional[str], private_ip: Optional[str],
              location: Optional[str], config: Dict[str, Any]) -> Dict[str, Any]:
    cfg = dict(config)
    if public_ip:
        cfg["host"] = public_ip
    return {"ref": ref, "name": name or ref, "state": (state or "unknown").upper(), "public_ip": public_ip,
            "private_ip": private_ip, "location": location, "config": cfg}


# --------------------------------------------------------------------------- AWS
def _strip_ns(xml: str) -> str:
    xml = re.sub(r'\sxmlns(:\w+)?="[^"]+"', "", xml, count=0)
    return re.sub(r"<(/?)\w+:", r"<\1", xml)


class AWS:
    match = ["instance_id"]

    @staticmethod
    def creds(values: Dict[str, Any]) -> Dict[str, Any]:
        _require(values, "access_key_id", "secret_access_key")
        regions = [r.strip() for r in str(values.get("regions") or "us-east-1").split(",") if r.strip()]
        return {"key": values["access_key_id"].strip(), "secret": values["secret_access_key"].strip(),
                "token": (values.get("session_token") or "").strip() or None, "regions": regions or ["us-east-1"]}

    @staticmethod
    def _sign(key: bytes, msg: str) -> bytes:
        return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()

    @classmethod
    def _aws_get(cls, c: Dict[str, Any], service: str, region: str, host: str, params: Dict[str, str]):
        import xml.etree.ElementTree as ET

        now = dt.datetime.now(dt.timezone.utc)
        amz_date = now.strftime("%Y%m%dT%H%M%SZ")
        datestamp = now.strftime("%Y%m%d")
        query = "&".join(f"{quote(k, safe='-_.~')}={quote(str(v), safe='-_.~')}" for k, v in sorted(params.items()))
        headers = {"host": host, "x-amz-date": amz_date}
        if c.get("token"):
            headers["x-amz-security-token"] = c["token"]
        signed = ";".join(sorted(headers))
        canonical_headers = "".join(f"{k}:{headers[k]}\n" for k in sorted(headers))
        payload_hash = hashlib.sha256(b"").hexdigest()
        canonical = "\n".join(["GET", "/", query, canonical_headers, signed, payload_hash])
        scope = f"{datestamp}/{region}/{service}/aws4_request"
        to_sign = "\n".join(["AWS4-HMAC-SHA256", amz_date, scope, hashlib.sha256(canonical.encode()).hexdigest()])
        k = cls._sign(("AWS4" + c["secret"]).encode(), datestamp)
        k = cls._sign(k, region)
        k = cls._sign(k, service)
        k = cls._sign(k, "aws4_request")
        signature = hmac.new(k, to_sign.encode(), hashlib.sha256).hexdigest()
        auth = f"AWS4-HMAC-SHA256 Credential={c['key']}/{scope}, SignedHeaders={signed}, Signature={signature}"
        send = {k2: v for k2, v in headers.items() if k2 != "host"}
        send["Authorization"] = auth
        resp = _http("GET", f"https://{host}/?{query}", headers=send)
        root = ET.fromstring(_strip_ns(resp.text or "<x/>"))
        if resp.status_code >= 400:
            code = root.findtext(".//Code") or str(resp.status_code)
            msg = root.findtext(".//Message") or ""
            raise CloudError(f"AWS {code}: {msg}")
        return root

    @classmethod
    def identity(cls, values: Dict[str, Any]) -> str:
        c = cls.creds(values)
        root = cls._aws_get(c, "sts", "us-east-1", "sts.amazonaws.com", {"Action": "GetCallerIdentity", "Version": "2011-06-15"})
        return f"{root.findtext('.//Arn')} (account {root.findtext('.//Account')})"

    @classmethod
    def instances(cls, values: Dict[str, Any]) -> List[Dict[str, Any]]:
        c = cls.creds(values)
        out: List[Dict[str, Any]] = []
        for region in c["regions"]:
            token = None
            while True:
                params = {"Action": "DescribeInstances", "Version": "2016-11-15", "MaxResults": "200"}
                if token:
                    params["NextToken"] = token
                root = cls._aws_get(c, "ec2", region, f"ec2.{region}.amazonaws.com", params)
                for item in root.iter("instancesSet"):
                    for inst in item.findall("item"):
                        iid = inst.findtext("instanceId") or ""
                        name = ""
                        for tag in inst.findall("tagSet/item"):
                            if tag.findtext("key") == "Name":
                                name = tag.findtext("value") or ""
                        public = inst.findtext("ipAddress") or inst.findtext("dnsName") or None
                        out.append(_instance(f"{region}/{iid}", name or iid, inst.findtext("instanceState/name"), public,
                                             inst.findtext("privateIpAddress"), region, {"instance_id": iid, "region": region}))
                token = root.findtext("nextToken")
                if not token:
                    break
        return out

    @classmethod
    def start(cls, values: Dict[str, Any], ref: str) -> None:
        c = cls.creds(values)
        region, _, iid = ref.partition("/")
        cls._aws_get(c, "ec2", region, f"ec2.{region}.amazonaws.com", {"Action": "StartInstances", "Version": "2016-11-15", "InstanceId.1": iid})


# --------------------------------------------------------------------------- GCP
class GCP:
    match = ["instance_name", "zone"]
    BASE = "https://compute.googleapis.com/compute/v1"

    @staticmethod
    def creds(values: Dict[str, Any]) -> Dict[str, Any]:
        _require(values, "service_account_json")
        try:
            key = json.loads(values["service_account_json"])
        except ValueError as exc:
            raise CloudError("The service-account key is not valid JSON") from exc
        if not key.get("client_email") or not key.get("private_key"):
            raise CloudError("The service-account key needs client_email and private_key")
        project = (values.get("project_id") or key.get("project_id") or "").strip()
        if not project:
            raise CloudError("Missing: project_id")
        return {"key": key, "project": project}

    @staticmethod
    def _token(c: Dict[str, Any]) -> str:
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import padding

        key = c["key"]
        token_uri = key.get("token_uri") or "https://oauth2.googleapis.com/token"
        now = int(time.time())

        def b64(data: bytes) -> str:
            return base64.urlsafe_b64encode(data).rstrip(b"=").decode()

        header = b64(json.dumps({"alg": "RS256", "typ": "JWT"}).encode())
        claims = b64(json.dumps({"iss": key["client_email"], "scope": "https://www.googleapis.com/auth/compute",
                                 "aud": token_uri, "iat": now, "exp": now + 3600}).encode())
        pk = serialization.load_pem_private_key(key["private_key"].encode(), password=None)
        sig = pk.sign(f"{header}.{claims}".encode(), padding.PKCS1v15(), hashes.SHA256())
        assertion = f"{header}.{claims}.{b64(sig)}"
        resp = _http("POST", token_uri, data={"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": assertion})
        if resp.status_code >= 400:
            raise CloudError(f"Google rejected the service account: {_json_error(resp)}")
        return resp.json()["access_token"]

    @classmethod
    def _get(cls, c: Dict[str, Any], url: str, token: str) -> Dict[str, Any]:
        resp = _http("GET", url, headers={"Authorization": f"Bearer {token}"})
        if resp.status_code >= 400:
            raise CloudError(f"Google Cloud: {_json_error(resp)}")
        return resp.json()

    @classmethod
    def identity(cls, values: Dict[str, Any]) -> str:
        c = cls.creds(values)
        data = cls._get(c, f"{cls.BASE}/projects/{c['project']}", cls._token(c))
        return f"{c['key']['client_email']} (project {data.get('name') or c['project']})"

    @classmethod
    def instances(cls, values: Dict[str, Any]) -> List[Dict[str, Any]]:
        c = cls.creds(values)
        token = cls._token(c)
        out: List[Dict[str, Any]] = []
        page = None
        while True:
            url = f"{cls.BASE}/projects/{c['project']}/aggregated/instances?maxResults=200" + (f"&pageToken={page}" if page else "")
            data = cls._get(c, url, token)
            for scope, block in (data.get("items") or {}).items():
                zone = scope.split("/")[-1]
                for inst in block.get("instances") or []:
                    nic = (inst.get("networkInterfaces") or [{}])[0]
                    nat = ((nic.get("accessConfigs") or [{}])[0]).get("natIP")
                    out.append(_instance(f"{zone}/{inst['name']}", inst["name"], inst.get("status"), nat, nic.get("networkIP"), zone,
                                         {"instance_name": inst["name"], "zone": zone, "project_id": c["project"]}))
            page = data.get("nextPageToken")
            if not page:
                break
        return out

    @classmethod
    def start(cls, values: Dict[str, Any], ref: str) -> None:
        c = cls.creds(values)
        zone, _, name = ref.partition("/")
        resp = _http("POST", f"{cls.BASE}/projects/{c['project']}/zones/{zone}/instances/{name}/start",
                     headers={"Authorization": f"Bearer {cls._token(c)}"})
        if resp.status_code >= 400:
            raise CloudError(f"Google Cloud: {_json_error(resp)}")


# --------------------------------------------------------------------------- Azure
class Azure:
    match = ["vm_name", "resource_group"]
    ARM = "https://management.azure.com"

    @staticmethod
    def creds(values: Dict[str, Any]) -> Dict[str, Any]:
        _require(values, "tenant_id", "client_id", "client_secret", "subscription_id")
        return {k: str(values[k]).strip() for k in ("tenant_id", "client_id", "client_secret", "subscription_id")}

    @staticmethod
    def _token(c: Dict[str, Any]) -> str:
        resp = _http("POST", f"https://login.microsoftonline.com/{c['tenant_id']}/oauth2/v2.0/token", data={
            "grant_type": "client_credentials", "client_id": c["client_id"], "client_secret": c["client_secret"],
            "scope": "https://management.azure.com/.default"})
        if resp.status_code >= 400:
            raise CloudError(f"Azure rejected the service principal: {_json_error(resp)}")
        return resp.json()["access_token"]

    @classmethod
    def _list(cls, url: str, token: str) -> List[Dict[str, Any]]:
        items: List[Dict[str, Any]] = []
        while url:
            resp = _http("GET", url, headers={"Authorization": f"Bearer {token}"})
            if resp.status_code >= 400:
                raise CloudError(f"Azure: {_json_error(resp)}")
            data = resp.json()
            items.extend(data.get("value") or [])
            url = data.get("nextLink")
        return items

    @classmethod
    def identity(cls, values: Dict[str, Any]) -> str:
        c = cls.creds(values)
        resp = _http("GET", f"{cls.ARM}/subscriptions/{c['subscription_id']}?api-version=2022-12-01",
                     headers={"Authorization": f"Bearer {cls._token(c)}"})
        if resp.status_code >= 400:
            raise CloudError(f"Azure: {_json_error(resp)}")
        return f"{resp.json().get('displayName') or c['subscription_id']} (subscription {c['subscription_id']})"

    @classmethod
    def instances(cls, values: Dict[str, Any]) -> List[Dict[str, Any]]:
        c = cls.creds(values)
        token = cls._token(c)
        sub = f"{cls.ARM}/subscriptions/{c['subscription_id']}/providers"
        vms = cls._list(f"{sub}/Microsoft.Compute/virtualMachines?api-version=2023-09-01", token)
        states: Dict[str, str] = {}
        try:
            for s in cls._list(f"{sub}/Microsoft.Compute/virtualMachines?api-version=2023-09-01&statusOnly=true", token):
                for st in ((s.get("properties") or {}).get("instanceView") or {}).get("statuses") or []:
                    if str(st.get("code", "")).startswith("PowerState/"):
                        states[s["id"].lower()] = st["code"].split("/", 1)[1]
        except CloudError:
            pass
        nics = {n["id"].lower(): n for n in cls._list(f"{sub}/Microsoft.Network/networkInterfaces?api-version=2023-09-01", token)}
        ips = {p["id"].lower(): p for p in cls._list(f"{sub}/Microsoft.Network/publicIPAddresses?api-version=2023-09-01", token)}
        out = []
        for vm in vms:
            props = vm.get("properties") or {}
            rg = vm["id"].split("/resourceGroups/")[1].split("/")[0] if "/resourceGroups/" in vm["id"] else ""
            public = private = None
            for ref in (props.get("networkProfile") or {}).get("networkInterfaces") or []:
                nic = nics.get(ref.get("id", "").lower()) or {}
                for ipc in (nic.get("properties") or {}).get("ipConfigurations") or []:
                    ipp = ipc.get("properties") or {}
                    private = private or ipp.get("privateIPAddress")
                    pid = ((ipp.get("publicIPAddress") or {}).get("id") or "").lower()
                    public = public or ((ips.get(pid) or {}).get("properties") or {}).get("ipAddress")
            user = ((props.get("osProfile") or {}).get("adminUsername"))
            cfg = {"vm_name": vm["name"], "resource_group": rg}
            if user:
                cfg["username"] = user
            out.append(_instance(vm["id"], vm["name"], states.get(vm["id"].lower(), "unknown"), public, private, vm.get("location"), cfg))
        return out

    @classmethod
    def start(cls, values: Dict[str, Any], ref: str) -> None:
        c = cls.creds(values)
        resp = _http("POST", f"{cls.ARM}{ref}/start?api-version=2023-09-01", headers={"Authorization": f"Bearer {cls._token(c)}"})
        if resp.status_code >= 400:
            raise CloudError(f"Azure: {_json_error(resp)}")


# --------------------------------------------------------------------------- DigitalOcean
class DigitalOcean:
    match = ["droplet_id"]
    API = "https://api.digitalocean.com/v2"

    @staticmethod
    def creds(values: Dict[str, Any]) -> Dict[str, Any]:
        _require(values, "token")
        return {"token": str(values["token"]).strip()}

    @classmethod
    def _get(cls, c: Dict[str, Any], url: str) -> Dict[str, Any]:
        resp = _http("GET", url, headers={"Authorization": f"Bearer {c['token']}"})
        if resp.status_code >= 400:
            raise CloudError(f"DigitalOcean: {_json_error(resp)}")
        return resp.json()

    @classmethod
    def identity(cls, values: Dict[str, Any]) -> str:
        c = cls.creds(values)
        return (cls._get(c, f"{cls.API}/account").get("account") or {}).get("email") or "DigitalOcean account"

    @classmethod
    def instances(cls, values: Dict[str, Any]) -> List[Dict[str, Any]]:
        c = cls.creds(values)
        url: Optional[str] = f"{cls.API}/droplets?per_page=200"
        out = []
        while url:
            data = cls._get(c, url)
            for d in data.get("droplets") or []:
                v4 = (d.get("networks") or {}).get("v4") or []
                public = next((n["ip_address"] for n in v4 if n.get("type") == "public"), None)
                private = next((n["ip_address"] for n in v4 if n.get("type") == "private"), None)
                out.append(_instance(str(d["id"]), d.get("name") or str(d["id"]), d.get("status"), public, private,
                                     (d.get("region") or {}).get("slug"), {"droplet_id": str(d["id"])}))
            url = (((data.get("links") or {}).get("pages") or {}).get("next"))
        return out

    @classmethod
    def start(cls, values: Dict[str, Any], ref: str) -> None:
        c = cls.creds(values)
        resp = _http("POST", f"{cls.API}/droplets/{ref}/actions", headers={"Authorization": f"Bearer {c['token']}"}, json={"type": "power_on"})
        if resp.status_code >= 400:
            raise CloudError(f"DigitalOcean: {_json_error(resp)}")


ADAPTERS: Dict[str, Any] = {"aws_ec2": AWS, "gcp_compute": GCP, "azure_vm": Azure, "digitalocean": DigitalOcean}
