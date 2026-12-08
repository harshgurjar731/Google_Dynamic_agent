"""The catalog of every kind of remote server a user can add: the fields each needs,
the purposes it serves, workflow post-deploy actions and one-click console command
presets. The frontend renders its add/edit form from ``catalog()``.

All cloud VM providers are SSH underneath; they differ only in defaults, provider
identifier fields, hints and the account block. Adding a provider is one entry in
``PROVIDERS`` (plus a transport in checks and deployers if it is neither HTTP nor SSH).
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

PURPOSES: Dict[str, Dict[str, str]] = {
    "tool": {"label": "Tool deployment", "description": "Receives dynamic tool source code, such as a remote MCP server's /submit-code endpoint."},
    "workflow": {"label": "Workflow deployment", "description": "Receives a workflow package, unpacks it and optionally starts its worker."},
}

WORKFLOW_ACTIONS: List[Dict[str, str]] = [
    {"id": "full", "label": "Complete: upload, start the worker & wait until it polls"},
    {"id": "upload_only", "label": "Upload & extract only"},
    {"id": "bootstrap", "label": "Upload, extract & create the agents (no worker)"},
    {"id": "bootstrap_compose", "label": "Upload & start the worker (don't wait)"},
    {"id": "custom", "label": "Upload, then run a custom command"},
]

_DC = 'if docker compose version >/dev/null 2>&1; then DC="docker compose"; else DC="docker-compose"; fi; '

BOOTSTRAP_COMMAND = _DC + "$DC -f docker-compose.deploy.yml build backend && $DC -f docker-compose.deploy.yml run --rm backend python bootstrap_deploy.py"

COMMAND_PRESETS: List[Dict[str, Any]] = [
    {"id": "worker_status", "label": "Worker status", "scope": "workflow", "command": _DC + "$DC -f docker-compose.deploy.yml ps"},
    {"id": "start_worker", "label": "Start / rebuild worker", "scope": "workflow",
     "command": _DC + "$DC -f docker-compose.deploy.yml up -d --build backend && $DC -f docker-compose.deploy.yml ps"},
    {"id": "restart_worker", "label": "Restart worker", "scope": "workflow", "command": _DC + "$DC -f docker-compose.deploy.yml restart backend"},
    {"id": "stop_worker", "label": "Stop worker", "scope": "workflow", "command": _DC + "$DC -f docker-compose.deploy.yml stop backend"},
    {"id": "worker_logs", "label": "Worker logs (last 200 lines)", "scope": "workflow", "command": _DC + "$DC -f docker-compose.deploy.yml logs --tail 200 backend"},
    {"id": "follow_logs", "label": "Follow worker logs", "scope": "workflow", "long_running": True,
     "command": _DC + "$DC -f docker-compose.deploy.yml logs -f --tail 50 backend"},
    {"id": "bootstrap", "label": "Re-run bootstrap (agents, connectors, knowledge)", "scope": "workflow", "command": BOOTSTRAP_COMMAND},
    {"id": "env_keys", "label": "List .env keys (names only)", "scope": "workflow", "command": "grep -oE '^[A-Za-z_][A-Za-z0-9_]*=' .env | sed 's/=$//'"},
    {"id": "host_info", "label": "Host info", "scope": "server",
     "command": "uname -a; echo; uptime; echo; df -h; echo; free -h 2>/dev/null || true; echo; docker ps 2>/dev/null || echo 'docker not available'"},
    {"id": "list_deployments", "label": "List deployments", "scope": "server", "command": "ls -la"},
]


def _f(key: str, label: str, type_: str = "text", required: bool = False, secret: bool = False, default: Any = None,
       placeholder: Optional[str] = None, help_: Optional[str] = None, options: Optional[List[Dict[str, str]]] = None,
       show_if: Optional[Dict[str, Any]] = None, group: str = "connection") -> Dict[str, Any]:
    field: Dict[str, Any] = {"key": key, "label": label, "type": type_, "required": required, "secret": secret, "group": group}
    if default is not None:
        field["default"] = default
    if placeholder is not None:
        field["placeholder"] = placeholder
    if help_ is not None:
        field["help"] = help_
    if options is not None:
        field["options"] = options
    if show_if is not None:
        field["show_if"] = show_if
    return field


def _ssh_deploy_fields() -> List[Dict[str, Any]]:
    return [
        _f("deploy_path", "Deploy path", default="~/workflow-deployments", group="deployment",
           help_="Folder on the server; each workflow is unpacked into <deploy path>/<workflow name>."),
        _f("post_deploy_command", "Default custom command", "textarea", group="deployment",
           help_="Run from the workflow's folder by the 'custom' action."),
        _f("env_vars", "Environment overrides", "textarea", secret=True, group="deployment",
           placeholder="KEY=VALUE", help_="KEY=VALUE per line, merged into the package's .env on every deploy."),
    ]


def _ssh_fields(username_default: Optional[str] = "ubuntu", host_help: Optional[str] = None, extra: Optional[List[Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    fields = [
        _f("host", "Host", required=True, placeholder="203.0.113.10", help_=host_help or "Public IP address or DNS name."),
        _f("port", "SSH port", "number", default=22),
        _f("username", "Username", required=True, default=username_default),
        _f("auth_method", "Authentication", "select", default="private_key",
           options=[{"value": "private_key", "label": "Private key"}, {"value": "password", "label": "Password"}]),
        _f("private_key", "Private key", "textarea", secret=True, show_if={"auth_method": "private_key"},
           placeholder="-----BEGIN OPENSSH PRIVATE KEY-----", help_="Paste the whole key file."),
        _f("passphrase", "Key passphrase", "password", secret=True, show_if={"auth_method": "private_key"}),
        _f("password", "Password", "password", secret=True, show_if={"auth_method": "password"}),
    ]
    fields += list(extra or [])
    fields += _ssh_deploy_fields()
    return fields


_HTTP_AUTH_FIELDS: List[Dict[str, Any]] = [
    _f("auth_type", "Authentication", "select", default="none",
       options=[{"value": "none", "label": "None"}, {"value": "bearer", "label": "Bearer token"},
                {"value": "header", "label": "API key header"}, {"value": "basic", "label": "Basic auth"}]),
    _f("auth_token", "Token / API key", "password", secret=True, show_if={"auth_type": ["bearer", "header"]}),
    _f("auth_header", "Header name", default="X-API-Key", show_if={"auth_type": "header"}),
    _f("basic_username", "Username", show_if={"auth_type": "basic"}),
    _f("basic_password", "Password", "password", secret=True, show_if={"auth_type": "basic"}),
    _f("verify_tls", "Verify TLS certificate", "select", default="true",
       options=[{"value": "true", "label": "Yes"}, {"value": "false", "label": "No (self-signed)"}]),
]


def _cloud_account(label: str, console_url: str, match: List[str], description: str, fields: List[Dict[str, Any]]) -> Dict[str, Any]:
    return {"kind": "api", "label": label, "console_url": console_url, "match": match, "description": description, "fields": fields}


PROVIDERS: List[Dict[str, Any]] = [
    {
        "id": "mcp_code_endpoint", "label": "MCP code endpoint (HTTP)", "transport": "http", "purposes": ["tool"],
        "description": "A remote MCP server that accepts dynamic tool code (POST /submit-code).",
        "fields": [
            _f("url", "Endpoint URL", required=True, placeholder="https://mcp.example.com/submit-code"),
            _f("health_path", "Health path", default="/health"),
            *_HTTP_AUTH_FIELDS,
        ],
        "hints": [],
    },
    {
        "id": "ssh", "label": "Linux VM / bare metal (SSH)", "transport": "ssh", "purposes": ["workflow"],
        "description": "Any Linux host with Docker, reached over SSH.",
        "fields": _ssh_fields("ubuntu"),
        "hints": ["The host needs Docker with the compose plugin.", "The first connection pins the server's host key."],
    },
    {
        "id": "aws_ec2", "label": "AWS EC2 instance", "transport": "ssh", "purposes": ["workflow"],
        "description": "An EC2 instance reached over SSH.",
        "fields": _ssh_fields("ubuntu", "The instance's public IPv4 address or DNS name.", [
            _f("region", "Region", group="provider", placeholder="us-east-1"),
            _f("instance_id", "Instance ID", group="provider", placeholder="i-0123456789abcdef0"),
        ]),
        "account": _cloud_account("AWS account", "https://console.aws.amazon.com/ec2/", ["instance_id"],
                                  "Optional: lets the platform look up the instance and its state.", [
                                      _f("access_key_id", "Access key ID", required=True),
                                      _f("secret_access_key", "Secret access key", "password", required=True, secret=True),
                                      _f("session_token", "Session token", "password", secret=True),
                                      _f("regions", "Regions", default="us-east-1", help_="Comma-separated."),
                                  ]),
        "hints": ["The user is usually ubuntu, ec2-user or admin, depending on the image.", "Use the .pem key file you downloaded when you created the instance."],
    },
    {
        "id": "gcp_compute", "label": "Google Compute Engine VM", "transport": "ssh", "purposes": ["workflow"],
        "description": "A Compute Engine VM reached over SSH.",
        "fields": _ssh_fields(None, "The VM's external IP address.", [
            _f("project_id", "Project ID", group="provider"),
            _f("zone", "Zone", group="provider", placeholder="europe-west2-b"),
            _f("instance_name", "Instance name", group="provider"),
        ]),
        "account": _cloud_account("Google Cloud service account", "https://console.cloud.google.com/compute/instances", ["instance_name", "zone"],
                                  "Optional: lets the platform look up the VM and its state.", [
                                      _f("service_account_json", "Service-account key (JSON)", "textarea", required=True, secret=True),
                                      _f("project_id", "Project ID"),
                                  ]),
        "hints": ["Add your public key to the VM's SSH keys metadata, then use your own user name."],
    },
    {
        "id": "azure_vm", "label": "Azure virtual machine", "transport": "ssh", "purposes": ["workflow"],
        "description": "An Azure VM reached over SSH.",
        "fields": _ssh_fields("azureuser", "The VM's public IP address.", [
            _f("resource_group", "Resource group", group="provider"),
            _f("vm_name", "VM name", group="provider"),
        ]),
        "account": _cloud_account("Azure service principal", "https://portal.azure.com/", ["vm_name"],
                                  "Optional: lets the platform look up the VM and its state.", [
                                      _f("tenant_id", "Tenant ID", required=True),
                                      _f("client_id", "Client ID", required=True),
                                      _f("client_secret", "Client secret", "password", required=True, secret=True),
                                      _f("subscription_id", "Subscription ID", required=True),
                                  ]),
        "hints": [],
    },
    {
        "id": "digitalocean", "label": "DigitalOcean droplet", "transport": "ssh", "purposes": ["workflow"],
        "description": "A droplet reached over SSH.",
        "fields": _ssh_fields("root", "The droplet's public IPv4 address.", [_f("droplet_id", "Droplet ID", group="provider")]),
        "account": _cloud_account("DigitalOcean API token", "https://cloud.digitalocean.com/", ["droplet_id"],
                                  "Optional: lets the platform look up the droplet and its state.", [
                                      _f("token", "API token", "password", required=True, secret=True),
                                  ]),
        "hints": [],
    },
    {
        "id": "brev", "label": "NVIDIA Brev instance", "transport": "ssh", "purposes": ["workflow"], "provisioned": True,
        "description": "A Brev GPU/CPU instance, provisioned through the Brev CLI on the backend host.",
        "account": {"kind": "cli", "label": "Brev login", "console_url": "https://brev.nvidia.com/", "match": [],
                    "description": "The Brev CLI login used to create and reach instances.",
                    "fields": [_f("token", "Brev token", "password", required=True, secret=True), _f("org", "Organisation")]},
        "fields": [
            _f("instance_name", "Instance name", required=True, group="provider"),
            _f("brev_token", "Brev token", "password", secret=True, group="provider", help_="Only needed when no Brev login is saved."),
            _f("public_host", "Public host", group="connection"),
            _f("public_port", "Public port", "number", group="connection"),
            _f("host", "SSH host", group="connection"),
            _f("port", "SSH port", "number", default=22, group="connection"),
            _f("username", "Username", default="ubuntu", group="connection"),
            _f("private_key", "Private key", "textarea", secret=True, group="connection"),
            _f("brev_env", "Brev environment id", group="provider"),
            _f("brev_port_id", "Brev port id", group="provider"),
            _f("brev_linux_user", "Brev Linux user", group="provider"),
            *_ssh_deploy_fields(),
        ],
        "hints": ["The Brev CLI must be installed on the backend host (inside WSL on Windows).",
                  "After a restart of the instance, use Re-provision to refresh its connection."],
    },
    {
        "id": "http_deploy", "label": "HTTP deployment endpoint", "transport": "http", "purposes": ["workflow"],
        "description": "An HTTP endpoint that receives the package as multipart file, workflow_name, manifest and env.",
        "fields": [
            _f("url", "Deploy URL", required=True, placeholder="https://deploy.example.com/workflows"),
            _f("health_path", "Health path", default="/health"),
            *_HTTP_AUTH_FIELDS,
            _f("env_vars", "Environment overrides", "textarea", secret=True, group="deployment", placeholder="KEY=VALUE",
               help_="KEY=VALUE per line, sent as env with every deploy."),
        ],
        "hints": [],
    },
]

PROVIDERS_BY_ID: Dict[str, Dict[str, Any]] = {p["id"]: p for p in PROVIDERS}


def catalog() -> Dict[str, Any]:
    return {"purposes": PURPOSES, "providers": PROVIDERS, "workflow_actions": WORKFLOW_ACTIONS, "command_presets": COMMAND_PRESETS}


def get_provider(provider_id: Optional[str]) -> Optional[Dict[str, Any]]:
    return PROVIDERS_BY_ID.get(provider_id or "")


def secret_keys(provider_id: Optional[str]) -> List[str]:
    p = get_provider(provider_id)
    return [f["key"] for f in (p or {}).get("fields", []) if f.get("secret")]
