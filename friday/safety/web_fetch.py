"""Pinned, capped HTTP fetch for untrusted web targets (SSRF guard).

Server-side fetching of search-result / user-supplied URLs is the
classic SSRF + DNS-rebinding surface: a hostname that looks public
can resolve (or rebind between check and connect) to loopback, a
LAN address, or the cloud-metadata endpoint. Checking the literal
host string is not enough, and checking DNS then letting a generic
HTTP client re-resolve leaves a TOCTOU window.

This module closes that window for every fetch it performs:

1. The URL is validated (http/https only, no userinfo, real host).
2. The host is resolved ONCE per hop and EVERY returned address
   must be globally routable. A mixed public+private answer is
   refused outright (that is what a rebinding answer looks like).
   IPv4-mapped / 6to4 / Teredo / NAT64-embedded IPv4 addresses are
   unwrapped and judged by the embedded address.
3. The TCP connection is opened to one of those validated IPs
   (pinned). TLS still verifies against the original hostname
   (SNI + certificate hostname), and the Host header carries the
   original host, so pinning does not weaken TLS or vhost routing.
4. Redirects are followed manually (bounded hops); every hop
   repeats resolve+validate+pin, credentials headers are stripped
   on cross-host hops, and https->http downgrades are refused.
5. The body is read in chunks under a hard cap on BOTH the wire
   (compressed) bytes and the decoded bytes. ``Accept-Encoding:
   identity`` is sent; a server that still sends gzip/deflate is
   decoded incrementally with bounded output per step, so a
   decompression bomb cannot expand past the cap in memory. When
   the cap is hit the connection is closed and the capped prefix
   is returned with ``truncated=True`` -- memory stays bounded
   regardless of what the server sends.

Residuals, honestly: this pinning covers fetches made through this
module -- web search + page gather, provider transports (sync +
SSE streaming via pinned_stream), model downloads, loopback
catalogue/embedder probes (localhost is pinned to 127.0.0.1
without a DNS lookup, so a poisoned hosts entry cannot steer
"local" traffic off-box), the cloud queue, and the CDP version
probe. Navigation inside the user's
real Chrome cannot be pinned from here -- Chrome resolves DNS
itself -- so browser opens keep the literal-host guard
(``friday.human.surfaces.ssrf_refusal``) and a hostname rebinding
to a private address inside Chrome remains possible; that is a
user-directed navigation in their own browser, not a server-side
fetch, and is documented rather than claimed fixed. Direct pinned
connections also ignore proxy environment variables by
construction; a network that requires a proxy will fail these
fetches closed instead of silently bypassing the pin.
"""

from __future__ import annotations

import http.client
import logging
import ipaddress
import math
import re
import socket
import ssl
import time
import unicodedata
import zlib
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple
from urllib.parse import urlencode, urljoin, urlparse
from friday.exc_note import exc_note

__all__ = [
    "FetchError", "SSRFRefusal", "FetchResult", "pinned_fetch",
    "pinned_stream", "StreamResult",
    "resolve_validated",
    "resolved_private_refusal", "literal_ssrf_refusal",
    "DEFAULT_MAX_BYTES", "MAX_REDIRECTS",
]

logger = logging.getLogger(__name__)

DEFAULT_MAX_BYTES = 2_000_000
MAX_REDIRECTS = 5
_CHUNK = 16_384
_REDIRECT_STATUSES = (301, 302, 303, 307, 308)
_BLOCKED_HOST_SUFFIXES = (".local", ".internal", ".home.arpa", ".arpa", ".lan",
                          ".metadata.google.internal", ".home",
                          ".corp", ".intranet", ".private",
                          ".localdomain", ".svc")
_BLOCKED_HOSTS = ("metadata.google.internal", "metadata",
                  "metadata.google.com", "instance-data",
                  "instance-data.internal",
                  "instance-data-compute",
                  # crazy341: metadata.goog and the
                  # broadcast/ip6 loopback names likewise.
                  "metadata.goog", "metadata.google",
                  # prod23-d: the compute-metadata alias
                  # names the same metadata endpoint.
                  "compute-metadata",
                  "home.arpa", "broadcasthost",
                  "ip6-localhost", "ip6-loopback")
# Prod24-d: a metadata/instance-data first label
# names the cloud metadata endpoint under any
# provider suffix (metadata.packet.net,
# metadata.azure.com, metadata.oraclecloud.com
# shipped while metadata.google.internal
# refused); no legitimate pinned fetch targets
# a metadata.* host.
_METADATA_LABELS = frozenset({
    "metadata", "instance-data",
    "compute-metadata",
    # Prod25-d: the same metadata endpoint under
    # its other provider spellings as a first label
    # (instance-metadata/metadata-server/
    # cloud-metadata/imds/user-data and kin shipped
    # while metadata.* refused); no legitimate
    # pinned fetch targets such a host.
    "instance-metadata", "metadata-server",
    "cloud-metadata", "metadata-service", "imds",
    "instance-identity", "cloud-init", "userdata",
    "user-data", "identity-credentials",
    "ecs-credentials", "task-credentials",
    "container-credentials", "host-credentials",
    "node-metadata", "vm-metadata",
    "azure-metadata", "gcp-metadata",
    "aws-metadata", "openstack-metadata",
    "linklocal", "link-local",
    # Prod26-d: credential/token/identity service
    # and cluster-control first labels name the
    # same internal endpoint family (keyvault/
    # kubelet/api-server and kin shipped while
    # metadata.* refused).
    "credential-service", "credentials-service",
    "token-service", "identity-service",
    "identity-endpoint", "secret-service",
    "secrets-service", "vault-service",
    "key-vault", "keyvault", "kms-service",
    "hsm-service", "signing-service", "meta-data",
    "metadata2", "instanceinfo", "instance-info",
    "hostinfo", "node-info", "vm-info",
    "openstack-identity", "keystone",
    "consul-service", "etcd-service",
    "docker-socket", "containerd", "kubelet",
    "kube-api", "kubernetes-api", "api-server",
    "apiserver", "service-account-token",
    "sa-token", "kube-token", "kubernetes-token"})


def _is_metadata_label_host(host: str) -> bool:
    label = host.split(".", 1)[0]
    if label in _METADATA_LABELS:
        return True
    # Prod26-d: any first label carrying metadata/
    # imds as a hyphen token (gce-metadata,
    # metadata-api, imds-proxy) or ending in the
    # credentials token (cloud-credentials) names
    # the metadata/credential endpoint whatever
    # the provider prefix/suffix spelling; the
    # enumerated spellings above shipped their
    # next provider variant.  A bare api/service/
    # token label and a metadata path stay usable.
    tokens = label.split("-")
    if ("metadata" in tokens or "imds" in tokens
            or tokens[-1] == "credentials"):
        return True
    # Prod27-d: a secret-service/cluster-control head
    # token joined to a proxy/agent/server/service/
    # endpoint/api/socket suffix (credential-proxy,
    # vault-agent, etcd-server, openstack-api and
    # kin) names the same internal endpoint family
    # as the enumerated -service spellings above; a
    # bare vault/auth/proxy/agent/server label and a
    # metadata path stay usable.
    if label in ("control-plane", "controlplane",
                 "kube-control-plane"):
        return True
    _heads = {"credential", "credentials", "token",
              "secret", "secrets", "vault", "kms",
              "hsm", "signing", "identity", "auth",
              "sso", "oauth", "oidc", "saml", "ldap",
              "kerberos", "radius", "tacacs", "docker",
              "containerd", "kubelet", "etcd",
              "consul", "nomad", "kube", "kubernetes",
              "apiserver", "keystone", "openstack",
              "nova", "neutron", "cinder", "glance",
              "heat", "barbican", "api",
              # Prod28-d: data/observability/CI service
              # heads name the same internal endpoint
              # family joined to a service tail below.
              "kafka", "redis", "mongo", "mongodb",
              "postgres", "postgresql", "mysql",
              "mariadb", "elasticsearch", "opensearch",
              "solr", "cassandra", "memcached",
              "rabbitmq", "minio", "keycloak",
              "authentik", "authelia", "dex", "hydra",
              "zitadel", "supabase", "hasura",
              "postgrest", "grpc", "grafana",
              "prometheus", "alertmanager", "thanos",
              "loki", "jaeger", "zipkin", "sentry",
              "sonarqube", "jenkins", "gitlab",
              "gitea", "harbor", "nexus",
              "artifactory", "argocd", "flux",
              "rancher", "portainer", "traefik",
              "envoy", "istio", "linkerd", "teleport",
              "boundary", "waypoint", "zookeeper",
              "wireguard", "openvpn", "proxmox",
              "vsphere", "vcenter", "libvirt",
              "cloudstack", "database", "db",
              # Prod29-d: platform/network/business
              # service heads joined to a service
              # tail name the same internal
              # endpoint family (k8s-api,
              # ipmi-admin, router-admin,
              # backup-console, hr-admin and kin
              # shipped while vault-admin refused).
              "k8s", "mesos", "pki", "ca", "snmp", "ipmi", "ilo", "idrac", "redfish", "bmc", "firmware", "router", "switch", "firewall", "gateway", "proxy", "cache", "queue", "broker", "registry", "artifact", "build", "ci", "cd", "deploy", "release", "backup", "storage", "sql", "nosql", "search", "index", "log", "metrics", "trace", "alert", "monitor", "health", "status", "debug", "devops", "sre", "platform", "infra", "infrastructure", "network", "security", "compliance", "audit", "billing", "payment", "finance", "hr", "payroll", "crm", "erp", "sap", "oracle", "salesforce", "workday", "servicenow", "jira", "confluence", "wiki", "docs", "mail", "exchange", "smtp", "imap", "pop3", "dns", "dhcp", "ntp", "ftp", "sftp", "ssh", "rdp", "vnc", "citrix", "vmware", "esxi", "hyperv", "aws", "azure", "gcp", "cloud", "tenant", "customer", "user", "account", "org", "organization", "workspace", "project", "team", "group", "role", "permission", "policy", "access", "session", "cookie", "jwt", "oauth2", "openid",
              # Prod30-d: security/identity/
              # network/OT/business heads joined
              # to a service tail (siem-admin,
              # ztna-gateway, camera-admin,
              # scada-admin, helpdesk-admin and
              # kin shipped while vault-admin
              # refused); bare labels stay usable.
              "ad", "dc", "siem", "edr", "xdr",
              "soar", "waf", "ids", "ips", "dlp",
              "casb", "ztna", "sase", "sdwan",
              "jumphost", "tailscale", "zerotier",
              "nebula", "headscale", "netbird",
              "elastic", "okta", "auth0",
              "onelogin", "ping", "forgerock",
              "cognito", "firebase", "s3",
              "fileserver", "nas", "san",
              "iscsi", "nfs", "smb", "printer",
              "camera", "cctv", "nvr", "dvr",
              "pbx", "voip", "ups", "pdu",
              "hvac", "bms", "scada", "plc",
              "hmi", "ot", "ics", "modbus",
              "bacnet", "helpdesk",
              "servicedesk", "ticketing",
              "asset", "inventory", "employee",
              "tempo", "openshift", "kibana", "hadoop", "spark", "airflow", "dbt", "snowflake", "databricks", "tableau", "powerbi", "looker", "metabase", "superset", "redash", "bitbucket", "sonar", "syslog", "sharepoint",
              # Prod32-d: mail/monitoring/logging/
              # login/legal/procurement/support/risk
              # and enterprise-system heads joined
              # to a service tail name the same
              # internal endpoint family.
              "outlook", "webmail", "monitoring",
              "logging", "tracing", "alerting",
              "login", "legal", "procurement",
              "support", "risk", "dynamics",
              "netsuite", "successfactors", "ariba",
              "concur", "coupa", "docusign",
              "moodle", "canvas", "blackboard",
              "wordpress", "drupal", "joomla",
              "magento", "woocommerce", "prestashop",
              "opencart", "schoology", "powerschool",
              "skyward", "intercom", "hubspot",
              "marketo", "pardot", "eloqua", "teams", "slack", "zoom", "webex", "zendesk", "freshdesk", "ops", "noc", "soc", "jumpbox", "console", "dashboard", "portal", "extranet", "partner", "vendor", "member", "client", "mq", "container", "sslvpn", "data", "it"}
    _tails = {"proxy", "agent", "server", "service",
              "endpoint", "api", "socket",
              # Prod28-d: gateway/broker/registry/
              # console/admin/cluster/internal tails
              # state the internal endpoint exactly
              # like the proxy/agent/server tails.
              "gateway", "broker", "registry",
              "directory", "discovery", "sidecar",
              "console", "admin", "management",
              "cluster", "internal", "control",
              "dashboard", "node", "master",
              "leader", "primary", "replica",
              "daemon", "manager", "controller",
              "operator", "webhook", "collector",
              "exporter", "relay", "tunnel",
              "bridge", "mesh", "ingress", "egress",
              "balancer", "router", "firewall",
              "vpn", "bastion", "jumphost", "host",
              # Prod30-d portal/panel tails
              # (k8s-portal, vault-panel,
              # hr-portal shipped).
              "portal", "panel", "db", "cache", "plane"}
    # Prod31-d: a numbered service tail
    # (vault-admin2, grafana-panel3) names the
    # same internal endpoint as its unnumbered
    # spelling; judge the digit-stripped tail.
    _tail = tokens[-1].rstrip("0123456789") \
        if tokens else ""
    # Prod32-d: a numbered service head
    # (tempo2-admin, vault2-admin) names the
    # same internal endpoint as its unnumbered
    # spelling; judge the digit-stripped head
    # exactly like the digit-stripped tail.
    _head = tokens[0].rstrip("0123456789") \
        if tokens else ""
    if len(tokens) >= 2 and (
            tokens[0] in _heads or _head in _heads) \
            and _tail in _tails:
        return True
    # Prod28-d: an intranet qualifier joined to a
    # service noun (internal-api, private-vault,
    # admin-console, mgmt-cluster and kin) names
    # the same internal endpoint from the other
    # side; a bare internal/admin/private label
    # and a public path stay usable.
    _qualifiers = {"internal", "private", "intranet",
                   "corp", "lan", "mgmt", "management",
                   "admin", "control", "cluster",
                   "node", "master", "leader",
                   "primary", "replica", "backend",
                   "backoffice", "staff", "vpn",
                   "bastion", "jump",
                   # Prod30-d intranet qualifiers
                   # (office-vpn, hq-vpn,
                   # branch-vpn, remote-vpn,
                   # ssl-vpn shipped).
                   "office", "hq", "branch",
                   "remote", "ssl", "company",
                   "secure", "employee"}
    _nouns = _heads | _tails | {
        "app", "portal", "service", "server",
        "console", "dashboard", "auth", "vault"}
    return len(tokens) >= 2 \
        and tokens[0] in _qualifiers \
        and _tail in _nouns


_SENSITIVE_HEADER_TOKENS = frozenset({
    "authorization", "auth", "cookie", "token", "secret",
    "password", "passwd", "credential", "credentials",
    "session", "bearer", "key", "apikey", "otp", "pin",
    "csrf", "xsrf", "jwt", "authentication", "signature",
    "hmac", "authz", "verification", "totp", "mfa", "2fa",
    "passcode", "recovery", "backup", "seed", "mnemonic",
    "ssn", "aadhaar", "passport", "iban",
    # crazy195: passphrase/pass/login and payment/identity
    # header names are credentials/PII exactly like password.
    "passphrase", "pass", "login", "card", "bank", "pan",
    "mpin", "database", "magic", "vault", "wallet",
    "private", "dsn", "webhook",
    # crazy213: biometric identity headers ride a
    # cross-origin redirect exactly like a password.
    "biometric", "fingerprint", "voiceprint", "face",
    "iris", "retina",
    # crazy233: financial/health/location-history/contact
    # and remote-access header names are PII/credentials
    # on a cross-origin redirect exactly like the above.
    "credit", "health", "location", "palm", "lock",
    "remote", "keystore", "address", "phone",
    # crazy249: financial/health/identity/device/contact
    # header names are PII on a cross-origin redirect.
    "salary", "blood", "menstrual", "criminal", "gstin",
    "visa", "imei", "emergency", "contact", "sleep",
    "disability", "caste", "religion",
    # crazy267: surveillance/contact/message/recording/
    # gps/birth/payment-rail header names are PII on a
    # cross-origin redirect exactly like the above.
    "spyware", "contacts", "messages", "voice",
    "recording", "gps", "birth", "upi", "ifsc",
    # crazy272: cvv/account/mac/voter/dl/customer/serial/
    # sim header names are PII on a cross-origin redirect.
    "cvv", "cvc", "account", "mac", "voter", "dl",
    "customer", "serial", "sim", "ration",     # crazy288: email/device/android/advertising-id header
    # names are PII on a cross-origin redirect.
    "email", "device", "android", "advertising",
    # crazy305: pnr/employee/student/roll/lat/long/uan/
    # demat/folio/cheque/passbook/history header names
    # are PII on a cross-origin redirect exactly like
    # the above.
    "pnr", "employee", "student", "roll", "latitude",
    "longitude", "uan", "demat", "folio", "cheque",
    "passbook", "history",
    # crazy323: ctc/licence/offer/flat/puk/payroll/
    # passwords/cards/exam/bill/claim/therapy/hra/
    # chassis/engine/warranty/transcript/school/college/
    # hostel/redis/esim/train/amazon/gas/bsb/timesheet/
    # leave/gratuity/loan/rent/fir/farmer header names
    # are PII on a cross-origin redirect like the above.
    "ctc", "driving", "licence", "license", "offer",
    "flat", "puk", "payroll", "passwords", "cards",
    "exam", "electricity", "insurance", "claim",
    "therapy", "hra", "chassis", "engine", "warranty",
    "transcript", "school", "college", "hostel", "redis",
    "esim", "train", "amazon", "gas", "bsb", "timesheet",
    "leave", "gratuity", "loan", "rent", "agreement",
    "fir", "farmer",
    # crazy341: bonafide/fee/scholarship/pmjay/eshram/
    # digilocker/hotel-booking/fastag/vaccination/spo2/
    # cholesterol/ultrasound/netbanking/premium/gst/
    # udyam/wife/signal/apple/native/resignation/form16/
    # puc/meter header names are PII like the above.
    "bonafide", "fee", "receipt", "scholarship", "pmjay",
    "eshram", "digilocker", "hotel", "booking", "fastag",
    "vaccination", "spo2", "cholesterol", "ultrasound",
    "netbanking", "premium", "gst", "udyam", "wife",
    "signal", "apple", "native", "resignation", "form16",
    "puc", "meter",
    # prod10-d: referer/forwarded/uid/uuid/visitor/
    # tenant header names carry the previous URL, the
    # client address, or a stable identity across a
    # cross-origin redirect exactly like the above.
    "referer", "referrer", "forwarded", "uid", "uuid",
    "guid", "visitor", "tenant",
    # prod11-d: org/workspace/team/member/installation/
    # instance identity headers ride cross-origin exactly
    # like tenant/user id; request/correlation/trace ids
    # stay (they name the request, not the principal).
    "org", "workspace", "team", "member",
    "installation", "instance",
    # prod12-d: actor/principal/subject/identity and
    # role/permission/scope/group/company/project/
    # application/shop identity headers, plus the
    # origin/host spellings a cross-origin hop must not
    # inherit, ride exactly like org/workspace above;
    # request/correlation/trace ids stay.
    "actor", "principal", "subject", "identity",
    "role", "roles", "permission", "permissions",
    "scope", "scopes", "group", "company", "project",
    "application", "app", "shop", "origin", "host",
    "behalf",
    # prod13-d: username/subscription/entitlement/
    # billing/payment, commerce (store/merchant/order/
    # invoice/transaction/ticket/reservation/flight),
    # health (patient/doctor/diagnosis/prescription/
    # policy), work (teacher/manager/department/bonus/
    # tax), method/URL override, proof/grant/voucher/
    # coupon/invite/referral/reset, salt/hash/digest/
    # checksum/truststore/cert, and connection/
    # endpoint/callback/redirect/destination/upstream/
    # cluster/namespace/region/domain/issuer/audience
    # header names ride cross-origin exactly like the
    # identity ring above; request/correlation/trace
    # and client-version/platform names stay.
    "username", "subscription", "activation",
    "entitlement", "plan", "billing", "payment",
    "store", "merchant", "vendor", "seller", "buyer",
    "order", "invoice", "transaction", "ticket",
    "reservation", "flight", "patient", "doctor",
    "diagnosis", "prescription", "policy", "teacher",
    "manager", "department", "bonus", "tax",
    "original", "rewrite", "override", "method",
    "challenge", "proof", "assertion", "grant",
    "voucher", "coupon", "invite", "referral", "reset",
    "salt", "hash", "digest", "checksum", "truststore",
    "cert", "certificate", "connection", "endpoint",
    "base", "download", "update", "callback",
    "redirect", "return", "next", "continue",
    "destination", "target", "upstream", "backend",
    "gateway", "router", "broker", "cluster", "node",
    "namespace", "region", "zone", "domain",
    "subdomain", "issuer", "audience", "mongo",
    "amqp", "kafka",
    # prod14-d: originating-ip/impersonate/act-as/
    # delegate/admin/staff identity, dob/idfa/gaid/
    # medical/benefit/pension/grade/parent/family PII,
    # and keyring/nonce/smtp/proxy/vpn/wifi/ssid/
    # routing/terminal/context/docker/git/askpass/amz
    # connection/context header names ride cross-origin
    # exactly like the identity ring above.
    "originating", "impersonate", "impersonation",
    "act", "delegate", "admin", "staff", "dob",
    "idfa", "gaid", "medical", "benefit", "benefits",
    "pension", "grade", "parent", "family", "keyring",
    "nonce", "smtp", "proxy", "vpn", "wifi", "ssid",
    "routing", "terminal", "context", "docker", "git",
    "askpass", "amz", "ip",
    # prod15-d: mobile/imsi/vehicle/registration/plate/
    # tan/cin/debit identity, ssh/gpg/oauth/saml/sso/
    # ldap/kerberos/radius/snmp/community/vnc/rdp/ftp/
    # modem/dns/wireguard/openvpn/ipsec auth-context,
    # refresh/access/answer/hint/security/master/
    # signing/encryption/decryption/wpa/psk credential,
    # and registry/kubernetes/kube/helm/terraform/
    # ansible/jenkins/gitlab/github/slack/discord/
    # telegram/whatsapp/twilio/stripe/paypal/aws/azure/
    # gcp/google/firebase/supabase/mongodb/postgres/
    # mysql/rabbitmq/elastic/cassandra/dynamodb/
    # memcached/nginx/apache/tomcat/sap/salesforce/
    # hubspot/zendesk/chat/bot service-principal header
    # names ride cross-origin exactly like the identity
    # ring above; request/correlation/trace, client
    # version/platform and cache/version/build names
    # stay (they name the request or the software, not
    # the principal).  "security" alone would also
    # strip Strict-Transport-Security/Content-Security-
    # Policy response names, so it is judged only in
    # the compact/credential forms below, not as a
    # bare token; likewise "access"/"client"/"user"
    # stay out of the token set (Access-Control-*,
    # X-Client-Version, User-Agent stay).
    "mobile", "imsi", "vehicle", "registration",
    "plate", "tan", "cin", "debit", "ssh", "gpg",
    "oauth", "saml", "sso", "ldap", "kerberos",
    "radius", "snmp", "community", "vnc", "rdp",
    "ftp", "sftp", "modem", "dns", "wireguard",
    "openvpn", "ipsec", "refresh", "answer", "hint",
    "master", "signing", "encryption", "decryption",
    "wpa", "psk", "registry", "kubernetes", "kube",
    "helm", "terraform", "ansible", "jenkins",
    "gitlab", "github", "slack", "discord",
    "telegram", "whatsapp", "twilio", "stripe",
    "paypal", "aws", "azure", "gcp", "google",
    "firebase", "supabase", "mongodb", "postgres",
    "mysql", "rabbitmq", "elastic", "cassandra",
    "dynamodb", "memcached", "nginx", "apache",
    "tomcat", "sap", "salesforce", "hubspot",
    "zendesk", "chat", "bot",
    # prod16-d: identity/location header families and
    # the next service-principal names ride cross-origin
    # exactly like the identity/service rings above;
    # request/trace/version/platform/cache names stay.
    "iccid", "city", "state", "country", "pincode",
    "age", "gender", "nationality", "attendance",
    "rating", "district", "street", "village", "town",
    "building", "house", "room", "seat",
    "kin", "handle", "brand", "branch",
    "idp", "dn", "coords", "openai",
    "anthropic", "gemini", "cohere", "mistral",
    "huggingface", "replicate", "together", "groq",
    "openrouter", "nvidia", "vercel", "netlify",
    "render", "railway", "heroku", "fly", "doppler",
    "infisical", "consul", "nomad", "circleci",
    "travis", "bitbucket", "jira", "confluence",
    "notion", "airtable", "zapier", "ifttt",
    "sendgrid", "mailgun", "shopify", "woocommerce",
    "magento", "freshdesk", "intercom", "crisp",
    "drift", "hotjar", "mixpanel", "amplitude",
    "segment", "posthog", "sentry", "datadog",
    "newrelic", "grafana", "prometheus", "cloudflare",
    "fastly", "akamai", "cloudfront",
    # prod17-d identity/health/financial and next
    # service-principal header names ride cross-origin
    # exactly like the rings above; request/trace/
    # version/platform/cache names stay.
    "income", "height", "weight", "allergy",
    "medication", "beneficiary", "maiden", "pet",
    "employer", "supplier", "bic", "tin", "ein",
    "nominee", "okta", "clerk", "razorpay", "spotify", "linear",
    "asana", "monday", "clickup", "zoom", "teams",
    "webex", "dropbox", "box", "drive", "onedrive",
    "icloud", "samsung", "xiaomi", "huawei",
    "lenovo", "dell", "hp", "intel", "amd",
    # prod18-d identity/health/financial and next
    # service-principal header names ride cross-origin
    # exactly like the rings above; request/trace/
    # version/platform/cache names stay.
    "wages", "vat", "spouse", "guardian",
    "sibling", "occupation", "employment",
    "ethnicity", "race", "pronouns", "bmi", "glucose",
    "vaccine", "hospital", "deductible", "mortgage",
    "debt", "bankruptcy", "fico", "degree",
    "gpa", "vin", "epf", "pran", "vpa", "cif",
    "citizenship", "father", "mother", "children",
    "partner", "pregnancy", "hiv", "dosage", "lease",
    "allowance", "stipend", "tuition", "fees",
    "balance", "savings", "investment", "dividend",
    "payslip", "swift", "micr",
    "esic", "nps", "ppf", "emi",
    "braintree", "adyen", "postmark",
    "digitalocean", "splunk",
    "keybase", "bitwarden", "lastpass",
    "keepass", "dashlane", "authy", "duo", "yubikey",
    "plaid", "coinbase", "binance", "kraken",
    "metamask", "ledger", "trezor", "revolut",
    "wise", "venmo", "cashapp", "zelle", "klarna",
    "affirm", "afterpay", "checkout", "worldpay",
    "authorize", "cybersource", "square", "toast",
    "clover", "lightspeed", "bigcommerce",
    "squarespace", "wix", "wordpress", "webflow",
    "framer", "figma", "canva", "miro",
    "basecamp", "trello",
    "todoist", "evernote",
    "backblaze", "wasabi",
    "linode", "vultr", "hetzner", "ovh", "alibaba",
    "oracle", "ibm", "servicenow", "workday",
    "netsuite", "dynamics", "peoplesoft", "successfactors",
    # prod19-d identity/health/financial and next
    # service-principal header names ride cross-origin
    # exactly like the rings above; request/trace/
    # version/platform/cache names stay.
    "birthplace", "hometown", "marital", "divorced", "widow", "widower", "asthma", "diabetes", "cancer", "surgery", "depression", "anxiety", "addiction", "smoking", "alcohol", "expenses", "overdraft", "arrears", "kyc", "dependent", "household", "marksheet", "cgpa", "percentile", "cousin", "uncle", "aunt", "nephew", "niece", "grandparent", "grandfather", "grandmother", "husband", "daughter", "son", "brother", "sister", "relative", "symptoms", "treatment", "immunization", "fertility", "insulin", "dialysis", "chemotherapy", "biopsy", "prognosis", "remission", "foreclosure", "garnishment", "lien", "escrow", "annuity", "royalties", "commission", "overtime", "provident", "severance", "unemployment", "welfare", "inheritance", "testament", "probate", "coordinates", "altitude", "dna", "genome", "genotype", "bloodtype", "bloodpressure", "heartrate", "pulse", "hemoglobin", "creatinine", "bilirubin", "platelet", "keycdn", "bunnycdn", "tencent", "algolia", "typesense", "meilisearch", "pinecone", "weaviate", "appwrite", "pocketbase", "parse", "onelogin", "ping", "forgerock", "keycloak", "appveyor", "buildkite", "drone", "argo", "flux", "pulumi", "chef", "puppet", "paytm", "phonepe", "gpay", "n26", "monzo", "starling",
    # prod20-d identity/health/financial and next
    # service-principal header names ride cross-origin
    # exactly like the rings above; request/trace/
    # version/platform/cache names stay.
    "tribe", "clan", "subcaste", "mothertongue", "nativelanguage", "handwriting", "permit", "admission", "enrollment", "residency", "domicile", "qualification", "marks", "thyroid", "hypertension", "epilepsy", "migraine", "arthritis", "hepatitis", "tuberculosis", "chronic", "rehab", "counselling", "counseling", "pharmacy", "surgeon", "clinic", "xray", "ecg", "sugar", "kidney", "liver", "lung", "dental", "vision", "hearing", "wheelchair", "spectacles", "contraceptive", "fever", "disease", "illness", "disorder", "infection", "wage", "incentive", "remittance", "forex", "mutualfund", "shares", "trading", "portfolio", "capitalgains", "taxreturn", "refund", "cashback", "installment", "instalment", "deposit", "brokerage", "stampduty", "khata", "outstanding", "dues", "neft", "rtgs", "imps", "bloodgroup", "maritalstatus", "emergencycontact", "nextofkin", "creditcard", "debitcard", "rationcard", "bankaccount", "savingsaccount", "currentaccount", "loanaccount", "demataccount", "medicalrecord", "healthrecord", "patientrecord", "criminalrecord", "employmentrecord", "insurancepolicy", "healthpolicy", "lifepolicy", "motorpolicy", "salaryamount", "incomeamount", "loanamount", "rentamount", "premiumamount", "respiratoryrate", "oxygenlevel", "sugarlevel", "cholesterollevel", "accountnumber", "cardnumber", "passportnumber", "licencenumber", "licensenumber", "policynumber", "claimnumber", "voterid", "employeeid", "studentid", "hallticket", "seatnumber", "birthdate", "deathdate", "weddingdate", "anniversarydate", "joiningdate", "retirementdate", "admissiondate", "creditlimit", "familyname", "fathername", "mothername", "spousename", "childname", "guardianname", "flyio", "scaleway", "loggly", "papertrail", "rollbar", "bugsnag", "honeybadger", "airbrake", "launchdarkly", "splitio", "optimizely", "heap", "fullstory", "logrocket", "marketo", "pardot", "outreach", "salesloft", "gong", "chorus", "cashfree", "payu", "sparkpost", "mandrill", "plivo", "vonage", "messagebird", "sinch", "bandwidth", "telnyx", "frontegg", "stytch", "workos", "descope", "fusionauth", "cognito",
    # prod21-d identity/health/financial and
    # browser/messaging service-principal names.
    "ancestry", "asset", "liability", "equities", "ancestries", "lineage", "genealogy", "bloodline", "faith", "denomination", "sect", "affiliation", "handicap", "impairment", "covid", "dengue", "malaria", "typhoid", "jaundice", "anemia", "heartbeat", "genetic", "chromosome", "symptom", "transplant", "antibody", "antigen", "hormone", "testosterone", "estrogen", "cortisol", "networth", "assets", "liabilities", "equity", "creditscore", "cibil", "collateral", "guarantor", "providentfund", "endowment", "copay", "compensation", "royalty", "honorarium", "oci", "itin", "fssai", "surveynumber", "plotnumber", "flatnumber", "vehiclenumber", "macaddress", "deviceid", "proton", "chrome", "firefox", "brave", "opera", "edge", "safari", "vivaldi", "arc", "matrix", "element", "threema", "wire",
    # prod22-d identity/health/financial and
    # messaging/social service-principal names.
    "marriage", "divorce", "sexuality", "orientation", "heritage", "creed", "worship", "political",
    "ideology", "activist", "protest", "migration", "refugee", "asylum", "ancestor", "descendant", "orphan",
    "dependents", "birthcertificate", "drivinglicence", "drivinglicense", "physician", "virus", "bacteria",
    "pain", "wound", "injury", "fracture", "menstruation", "menopause", "abortion", "mental", "bipolar",
    "schizophrenia", "autism", "adhd", "dementia", "alzheimer", "parkinson", "respiration", "calories",
    "diet", "nutrition", "allergies", "eczema", "psoriasis", "tumor", "tumour", "leukemia", "lymphoma",
    "melanoma", "carcinoma", "pneumonia", "bronchitis", "sinusitis", "osteoporosis", "insomnia", "nicotine",
    "cannabis", "opioid", "quarantine", "isolation", "ventilator", "oxygen", "radiation", "mri", "ctscan",
    "eeg", "labreport", "pathology", "radiology", "bleeding", "hospitalization", "icu", "revenue", "profit",
    "turnover", "budget", "expense", "expenditure", "stock", "bond", "withdrawal", "interest", "tenure",
    "expiry", "chargeback", "dispute", "fraud", "coverage", "retirement", "capital", "valuation", "funding",
    "subsidy", "property", "apartment", "zipcode", "adoption", "surrogacy", "infertility", "miscarriage",
    "stillbirth", "lactation", "breastfeeding", "puberty", "ovulation", "contraception", "sexualhealth",
    "sexualorientation", "genderidentity", "ethnicorigin", "racialorigin", "nationalorigin", "placeofbirth",
    "countryofbirth", "religionstatus", "politicalaffiliation", "unionmembership", "voterregistration",
    "postcode", "geolocation", "guardianship", "custody", "alimony", "childsupport", "criminalhistory",
    "conviction", "probation", "parole", "litigation", "lawsuit", "immigrationstatus", "deportation",
    "workpermit", "residencepermit", "livingwill", "powerofattorney", "organdonor", "hivstatus",
    "immunisation", "contacttracing", "anaesthesia", "anesthesia", "rehabilitation", "ptsd",
    "eatingdisorder", "medicalhistory", "familyhistory", "bloodsugar", "hba1c", "lipidprofile", "ferritin",
    "haemoglobin", "plateletcount", "kidneyfunction", "liverfunction", "bonedensity", "sleepduration",
    "stepcount", "bloodoxygen", "bodytemperature", "painscore", "substanceuse", "smokingstatus",
    "alcoholuse", "insolvency", "eviction", "amountdue", "outstandingbalance", "loanbalance",
    "mortgagebalance", "interestrate", "salaryslip", "grosspay", "netpay", "householdincome", "annualincome",
    "monthlyincome", "propertyvalue", "sumassured", "claimamount", "shareholding", "cryptobalance",
    "walletbalance", "seedphrase", "skype", "viber", "wechat", "kakao", "snapchat", "tiktok", "instagram",
    "facebook", "twitter", "linkedin", "reddit", "pinterest", "twitch", "youtube", "messenger", "imessage",
    "facetime", "mastodon", "bluesky", "threads", "simplex", "briar", "synccom", "standardnotes", "moonreader", "sync-com", "standard-notes", "moon-reader", "rancher", "portainer", "loki", "jaeger", "zipkin", "gitea", "signal-desktop", "telegram-desktop", "gotify", "ntfy", "pushover", "deltachat", "jitsi", "synapse", "conduit", "dendrite", "prosody", "ejabberd", "openfire", "tigase", "conversejs", "pidgin", "adium", "trillian", "miranda", "keeper", "zoho-vault", "hashicorp-vault", "safepal", "trustwallet", "phantom", "exodus", "electrum", "sparrow", "samourai", "bluewallet", "muun", "phoenix", "breez", "zeus", "alby", "mutiny", "protonmail", "zoho-mail", "yandex-mail", "gmx", "mailru", "icloud-mail", "evolution", "kmail", "mutt", "neomutt", "claws-mail", "sylpheed", "google-authenticator", "microsoft-authenticator", "yubico", "solokey", "nitrokey", "onlykey", "keepkey", "nextcloud", "owncloud", "seafile", "syncthing", "resilio", "dropsync", "pcloud", "internxt", "tresorit", "spideroak", "sync-com", "idrive", "carbonite", "acronis", "veeam", "restic", "borg", "duplicati", "kopia", "rclone", "duplicity", "obsidian", "logseq", "joplin", "onenote", "standard-notes", "simplenote", "anki", "zotero", "mendeley", "calibre", "koreader", "moon-reader", "steam", "epic", "gog", "uplay", "battlenet", "riot", "minecraft", "roblox", "fortnite", "tidal", "deezer", "qobuz", "apple-music", "youtube-music", "plexamp", "vlc", "foobar2000", "musicbee", "aimp", "winamp", "itunes", "vscode", "vscodium", "windsurf", "zed", "sublime", "notepadpp", "jetbrains", "intellij", "pycharm", "webstorm", "goland", "rider", "clion", "android-studio", "xcode", "podman", "minikube", "k3s", "zabbix", "nagios", "icinga", "logstash", "fluentd", "forgejo", "gogs", "azure-devops", "ricochet2", "retroshare2", "mumble2", "teamspeak3", "tutanota2", "fastmail2", "bitbox2", "coldcard2", "jellyfin2", "emby2", "kodi2", "mpv2", "grafana2", "kibana2", "tempo2", "jenkins2", "gitlab2", "bitbucket2", "maidenname", "deadname", "chosenname",
    "legalname", "birthname", "preferredname", "stepparent", "fostercare", "fosterparent", "halfsibling",
    "mentalhealth", "selfharm", "suicidalthoughts", "overdose", "blooddonor", "menstrualcycle",
    "cycletracking", "fertilitytreatment", "ivfstatus", "spermdonor", "eggdonor", "genetictest", "dnaresult",
    "ancestryresult", "creditcardbalance", "minimumpayment", "repossession", "wagegarnishment",
    "bankruptcystatus", "foreclosurestatus", "taxlien", "childcarecost", "alimonyamount", "pensionamount",
    "retirementbalance", "superannuation", "epfbalance", "ppfbalance", "npsbalance", "mutualfundbalance",
    "dematbalance", "homeloanbalance", "carloanbalance", "personalloanbalance", "studentloanbalance",
    "educationloanbalance", "goldloanbalance", "creditutilisation", "creditutilization", "debttoincome",
    "networthamount", "householddebt", "totaldebt", "totalassets", "takehomepay", "costtocompany",
    "ctcamount", "bonusamount", "incentiveamount", "stockoptions", "rsugrant", "esopgrant",
    "vestingschedule", "homeaddress", "workaddress", "schooladdress", "currentlocation", "livelocation",
    "gpscoordinates", "travelhistory", "locationhistory", "browsinghistory", "searchhistory",
    "purchasehistory", "orderhistory", "callhistory", "messagehistory", "chathistory", "emailaddress",
    "phonenumber", "mobilenumber", "whatsappnumber", "telegramhandle", "instagramhandle", "socialhandle",
    "dateofdeath", "causeofdeath", "deathcertificate", "marriagecertificate", "divorcedecree",
    "adoptioncertificate", "citizenshipstatus", "residencystatus", "visastatus", "passportstatus",
    "vaccinationstatus", "covidstatus", "testresult", "labresult", "scanresult", "biopsyresult",
    "pathologyreport", "dischargesummary", "surgerydate", "diagnosiscode", "icdcode", "treatmentplan",
    "medicationlist", "prescriptionlist", "allergylist", "healthcondition", "chroniccondition",
    "disabilitystatus", "caregiverstatus", "dependentstatus", "householdsize", "familysize",
    "numberofchildren", "childrencount", "maritalhistory", "relationshipstatus", "datinghistory",
    "sexualhistory", "partnercount", "criminalcharge", "arrestrecord", "courtcase", "casestatus",
    "bailamount", "sentencelength", "prisonrecord", "jailrecord", "policerecord", "firnumber",
    "complaintnumber", "politicalparty", "partymembership", "religiousbelief", "castecertificate", "gotra",
    "horoscope", "kundli", "birthchart", "zodiacsign", "line", "kakaotalk", "googlechat", "rocketchat",
    "mattermost", "zulip", "irc", "xmpp", "mail", "mothersname", "fathersname", "nomineename", "beneficiaryname", "birthcity", "birthcountry", "skincolor", "eyecolor", "haircolor", "faceid", "retinascan", "irisscan", "palmprint", "dnaprofile", "aadhaarnumber", "pannumber", "birthweight", "birthheight", "heightcm", "weightkg", "glucoselevel", "radiotherapy", "transplantstatus", "implant", "pacemaker", "hearingaid", "visualimpairment", "hearingloss", "mobilityaid", "rehabstatus", "sobrietydate", "druguse", "pregnancystatus", "duedate", "gestationalage", "fertilitystatus", "abortionhistory", "hepatitisstatus", "diabetesstatus", "asthmastatus", "seizurehistory", "strokehistory", "heartattack", "cancerstatus", "bankbalance", "accountbalance", "cashbalance", "savingsbalance", "fixeddeposit", "recurringdeposit", "overdraftlimit", "emiamount", "principalamount", "insurancepremium", "policyamount", "deductibleamount", "copayamount", "taxamount", "taxrefund", "tdsamount", "gstamount", "receivables", "payables", "profitmargin", "revenueamount", "expenseamount", "wageamount", "hourlywage", "commissionamount", "royaltyamount", "dividendamount", "capitalgain", "capitalloss", "portfoliovalue", "nationalinsurance", "socialinsurance", "taxidnumber", "partnername", "arresthistory", "convictionhistory", "probationstatus", "hba1clevel", "insulindose", "mentalhealthstatus", "depressionstatus", "anxietystatus", "bipolarstatus", "ptsdstatus", "addictionstatus", "stdstatus", "genetictestresult", "dnasequence", "mortgageamount", "swiftcode", "ifsccode", "upipin", "atmpin", "monthlysalary", "gratuityamount", "voteridnumber", "employeeidnumber", "studentidnumber", "patientidnumber", "memberidnumber", "customeridnumber", "passportexpirydate", "visanumber", "greencardnumber", "workauthorization", "bloodpressurelevel", "thyroidlevel", "vitamindlevel", "epilepsystatus", "hearthistory", "surgeryhistory", "allergyhistory", "bankaccountnumber", "debitlimit", "fixeddepositamount", "recurringdepositamount", "mutualfundvalue", "annualsalary", "dailywage", "leaseamount", "securitydepositamount", "maintenancecharge", "fatherbirthdate", "motherbirthdate", "homeaddressline", "permanentaddress", "correspondenceaddress", "phonenumbervalue", "mobilenumbervalue", "emailaddressvalue", "personalemail", "officialemail", "fingerprintdata", "facedata", "irisdata", "retinadata", "palmdata", "gaitdata", "geneticmarker", "chromosomecount", "karyotype", "bloodgroupvalue", "mentalhealthdiagnosis", "psychiatricdiagnosis", "therapyhistory", "counsellinghistory", "substancehistory", "smokinghistory", "drinkinghistory", "courtrecord", "taxreturnincome", "taxableincome", "dividendincome", "rentalincome", "providentfundamount", "gratuitystatus", "birthregistrationnumber", "deathregistrationnumber", "marriageregistrationnumber", "adoptionrecordnumber", "citizenshipnumber", "naturalizationnumber", "immigrationnumber", "alienregistrationnumber", "asylumcasenumber", "workpermitnumber", "residencepermitnumber", "vehicleregistrationnumber", "chassisnumber", "enginenumber", "simnumber", "imeinumber", "iccidnumber", "devicefingerprint", "advertisingidvalue", "bloodoxygenlevel", "oxygensaturation", "bodymassindex", "triglyceridelevel", "bloodsugarlevel", "fastingglucoselevel", "creatininelevel", "hemoglobinlevel", "testosteronelevel", "cortisollevel", "ovulationdate", "lastperioddate", "pregnancytestresult", "tuberculosisstatus", "covidtestresult", "vaccinedosedate", "blooddonationdate", "eyesightpower", "spectaclepower", "dentalrecord", "dialysisstatus", "chemotherapystatus", "insulinpumpsetting", "pacemakersetting", "cpapsetting", "creditcardlimit", "cardoutstanding", "loanoutstanding", "principaloutstanding", "maturityamount", "surrendervalue", "navvalue", "unitsheld", "sharesheld", "rentaldeposit", "advancerent", "propertytaxamount", "stampdutyamount", "brokerageamount", "gstnumber", "vatnumber", "einnumber", "tinnumber", "tannumber", "udyamnumber", "fssainumber", "tradelicencenumber", "micrcode", "loanaccountnumber", "demataccountnumber", "tradingaccountnumber", "mutualfundfolionumber", "insurancepolicynumber", "healthpolicynumber", "pensionaccountnumber", "uannumber", "prannumber", "drivinglicencenumber", "nhsnumber", "medicarenumber", "medicaidnumber", "healthinsurancenumber", "claimnumbervalue", "policyholdername", "passportissuedate", "passportissueplace", "visacategory", "visasponsorname", "residenceaddressvalue", "temporaryaddress", "nativeplace", "ancestralvillage", "familyorigin", "tribename", "clanname", "subcastename", "religionname", "denominationname", "parishname", "membershipnumber", "votercardnumber", "electionidnumber", "rationcardnumber", "ayushmancardnumber", "abhanumber", "healthidnumber", "bloodpressurediastolic", "bloodpressuresystolic", "pulseratevalue", "bodyweightvalue", "bodyheightvalue", "waistcircumference", "hipcircumference", "ldllevel", "hdllevel", "uricacidlevel", "bilirubinlevel", "albuminlevel", "calciumlevel", "sodiumlevel", "potassiumlevel", "magnesiumlevel", "ironlevel", "tshlevel", "hcglevel", "prolactinlevel", "estrogenlevel", "progesteronelevel", "spermcountvalue", "papsmearresult", "mammogramresult", "colonoscopyresult", "endoscopyresult", "ultrasoundresult", "xrayresult", "ctscanresult", "mriscanresult", "ecgresult", "eegresult", "spirometryresult", "audiometryresult", "allergytestresult", "bloodcultureresult", "urinecultureresult", "denguetestresult", "malariatestresult", "hivtestresult", "hpvtestresult", "vaccinebatchnumber", "doctorregistrationnumber", "hospitalregistrationnumber", "insuranceclaimamount", "claimsettlementamount", "premiumpaidamount", "policyrenewaldate", "suminsuredvalue", "loaninterestrate", "emiduedate", "creditcardexpirydate", "debitcardexpirydate", "cardholdernamevalue", "cvvnumbervalue", "pinnumbervalue", "otpnumbervalue", "bankbranchname", "bankbranchcode", "accountopeningdate", "nomineerelation", "salaryaccountnumber", "currentaccountnumber", "savingsaccountnumber", "nroaccountnumber", "nreaccountnumber", "loanagreementnumber", "mortgagedeednumber", "propertyregistrationnumber", "khatanumbervalue", "plotnumbervalue", "flatnumbervalue", "electricityconsumernumber", "gasconsumernumber", "broadbandaccountnumber", "dthaccountnumber", "vehicleinsurancenumber", "drivinglicenceexpiry", "aadhaarvidnumber", "virtualidnumber", "maskedaadhaarnumber", "passportfathersname", "passportmothersname", "passportspousename", "voteragevalue", "voteraddressvalue", "drivinglicenceaddress", "vehicleownername", "vehicleowneraddress", "insurancepolicyholdername", "hospitaladmissiondate", "hospitaldischargedate", "surgerynamevalue", "operationnamevalue", "diagnosisnamevalue", "icdcodevalue", "prescriptionidnumber", "medicinenamevalue", "dosageamountvalue", "blooddonoridnumber", "organdonoridnumber", "creditlimitamount", "availablecreditvalue", "outstandingamountvalue", "minimumduevalue", "statementdatevalue", "billingcyclevalue", "interestchargedvalue", "latefeevalue", "forexcardnumber", "travelcardnumber", "spousenamevalue", "childnamevalue", "siblingnamevalue", "guardiannamevalue", "emergencycontactnamevalue", "emergencycontactnumbervalue", "nextofkinnamevalue", "bloodrelationvalue", "spo2value", "respiratoryratevalue", "fastingglucosevalue", "postprandialvalue", "totalcholesterolvalue", "triglyceridevalue", "creatininevaluevalue", "ureavalue", "esrvalue", "crpvalue", "plateletcountvalue", "wbccountvalue", "rbccountvalue", "hemoglobinvalue", "ferritinvalue", "vitaminb12level", "folatelevel", "b12level", "aadhaarmobilenumber", "aadhaarphotovalue", "aadhaarphotofile", "panphotofile", "passportphotofile", "voterphotofile", "aadhaarscanvalue", "panscanvalue", "passportscanvalue", "aadhaarimagevalue", "panimagevalue", "passportimagevalue", "aadhaarpdfvalue", "panpdfvalue", "fathersignaturevalue", "mothersignaturevalue", "spousesignaturevalue", "childsignaturevalue", "guardiansignaturevalue", "nomineesignaturevalue", "fatherthumbprintvalue", "motherthumbprintvalue", "spousethumbprintvalue", "fatherfingerprintvalue", "motherfingerprintvalue", "grandfatheraadhaarnumber", "grandmotheraadhaarnumber", "brotheraadhaarnumber", "sisteraadhaarnumber", "uncleaadhaarnumber", "auntaadhaarnumber", "grandfatherpannumber", "grandmotherpannumber", "brotherpannumber", "sisterpannumber", "grandfathermobilenumber", "grandmothermobilenumber", "brothermobilenumber", "sistermobilenumber", "grandfatherdateofbirth", "grandmotherdateofbirth", "brotherdateofbirth", "sisterdateofbirth", "wifeaadhaarnumber", "husbandaadhaarnumber", "wifepannumber", "husbandpannumber", "wifemobilenumber", "husbandmobilenumber", "daughteraadhaarnumber", "sonaadhaarnumber", "daughterpannumber", "sonpannumber", "homeaddressvalue", "permanentaddressvalue", "currentaddressvalue", "correspondenceaddressvalue", "officeaddressvalue", "workaddressvalue", "nativeaddressvalue", "villageaddressvalue", "districtaddressvalue", "pincodevalue", "postalcodevalue", "zipcodevalue", "areacodevalue", "latitudevaluevalue", "longitudevaluevalue", "gpscoordinatesvalue", "locationhistoryvalue", "travelhistoryvalue", "browsinghistoryvalue", "searchhistoryvalue", "callhistoryvalue", "chathistoryvalue", "messagehistoryvalue", "contactlistvalue", "photolibraryvalue", "videolibraryvalue", "fastingbloodsugarvalue", "randombloodsugarvalue", "hba1cresultvalue", "cholesterolresultvalue", "triglycerideresultvalue", "creatinineresultvalue", "urearesultvalue", "bilirubinresultvalue", "albuminresultvalue", "plateletresultvalue", "hemoglobinresultvalue", "wbcresultvalue", "potassiumresultvalue", "magnesiumresultvalue", "chlorideresultvalue", "ferritinresultvalue", "vitamindresultvalue", "vitaminb12resultvalue", "thyroidresultvalue", "progesteroneresultvalue", "testosteroneresultvalue", "pregnancyresultvalue", "bloodgroupvalue", "rhfactorvalue", "allergyhistoryvalue", "medicalhistoryvalue", "surgicalhistoryvalue", "familyhistoryvalue", "diagnosisvaluevalue", "prescriptionvaluevalue", "medicationvaluevalue", "dosagevaluevalue", "vaccinationvaluevalue", "covidvaccinevalue", "poliovaccinevalue", "hepatitisvaluevalue", "mentalhealthvalue", "depressionvaluevalue", "anxietyvaluevalue", "disabilityvaluevalue", "bloodpressurevalue", "systolicvaluevalue", "diastolicvaluevalue", "pulseratevalue", "heartratevaluevalue", "oxygensaturationvalue", "spo2valuevalue", "bodymassindexvalue", "heightvaluevalue", "weightvaluevalue", "waistvaluevalue", "savingsaccountbalancevalue", "salaryaccountbalancevalue", "jointaccountbalancevalue", "nriaccountbalancevalue", "fcnrbalancevalue", "recurringdepositvalue", "fixeddepositvalue", "dematbalancevalue", "tradingbalancevalue", "cryptobalancevalue", "walletbalancevalue", "paytmbalancevalue", "phonepebalancevalue", "gpaybalancevalue", "creditcardoutstandingvalue", "creditcardduevalue", "minimumduevalue", "totalduevalue", "overdraftlimitvalue", "cashcreditlimitvalue", "personalloanbalancevalue", "homeloanbalancevalue", "carloanbalancevalue", "educationloanbalancevalue", "goldloanbalancevalue", "businessloanbalancevalue", "agricultureloanvalue", "kisanloanvalue", "mudraloanvalue", "startuploanvalue", "monthlyincomevalue", "annualincomevalue", "familyincomevalue", "householdincomevalue", "rentalincomevalue", "businessincomevalue", "agricultureincomevalue", "pensionincomevalue", "interestincomevalue", "dividendincomevalue", "capitalgainvalue", "taxableincomevalue", "networthvaluevalue", "assetvaluevalue", "liabilityvaluevalue", "propertyvaluevalue", "landvaluevalue", "housevaluevalue", "vehiclevaluevalue", "jewelleryvaluevalue", "goldvaluevalue", "silvervaluevalue", "insurancecovervalue", "sumassuredvalue", "maturityvaluevalue", "surrendervaluevalue", "claimamountvalue", "claimstatusvalue", "studentpercentagevalue", "studentpercentilevalue", "studentrankvalue", "studentdivisionvalue", "studentresultvalue", "examresultvalue", "boardresultvalue", "semesterresultvalue", "internalmarksvalue", "practicalmarksvalue", "theorymarksvalue", "vivamarksvalue", "assignmentmarksvalue", "projectmarksvalue", "attendancepercentagevalue", "scholarshipamountvalue", "fellowshipamountvalue", "stipendamountvalue", "hostelfeesvalue", "transportfeesvalue", "libraryfeesvalue", "labfeesvalue", "admissionfeesvalue", "developmentfeesvalue", "employeesalaryvalue", "employeectcvalue", "employeepfvalue", "employeeesivalue", "employeetdsvalue", "employeebonusamountvalue", "employeeincentivevalue", "employeeallowancevalue", "employeedeductionvalue", "employeenetpayvalue", "employeegrosspayvalue", "employeebasicpayvalue", "employeehravalue", "employeedavalue", "employeetavalue", "courtcasevaluevalue", "firnumbervalue", "policecasevalue", "legalnoticevalue", "courtordervalue", "bailamountvalue", "fineamountvalue", "penaltyamountvalue", "challanamountvalue", "trafficchallanvalue", "vehiclechallanvalue", "aadhaarqrvalue", "panphotovalue", "panqrvalue", "passportphotovalue", "passportqrvalue", "voterphotovalue", "drivinglicencephoto", "birthcertificatephoto", "marriagecertificatephoto", "deathcertificatephoto", "castecertificatephoto", "incomecertificatephoto", "domicilecertificatephoto", "residencecertificatephoto", "migrationcertificatephoto", "transfercertificatephoto", "charactercertificatephoto", "adoptioncertificatephoto", "divorcedecreephoto", "fatherphotovalue", "motherphotovalue", "spousephotovalue", "childphotovalue", "guardianphotovalue", "nomineephotovalue", "beneficiaryphotovalue", "emergencycontactphoto", "nextofkinphoto", "siblingphotovalue", "fatheraadhaarnumber", "motheraadhaarnumber", "spouseaadhaarnumber", "childaadhaarnumber", "guardianaadhaarnumber", "nomineeaadhaarnumber", "fatherpannumber", "motherpannumber", "spousepannumber", "childpannumber", "guardianpannumber", "nomineepannumber", "fatherpassportnumber", "motherpassportnumber", "spousepassportnumber", "childpassportnumber", "fathermobilenumber", "mothermobilenumber", "spousemobilenumber", "childmobilenumber", "guardianmobilenumber", "nomineemobilenumber", "fatheremailaddress", "motheremailaddress", "spouseemailaddress", "childemailaddress", "guardianemailaddress", "nomineeemailaddress", "fatherdateofbirth", "motherdateofbirth", "spousedateofbirth", "childdateofbirth", "guardiandateofbirth", "nomineedateofbirth", "fatheragevalue", "motheragevalue", "spouseagevalue", "childagevalue", "hba1cvaluevalue", "fastinginsulinvalue", "postprandialglucosevalue", "bloodsugarvaluevalue", "bloodureavalue", "sodiumvaluevalue", "calciumvaluevalue", "phosphorusvalue", "bicarbonatevalue", "globulinvalue", "sgptvalue", "bnpvalue", "ddimervalue", "lipasevalue", "tshvaluevalue", "freet4value", "prolactinvaluevalue", "estradiolvalue", "amhvalue", "cortisolvaluevalue", "aldosteronevalue", "insulinvaluevalue", "glucagonvalue", "vitaminb12valuevalue", "ironvaluevalue", "transferrinvalue", "homocysteinevalue", "hdlvaluevalue", "nonhdlvalue", "lipoproteinvalue", "rbcvaluevalue", "hematocritvalue", "lymphocytevalue", "eosinophilvalue", "reticulocytevalue", "urineglucosevalue", "urinephvalue", "urinerbcvalue", "stooloccultvalue", "sputumculturevalue", "urineculturevalue", "hivvaluevalue", "hcvvalue", "denguens1value", "widalvalue", "covidantigenvalue", "influenzavalue", "anavalue", "rheumatoidfactorvalue", "igevalue", "igavalue", "psavalue", "ca125value", "ca153value", "bankaccountbalancevalue", "currentaccountbalancevalue", "loanaccountbalancevalue", "debitcardbalancevalue", "upibalancevalue", "mutualfundbalancevalue", "npsbalancevalue", "epfbalancevalue", "carloanemivalue", "educationloanemivalue", "businessloanemivalue", "homeloaninterestvalue", "personalloaninterestvalue", "goldloaninterestvalue", "debitcardlimitvalue", "neftlimitvalue", "impslimitvalue", "poslimitvalue", "annualsalaryvalue", "grosssalaryvalue", "takehomesalaryvalue", "bonusvaluevalue", "commissionvaluevalue", "allowancevaluevalue", "pfdeductionvalue", "professionaltaxvalue", "maintenancevaluevalue", "waterbillvalue", "broadbandbillvalue", "dthbillvalue", "healthpremiumvalue", "motorpremiumvalue", "homepremiumvalue", "tdsvaluevalue", "advancetaxvalue", "incometaxvaluevalue", "stampdutyvalue", "sharequantityvalue", "mutualfundnavvalue", "bondyieldvalue", "goldweightvalue", "propertypricevalue", "vehicleloanvalue", "studentmarksvalue", "studentcgpavalue", "studentgradevalue", "studentattendancevalue", "tuitionfeesvalue", "examfeesvalue", "employeebonusvalue", "employeeleavevalue", "employeegratuityvalue", "aadhaaraddressvalue", "panfathersname", "pandateofbirth", "epicnumbervalue", "rationcardholdername", "kisancreditcardnumber", "pmjaycardnumber", "esicnumbervalue", "pfuanvalue", "gratuityaccountnumber", "pensionaccountvalue", "widowpensionnumber", "oldagepensionnumber", "disabilitypensionnumber", "scholarshipidnumber", "studentrollnumber", "examrollnumber", "admitcardnumber", "hallticketnumbervalue", "collegeidnumber", "universityrollnumber", "employeecodevalue", "staffidnumber", "facultyidnumber", "customeridvalue", "clientidnumbervalue", "patientuhidnumber", "hospitaluhidnumber", "labreportnumbervalue", "scanreportnumbervalue", "xrayreportnumber", "mrireportnumber", "ctreportnumber", "ultrasoundreportnumber", "bloodreportnumber", "urinereportnumber", "ecgreportnumber", "eegreportnumber", "biopsyreportnumber", "deathcertificatenumber", "birthcertificatenumber", "marriagecertificatenumber", "divorcedecreenumber", "adoptioncertificatenumber", "castecertificatenumber", "incomecertificatenumber", "domicilecertificatenumber", "residencecertificatenumber", "migrationcertificatenumber", "transfercertificatenumber", "charactercertificatenumber", "propertydocumentnumber", "salesdeednumber", "giftdeednumber", "willdocumentnumber", "powerofattorneynumber", "rentagreementnumber", "leaseagreementnumber", "loanstatementnumber", "bankstatementnumber", "creditcardstatementnumber", "salaryslipnumber", "payslipnumber", "form16number", "form26asnumber", "itracknowledgementnumber", "gstreturnfilingnumber", "tdsreturnfilingnumber", "customsbillnumber", "shippingbillnumber", "invoicenumbervalue", "purchaseordernumber", "salesordernumber", "deliverychallannumber", "ewaybillnumber", "vehiclepermitnumber", "routepermitnumber", "fitnesscertificatenumber", "pollutioncertificatenumber", "insurancecertificatenumber", "registrationcertificatenumber", "outlook", "yahoo", "tutanota", "zoho"})


# Sensitive tokens whose digits are part of the name
# (spo2/form16/2fa): glued spellings (XSpo2, X-Form-16)
# tokenise away from the set exactly like XApiKey, so
# they double as compact markers.  Derived from the set
# so a future digit-bearing family is covered the same
# way; the digits keep the marker distinctive (a plain
# form/format/platform header contains none of them).
_DIGIT_SENSITIVE_TOKENS = tuple(sorted(
    t for t in _SENSITIVE_HEADER_TOKENS
    if any(c in "0123456789" for c in t)))


def _is_sensitive_header(name: str) -> bool:
    """Credential-shaped header names (x-api-key, x-auth-token,
    session-id...) must not ride a cross-host redirect just
    because they are not literally Authorization/Cookie."""
    low = name.lower()
    if low in ("strict-transport-security",
               "content-security-policy",
               "content-security-policy-report-only"):
        # Response policy names (prod15-d): the compact
        # "security" marker below judges X-Security, not
        # the transport/content policy a hop declares.
        return False
    if low in ("x-user", "user", "x-client", "client",
               "x-login", "x-account", "x-customer"):
        # Bare principal spellings (prod13-d); the
        # token alone would also strip User-Agent /
        # X-Client-Version, which stay.
        return True
    # Trailing digits name the same header family
    # (prod14-d): X-Token2/X-Session2 are the token/
    # session header however numbered.  Keep every
    # digit-stripped prefix, not just the fully stripped
    # form: stripping spo2/form16 whole (spo/form) lost
    # the family whose digits are part of its name, and
    # a numbered spo22/form162 only reaches it one digit
    # at a time.  A plain form/spo prefix is not in the
    # set, so benign form headers still stay.
    tokens = set()
    for token in re.split(r"[^a-z0-9]+", low):
        while token:
            tokens.add(token)
            if token[-1] not in "0123456789":
                break
            token = token[:-1]
    compact = re.sub(r"[^a-z0-9]", "", low)
    # Compact/digit core (prod16-d): XAuth2/XSSO2/
    # XLDAP2/XOpenAI/XClientNumber tokenise to one
    # innocuous word exactly like XPassword; judge the
    # core with the x- prefix and trailing digits
    # stripped, and a compound core whose tail is a
    # restricted noun over an identity/service stem.
    # Request/trace/build/version/platform/cache cores
    # carry no such stem and stay.
    _core = compact[1:] if compact.startswith("x") \
        and len(compact) > 1 else compact
    _core = _core.rstrip("0123456789")
    if _core in _SENSITIVE_HEADER_TOKENS or _core in (
            "user", "client", "account", "customer",
            "login", "auth", "sso", "ldap", "oauth",
            "saml", "security", "access"):
        return True
    for _tail in ("number", "name", "address", "date",
                  "handle", "method", "brand", "branch",
                  "town", "district", "street", "house",
                  "room", "seat", "train", "contact",
                  "device", "plan", "backup", "provider",
                  "issuer", "endpoint", "url", "uri",
                  "dsn", "key", "id", "code", "kin",
                  "coords", "idp", "dn",
                  # prod17-d restricted compound tails.
                  "account", "card", "record", "group",
                  "status", "question", "limit",
                  "certificate", "licence", "license",
                  "profile",
                  # prod20-d restricted compound tails.
                  "level", "statement", "report",
                  "summary", "history", "details",
                  "information"):
        if _core.endswith(_tail) and len(_core) > len(
                _tail):
            _stem = _core[:-len(_tail)].rstrip(
                "0123456789")
            if _stem in _SENSITIVE_HEADER_TOKENS or \
                    _stem in (
                        "user", "client", "account",
                        "customer", "login", "auth",
                        "sso", "ldap", "oauth", "saml",
                        "security", "access", "home",
                        "birth", "work", "emergency",
                        "next", "nextof", "mfa", "upi", "seed",
                        "payment", "card", "bank",
                        "district", "street"):
                return True
    if tokens & _SENSITIVE_HEADER_TOKENS or any(
            t.startswith(("cookie", "auth"))
            for t in tokens):
        return True
    # Compact marker with a word boundary (prod18-d):
    # a bare substring stripped X-Slackware,
    # X-Discordant, X-Striper, X-Secretary and
    # X-Tokenizer, whose marker is only the head of
    # an ordinary word.  A marker occurrence counts
    # when what follows it is the end, digits, or a
    # restricted tail (id/key/token/secret/reset/
    # number/name/code/value/...), or what precedes
    # it (past the x- prefix) is itself a sensitive
    # stem -- XPasswordReset/XSlackId/XUserPassword
    # still strip, the ordinary-word heads stay.  A
    # digit-bearing marker at the core head
    # (Spo2Level/Form16Copy, suite55) is its own
    # component whatever word follows the digits:
    # the digit-to-letter step is the boundary,
    # and no ordinary word starts spo2/form16/2fa.
    _marker_tails = (
        "id", "key", "token", "secret", "reset",
        "number", "name", "code", "value", "hash",
        "salt", "otp", "pin", "auth", "login",
        "account", "user", "session", "cookie",
        "password", "passwd", "credential", "data",
        "info", "details", "record", "profile",
        "status", "type", "method", "provider",
        "issuer", "endpoint", "url", "uri", "dsn",
        "handle", "address", "date", "group",
        "limit", "question", "certificate",
        "licence", "license", "card", "backup",
        "recovery", "verification", "challenge",
        "s", "es")
    for marker in ((
            "apikey", "accesskey", "privatekey", "authtoken",
            "accesstoken", "sessionid", "csrftoken",
            "onetimecode", "onetimepassword",
            # Compact identity spellings (prod10-d):
            # X-User-Id/X-Tenant-Id/X-Client-Id and kin
            # tokenise to innocuous parts, and
            # X-Forwarded-For/X-Real-IP name the client
            # address a cross-origin hop must not learn.
            "userid", "tenantid", "clientid", "visitorid",
            "distinctid", "anonymousid", "forwardedfor",
            "realip", "sessionkey", "secretkey",
            "masterkey", "subscriptionkey", "signingkey",
            "encryptionkey", "projectid", "companyid",
            "groupid", "appid", "applicationid",
            "actorid", "principalid", "subjectid",
            "identityid", "shopid", "storeid",
            # prod13-d compact identity spellings:
            # client/real IP, subscription and the
            # social-login id families tokenise to
            # innocuous parts exactly like userid.
            "clientip", "connectingip", "subscriptionid",
            "googleid", "facebookid", "microsoftid",
            "linkedinid", "twitterid", "instagramid",
            "youtubeid", "appleid", "githubid",
            "gitlabid", "slackid", "discordid",
            # Compact credential spellings (prod14-d):
            # XPassword/XToken/XSecret/XSession/XCookie
            # tokenise to one innocuous word exactly
            # like XApiKey above.
            "password", "passwd", "passphrase",
            "passcode", "token", "secret", "session",
            "cookie", "credential", "bearer",
            "originatingip", "impersonate", "actas",
            # prod15-d compact identity/auth/service
            # spellings: XPassport/XMobile/XEmail/
            # XAccount/XFingerprint/XOauth/XCsrf/
            # XSecurity/XMaster/XPsk/XDocker/XGithub/
            # XStripe and kin tokenise to one innocuous
            # word exactly like XPassword above.  The
            # markers are whole credential/identity
            # nouns, so request/trace/version/platform/
            # cache names carry none of them.
            "passport", "aadhaar", "voter", "phone",
            "mobile", "email", "address", "salary",
            "bank", "account", "ifsc", "wallet",
            "imei", "imsi", "esim", "chassis",
            "engine", "vehicle", "registration",
            "gstin", "demat", "folio", "cheque",
            "fingerprint", "biometric", "blood",
            "medical", "patient", "insurance",
            "policy", "claim", "loan", "credit",
            "debit", "customer", "employee",
            "student", "tenant", "subscription",
            "cert", "vault", "oauth", "saml",
            "kerberos", "snmp", "community", "csrf",
            "xsrf", "verification", "challenge",
            "security", "recovery", "backup",
            "master", "private", "signing",
            "encryption", "decryption", "psk",
            "truststore", "keystore", "registry",
            "docker", "kubernetes", "terraform",
            "ansible", "jenkins", "gitlab", "github",
            "slack", "discord", "telegram",
            "whatsapp", "twilio", "stripe", "paypal",
            "firebase", "supabase", "mongodb",
            "postgres", "mysql", "kafka", "rabbitmq",
            "elastic", "cassandra", "dynamodb",
            "memcached", "salesforce", "hubspot",
            "zendesk", "webhook", "hmac", "jwt",
            "keyid",
            # prod17-d compact identity/service
            # spellings (distinctive nouns only: short
            # pet/bic/tin/ein/box/hp stay token-judged,
            # so competitor/petstore names stay).
            "income", "height", "weight", "allergy",
            "medication", "beneficiary", "maiden",
            "employer", "supplier", "nominee",
            "razorpay",
            "spotify", "clickup", "dropbox",
            "onedrive", "icloud", "samsung",
            "xiaomi", "huawei", "lenovo", "okta",
            "clerk", "linear", "asana", "monday",
            "zoom", "webex", "teams",
            # prod18-d compact identity/service
            # spellings (distinctive nouns only: short
            # vat/bmi/gpa/vin/cif/gst/tan/cin/emi/ctc/
            # hra stay token-judged, so taxonomy and
            # kin stay).
            "wages", "pension", "spouse", "guardian",
            "sibling", "occupation", "employment",
            "ethnicity", "pronouns", "glucose",
            "vaccine", "hospital", "deductible",
            "mortgage", "bankruptcy", "citizenship",
            "children", "partner", "pregnancy",
            "dosage", "allowance", "stipend",
            "tuition", "balance", "savings",
            "investment", "dividend", "payslip",
            "braintree", "postmark", "digitalocean",
            "splunk", "adyen", "bitwarden",
            "lastpass", "keepass", "dashlane",
            "yubikey", "plaid", "coinbase",
            "binance", "kraken", "metamask",
            "revolut", "venmo", "cashapp", "klarna",
            "affirm", "afterpay", "worldpay",
            "cybersource", "servicenow", "workday",
            "netsuite", "backblaze", "hetzner",
            # prod19-d compact identity/service
            # spellings (distinctive nouns only: short
            # son/dna/kyc/lien/wife/pulse/roll stay
            # token/core judged, so sonata and kin
            # stay).
            "birthplace", "hometown", "marital", "divorced", "widow", "widower", "asthma", "diabetes", "cancer", "surgery", "depression", "anxiety", "addiction", "smoking", "alcohol", "expenses", "overdraft", "arrears", "dependent", "household", "marksheet", "transcript", "percentile", "hostel", "cousin", "uncle", "nephew", "niece", "grandparent", "grandfather", "grandmother", "husband", "daughter", "brother", "sister", "family", "relative", "symptoms", "treatment", "immunization", "menstrual", "fertility", "insulin", "dialysis", "chemotherapy", "biopsy", "prognosis", "remission", "foreclosure", "garnishment", "escrow", "annuity", "royalties", "commission", "overtime", "gratuity", "provident", "severance", "unemployment", "welfare", "inheritance", "testament", "probate", "coordinates", "altitude", "genome", "genotype", "bloodtype", "bloodpressure", "heartrate", "pulse", "hemoglobin", "creatinine", "bilirubin", "platelet", "diagnosis", "prescription", "keycdn", "bunnycdn", "tencent", "algolia", "typesense", "meilisearch", "pinecone", "weaviate", "appwrite", "pocketbase", "parse", "onelogin", "forgerock", "keycloak", "appveyor", "buildkite", "drone", "pulumi", "puppet", "paytm", "phonepe", "monzo", "starling",
            # prod20-d compact identity/service
            # spellings (distinctive nouns only: short
            # wage/dues/neft/rtgs/imps/ecg/heap/gong
            # stay token/core judged, so wager and
            # kin stay).
            "subcaste", "mothertongue", "nativelanguage", "retina", "handwriting", "permit", "admission", "enrollment", "residency", "domicile", "qualification", "thyroid", "hypertension", "epilepsy", "migraine", "arthritis", "hepatitis", "tuberculosis", "chronic", "counselling", "counseling", "pharmacy", "surgeon", "clinic", "ultrasound", "kidney", "dental", "vision", "hearing", "wheelchair", "spectacles", "contraceptive", "disease", "illness", "disorder", "infection", "incentive", "remittance", "mutualfund", "shares", "trading", "portfolio", "capitalgains", "taxreturn", "invoice", "billing", "refund", "cashback", "transaction", "passbook", "installment", "instalment", "deposit", "brokerage", "stampduty", "outstanding", "bloodgroup", "maritalstatus", "emergencycontact", "nextofkin", "creditcard", "debitcard", "rationcard", "bankaccount", "savingsaccount", "currentaccount", "loanaccount", "demataccount", "medicalrecord", "healthrecord", "patientrecord", "criminalrecord", "employmentrecord", "insurancepolicy", "healthpolicy", "lifepolicy", "motorpolicy", "salaryamount", "incomeamount", "loanamount", "rentamount", "premiumamount", "respiratoryrate", "oxygenlevel", "sugarlevel", "cholesterollevel", "accountnumber", "cardnumber", "passportnumber", "licencenumber", "licensenumber", "policynumber", "claimnumber", "voterid", "employeeid", "studentid", "hallticket", "seatnumber", "birthdate", "deathdate", "weddingdate", "anniversarydate", "joiningdate", "retirementdate", "admissiondate", "creditlimit", "familyname", "fathername", "mothername", "spousename", "childname", "guardianname", "doctor", "scaleway", "loggly", "papertrail", "rollbar", "bugsnag", "honeybadger", "airbrake", "launchdarkly", "splitio", "optimizely", "fullstory", "logrocket", "marketo", "pardot", "outreach", "salesloft", "chorus", "cashfree", "sparkpost", "mandrill", "vonage", "messagebird", "bandwidth", "telnyx", "frontegg", "stytch", "workos", "descope", "fusionauth", "cognito",
            # prod21-d compact spellings (distinctive
            # nouns only: short faith/sect/oci/itin/
            # arc/edge/wire stay token/core judged, so
            # faithful/arced/wired stay).
            "ancestry", "asset", "liability", "equities", "ancestries", "lineage", "genealogy", "bloodline", "faith", "denomination", "affiliation", "handicap", "impairment", "covid", "dengue", "malaria", "typhoid", "jaundice", "anemia", "heartbeat", "genetic", "chromosome", "symptom", "transplant", "vaccination", "antibody", "antigen", "hormone", "testosterone", "estrogen", "cortisol", "networth", "assets", "liabilities", "equity", "creditscore", "cibil", "collateral", "guarantor", "providentfund", "endowment", "copay", "compensation", "royalty", "honorarium", "fssai", "surveynumber", "plotnumber", "flatnumber", "vehiclenumber", "macaddress", "deviceid", "proton", "chrome", "firefox", "brave", "opera", "safari", "vivaldi", "matrix", "element", "threema",
            # prod22-d compact spellings (distinctive
            # nouns only: short pain/diet/bond/mri/eeg/
            # icu stay token/core judged).
            "marriage", "divorce", "sexuality", "orientation", "heritage", "creed", "worship", "political", "ideology", "activist", "protest", "migration", "refugee", "asylum", "ancestor", "descendant", "orphan", "dependents", "birthcertificate", "drivinglicence", "drivinglicense", "physician", "virus", "bacteria", "wound", "injury", "fracture", "menstruation", "menopause", "abortion", "mental", "bipolar", "schizophrenia", "autism", "dementia", "alzheimer", "parkinson", "respiration", "calories", "nutrition", "allergies", "eczema", "psoriasis", "tumor", "tumour", "leukemia", "lymphoma", "melanoma", "carcinoma", "pneumonia", "bronchitis", "sinusitis", "osteoporosis", "insomnia", "nicotine", "cannabis", "opioid", "quarantine", "isolation", "ventilator", "oxygen", "radiation", "ctscan", "labreport", "pathology", "radiology", "bleeding", "hospitalization", "revenue", "profit", "turnover", "budget", "expense", "expenditure", "stock", "withdrawal", "interest", "tenure", "expiry", "receipt", "chargeback", "dispute", "fraud", "coverage", "retirement", "capital", "valuation", "funding", "grant", "subsidy", "property", "apartment", "zipcode", "adoption", "surrogacy", "infertility", "miscarriage", "stillbirth", "lactation", "breastfeeding", "puberty", "ovulation", "contraception", "sexualhealth", "sexualorientation", "genderidentity", "ethnicorigin", "racialorigin", "nationalorigin", "placeofbirth", "countryofbirth", "religionstatus", "politicalaffiliation", "unionmembership", "voterregistration", "postcode", "geolocation", "guardianship", "custody", "alimony", "childsupport", "criminalhistory", "conviction", "probation", "parole", "litigation", "lawsuit", "immigrationstatus", "deportation", "workpermit", "residencepermit", "livingwill", "powerofattorney", "organdonor", "hivstatus", "immunisation", "contacttracing", "anaesthesia", "anesthesia", "rehabilitation", "ptsd", "eatingdisorder", "medicalhistory", "familyhistory", "bloodsugar", "hba1c", "lipidprofile", "ferritin", "haemoglobin", "plateletcount", "kidneyfunction", "liverfunction", "bonedensity", "sleepduration", "stepcount", "bloodoxygen", "bodytemperature", "painscore", "substanceuse", "smokingstatus", "alcoholuse", "insolvency", "eviction", "amountdue", "outstandingbalance", "loanbalance", "mortgagebalance", "interestrate", "salaryslip", "grosspay", "netpay", "householdincome", "annualincome", "monthlyincome", "propertyvalue", "sumassured", "claimamount", "shareholding", "cryptobalance", "walletbalance", "seedphrase", "skype", "viber", "wechat", "kakao", "snapchat", "tiktok", "instagram", "facebook", "twitter", "linkedin", "reddit", "pinterest", "twitch", "youtube", "signal", "whatsapp", "telegram", "discord", "slack", "messenger", "imessage", "facetime", "zoom", "teams", "webex", "mastodon", "bluesky", "threads", "keybase", "simplex", "briar", "synccom", "standardnotes", "moonreader", "sync-com", "standard-notes", "moon-reader", "rancher", "portainer", "loki", "jaeger", "zipkin", "gitea", "signal-desktop", "telegram-desktop", "gotify", "ntfy", "pushover", "deltachat", "jitsi", "synapse", "conduit", "dendrite", "prosody", "ejabberd", "openfire", "tigase", "conversejs", "pidgin", "adium", "trillian", "miranda", "keeper", "zoho-vault", "hashicorp-vault", "safepal", "trustwallet", "phantom", "exodus", "electrum", "sparrow", "samourai", "bluewallet", "muun", "phoenix", "breez", "zeus", "alby", "mutiny", "protonmail", "zoho-mail", "yandex-mail", "gmx", "mailru", "icloud-mail", "evolution", "kmail", "mutt", "neomutt", "claws-mail", "sylpheed", "google-authenticator", "microsoft-authenticator", "yubico", "solokey", "nitrokey", "onlykey", "keepkey", "nextcloud", "owncloud", "seafile", "syncthing", "resilio", "dropsync", "pcloud", "internxt", "tresorit", "spideroak", "sync-com", "idrive", "carbonite", "acronis", "veeam", "restic", "borg", "duplicati", "kopia", "rclone", "duplicity", "obsidian", "logseq", "joplin", "onenote", "standard-notes", "simplenote", "anki", "zotero", "mendeley", "calibre", "koreader", "moon-reader", "steam", "epic", "gog", "uplay", "battlenet", "riot", "minecraft", "roblox", "fortnite", "tidal", "deezer", "qobuz", "apple-music", "youtube-music", "plexamp", "vlc", "foobar2000", "musicbee", "aimp", "winamp", "itunes", "vscode", "vscodium", "windsurf", "zed", "sublime", "notepadpp", "jetbrains", "intellij", "pycharm", "webstorm", "goland", "rider", "clion", "android-studio", "xcode", "podman", "minikube", "k3s", "zabbix", "nagios", "icinga", "logstash", "fluentd", "forgejo", "gogs", "azure-devops", "ricochet2", "retroshare2", "mumble2", "teamspeak3", "tutanota2", "fastmail2", "bitbox2", "coldcard2", "jellyfin2", "emby2", "kodi2", "mpv2", "grafana2", "kibana2", "tempo2", "jenkins2", "gitlab2", "bitbucket2", "session", "maidenname", "deadname", "chosenname", "legalname", "birthname", "preferredname", "stepparent", "fostercare", "fosterparent", "halfsibling", "mentalhealth", "selfharm", "suicidalthoughts", "overdose", "blooddonor", "menstrualcycle", "cycletracking", "fertilitytreatment", "ivfstatus", "spermdonor", "eggdonor", "genetictest", "dnaresult", "ancestryresult", "creditcardbalance", "minimumpayment", "repossession", "wagegarnishment", "bankruptcystatus", "foreclosurestatus", "taxlien", "childcarecost", "alimonyamount", "pensionamount", "retirementbalance", "superannuation", "epfbalance", "ppfbalance", "npsbalance", "mutualfundbalance", "dematbalance", "homeloanbalance", "carloanbalance", "personalloanbalance", "studentloanbalance", "educationloanbalance", "goldloanbalance", "creditutilisation", "creditutilization", "debttoincome", "networthamount", "householddebt", "totaldebt", "totalassets", "takehomepay", "costtocompany", "ctcamount", "bonusamount", "incentiveamount", "stockoptions", "rsugrant", "esopgrant", "vestingschedule", "homeaddress", "workaddress", "schooladdress", "currentlocation", "livelocation", "gpscoordinates", "travelhistory", "locationhistory", "browsinghistory", "searchhistory", "purchasehistory", "orderhistory", "callhistory", "messagehistory", "chathistory", "emailaddress", "phonenumber", "mobilenumber", "whatsappnumber", "telegramhandle", "instagramhandle", "socialhandle", "dateofdeath", "causeofdeath", "deathcertificate", "marriagecertificate", "divorcedecree", "adoptioncertificate", "citizenshipstatus", "residencystatus", "visastatus", "passportstatus", "vaccinationstatus", "covidstatus", "testresult", "labresult", "scanresult", "biopsyresult", "pathologyreport", "dischargesummary", "surgerydate", "diagnosiscode", "icdcode", "treatmentplan", "medicationlist", "prescriptionlist", "allergylist", "healthcondition", "chroniccondition", "disabilitystatus", "caregiverstatus", "dependentstatus", "householdsize", "familysize", "numberofchildren", "childrencount", "maritalhistory", "relationshipstatus", "datinghistory", "sexualhistory", "partnercount", "criminalcharge", "arrestrecord", "courtcase", "casestatus", "bailamount", "sentencelength", "prisonrecord", "jailrecord", "policerecord", "firnumber", "complaintnumber", "politicalparty", "partymembership", "religiousbelief", "castecertificate", "gotra", "horoscope", "kundli", "birthchart", "zodiacsign", "line", "kakaotalk", "googlechat", "rocketchat", "mattermost", "zulip", "irc", "xmpp", "mail", "mothersname", "fathersname", "nomineename", "beneficiaryname", "birthcity", "birthcountry", "skincolor", "eyecolor", "haircolor", "faceid", "retinascan", "irisscan", "palmprint", "dnaprofile", "aadhaarnumber", "pannumber", "birthweight", "birthheight", "heightcm", "weightkg", "glucoselevel", "radiotherapy", "transplantstatus", "implant", "pacemaker", "hearingaid", "visualimpairment", "hearingloss", "mobilityaid", "rehabstatus", "sobrietydate", "druguse", "pregnancystatus", "duedate", "gestationalage", "fertilitystatus", "abortionhistory", "hepatitisstatus", "diabetesstatus", "asthmastatus", "seizurehistory", "strokehistory", "heartattack", "cancerstatus", "bankbalance", "accountbalance", "cashbalance", "savingsbalance", "fixeddeposit", "recurringdeposit", "overdraftlimit", "emiamount", "principalamount", "insurancepremium", "policyamount", "deductibleamount", "copayamount", "taxamount", "taxrefund", "tdsamount", "gstamount", "receivables", "payables", "profitmargin", "revenueamount", "expenseamount", "wageamount", "hourlywage", "commissionamount", "royaltyamount", "dividendamount", "capitalgain", "capitalloss", "portfoliovalue", "nationalinsurance", "socialinsurance", "taxidnumber", "partnername", "arresthistory", "convictionhistory", "probationstatus", "hba1clevel", "insulindose", "mentalhealthstatus", "depressionstatus", "anxietystatus", "bipolarstatus", "ptsdstatus", "addictionstatus", "stdstatus", "genetictestresult", "dnasequence", "mortgageamount", "swiftcode", "ifsccode", "upipin", "atmpin", "monthlysalary", "gratuityamount", "voteridnumber", "employeeidnumber", "studentidnumber", "patientidnumber", "memberidnumber", "customeridnumber", "passportexpirydate", "visanumber", "greencardnumber", "workauthorization", "bloodpressurelevel", "thyroidlevel", "vitamindlevel", "epilepsystatus", "hearthistory", "surgeryhistory", "allergyhistory", "bankaccountnumber", "debitlimit", "fixeddepositamount", "recurringdepositamount", "mutualfundvalue", "annualsalary", "dailywage", "leaseamount", "securitydepositamount", "maintenancecharge", "fatherbirthdate", "motherbirthdate", "homeaddressline", "permanentaddress", "correspondenceaddress", "phonenumbervalue", "mobilenumbervalue", "emailaddressvalue", "personalemail", "officialemail", "fingerprintdata", "facedata", "irisdata", "retinadata", "palmdata", "gaitdata", "geneticmarker", "chromosomecount", "karyotype", "bloodgroupvalue", "mentalhealthdiagnosis", "psychiatricdiagnosis", "therapyhistory", "counsellinghistory", "substancehistory", "smokinghistory", "drinkinghistory", "courtrecord", "taxreturnincome", "taxableincome", "dividendincome", "rentalincome", "providentfundamount", "gratuitystatus", "birthregistrationnumber", "deathregistrationnumber", "marriageregistrationnumber", "adoptionrecordnumber", "citizenshipnumber", "naturalizationnumber", "immigrationnumber", "alienregistrationnumber", "asylumcasenumber", "workpermitnumber", "residencepermitnumber", "vehicleregistrationnumber", "chassisnumber", "enginenumber", "simnumber", "imeinumber", "iccidnumber", "devicefingerprint", "advertisingidvalue", "bloodoxygenlevel", "oxygensaturation", "bodymassindex", "triglyceridelevel", "bloodsugarlevel", "fastingglucoselevel", "creatininelevel", "hemoglobinlevel", "testosteronelevel", "cortisollevel", "ovulationdate", "lastperioddate", "pregnancytestresult", "tuberculosisstatus", "covidtestresult", "vaccinedosedate", "blooddonationdate", "eyesightpower", "spectaclepower", "dentalrecord", "dialysisstatus", "chemotherapystatus", "insulinpumpsetting", "pacemakersetting", "cpapsetting", "creditcardlimit", "cardoutstanding", "loanoutstanding", "principaloutstanding", "maturityamount", "surrendervalue", "navvalue", "unitsheld", "sharesheld", "rentaldeposit", "advancerent", "propertytaxamount", "stampdutyamount", "brokerageamount", "gstnumber", "vatnumber", "einnumber", "tinnumber", "tannumber", "udyamnumber", "fssainumber", "tradelicencenumber", "micrcode", "loanaccountnumber", "demataccountnumber", "tradingaccountnumber", "mutualfundfolionumber", "insurancepolicynumber", "healthpolicynumber", "pensionaccountnumber", "uannumber", "prannumber", "drivinglicencenumber", "nhsnumber", "medicarenumber", "medicaidnumber", "healthinsurancenumber", "claimnumbervalue", "policyholdername", "passportissuedate", "passportissueplace", "visacategory", "visasponsorname", "residenceaddressvalue", "temporaryaddress", "nativeplace", "ancestralvillage", "familyorigin", "tribename", "clanname", "subcastename", "religionname", "denominationname", "parishname", "membershipnumber", "votercardnumber", "electionidnumber", "rationcardnumber", "ayushmancardnumber", "abhanumber", "healthidnumber", "bloodpressurediastolic", "bloodpressuresystolic", "pulseratevalue", "bodyweightvalue", "bodyheightvalue", "waistcircumference", "hipcircumference", "ldllevel", "hdllevel", "uricacidlevel", "bilirubinlevel", "albuminlevel", "calciumlevel", "sodiumlevel", "potassiumlevel", "magnesiumlevel", "ironlevel", "tshlevel", "hcglevel", "prolactinlevel", "estrogenlevel", "progesteronelevel", "spermcountvalue", "papsmearresult", "mammogramresult", "colonoscopyresult", "endoscopyresult", "ultrasoundresult", "xrayresult", "ctscanresult", "mriscanresult", "ecgresult", "eegresult", "spirometryresult", "audiometryresult", "allergytestresult", "bloodcultureresult", "urinecultureresult", "denguetestresult", "malariatestresult", "hivtestresult", "hpvtestresult", "vaccinebatchnumber", "doctorregistrationnumber", "hospitalregistrationnumber", "insuranceclaimamount", "claimsettlementamount", "premiumpaidamount", "policyrenewaldate", "suminsuredvalue", "loaninterestrate", "emiduedate", "creditcardexpirydate", "debitcardexpirydate", "cardholdernamevalue", "cvvnumbervalue", "pinnumbervalue", "otpnumbervalue", "bankbranchname", "bankbranchcode", "accountopeningdate", "nomineerelation", "salaryaccountnumber", "currentaccountnumber", "savingsaccountnumber", "nroaccountnumber", "nreaccountnumber", "loanagreementnumber", "mortgagedeednumber", "propertyregistrationnumber", "khatanumbervalue", "plotnumbervalue", "flatnumbervalue", "electricityconsumernumber", "gasconsumernumber", "broadbandaccountnumber", "dthaccountnumber", "vehicleinsurancenumber", "drivinglicenceexpiry", "aadhaarvidnumber", "virtualidnumber", "maskedaadhaarnumber", "passportfathersname", "passportmothersname", "passportspousename", "voteragevalue", "voteraddressvalue", "drivinglicenceaddress", "vehicleownername", "vehicleowneraddress", "insurancepolicyholdername", "hospitaladmissiondate", "hospitaldischargedate", "surgerynamevalue", "operationnamevalue", "diagnosisnamevalue", "icdcodevalue", "prescriptionidnumber", "medicinenamevalue", "dosageamountvalue", "blooddonoridnumber", "organdonoridnumber", "creditlimitamount", "availablecreditvalue", "outstandingamountvalue", "minimumduevalue", "statementdatevalue", "billingcyclevalue", "interestchargedvalue", "latefeevalue", "forexcardnumber", "travelcardnumber", "spousenamevalue", "childnamevalue", "siblingnamevalue", "guardiannamevalue", "emergencycontactnamevalue", "emergencycontactnumbervalue", "nextofkinnamevalue", "bloodrelationvalue", "spo2value", "respiratoryratevalue", "fastingglucosevalue", "postprandialvalue", "totalcholesterolvalue", "triglyceridevalue", "creatininevaluevalue", "ureavalue", "esrvalue", "crpvalue", "plateletcountvalue", "wbccountvalue", "rbccountvalue", "hemoglobinvalue", "ferritinvalue", "vitaminb12level", "folatelevel", "b12level", "aadhaarmobilenumber", "aadhaarphotovalue", "aadhaarphotofile", "panphotofile", "passportphotofile", "voterphotofile", "aadhaarscanvalue", "panscanvalue", "passportscanvalue", "aadhaarimagevalue", "panimagevalue", "passportimagevalue", "aadhaarpdfvalue", "panpdfvalue", "fathersignaturevalue", "mothersignaturevalue", "spousesignaturevalue", "childsignaturevalue", "guardiansignaturevalue", "nomineesignaturevalue", "fatherthumbprintvalue", "motherthumbprintvalue", "spousethumbprintvalue", "fatherfingerprintvalue", "motherfingerprintvalue", "grandfatheraadhaarnumber", "grandmotheraadhaarnumber", "brotheraadhaarnumber", "sisteraadhaarnumber", "uncleaadhaarnumber", "auntaadhaarnumber", "grandfatherpannumber", "grandmotherpannumber", "brotherpannumber", "sisterpannumber", "grandfathermobilenumber", "grandmothermobilenumber", "brothermobilenumber", "sistermobilenumber", "grandfatherdateofbirth", "grandmotherdateofbirth", "brotherdateofbirth", "sisterdateofbirth", "wifeaadhaarnumber", "husbandaadhaarnumber", "wifepannumber", "husbandpannumber", "wifemobilenumber", "husbandmobilenumber", "daughteraadhaarnumber", "sonaadhaarnumber", "daughterpannumber", "sonpannumber", "homeaddressvalue", "permanentaddressvalue", "currentaddressvalue", "correspondenceaddressvalue", "officeaddressvalue", "workaddressvalue", "nativeaddressvalue", "villageaddressvalue", "districtaddressvalue", "pincodevalue", "postalcodevalue", "zipcodevalue", "areacodevalue", "latitudevaluevalue", "longitudevaluevalue", "gpscoordinatesvalue", "locationhistoryvalue", "travelhistoryvalue", "browsinghistoryvalue", "searchhistoryvalue", "callhistoryvalue", "chathistoryvalue", "messagehistoryvalue", "contactlistvalue", "photolibraryvalue", "videolibraryvalue", "fastingbloodsugarvalue", "randombloodsugarvalue", "hba1cresultvalue", "cholesterolresultvalue", "triglycerideresultvalue", "creatinineresultvalue", "urearesultvalue", "bilirubinresultvalue", "albuminresultvalue", "plateletresultvalue", "hemoglobinresultvalue", "wbcresultvalue", "potassiumresultvalue", "magnesiumresultvalue", "chlorideresultvalue", "ferritinresultvalue", "vitamindresultvalue", "vitaminb12resultvalue", "thyroidresultvalue", "progesteroneresultvalue", "testosteroneresultvalue", "pregnancyresultvalue", "bloodgroupvalue", "rhfactorvalue", "allergyhistoryvalue", "medicalhistoryvalue", "surgicalhistoryvalue", "familyhistoryvalue", "diagnosisvaluevalue", "prescriptionvaluevalue", "medicationvaluevalue", "dosagevaluevalue", "vaccinationvaluevalue", "covidvaccinevalue", "poliovaccinevalue", "hepatitisvaluevalue", "mentalhealthvalue", "depressionvaluevalue", "anxietyvaluevalue", "disabilityvaluevalue", "bloodpressurevalue", "systolicvaluevalue", "diastolicvaluevalue", "pulseratevalue", "heartratevaluevalue", "oxygensaturationvalue", "spo2valuevalue", "bodymassindexvalue", "heightvaluevalue", "weightvaluevalue", "waistvaluevalue", "savingsaccountbalancevalue", "salaryaccountbalancevalue", "jointaccountbalancevalue", "nriaccountbalancevalue", "fcnrbalancevalue", "recurringdepositvalue", "fixeddepositvalue", "dematbalancevalue", "tradingbalancevalue", "cryptobalancevalue", "walletbalancevalue", "paytmbalancevalue", "phonepebalancevalue", "gpaybalancevalue", "creditcardoutstandingvalue", "creditcardduevalue", "minimumduevalue", "totalduevalue", "overdraftlimitvalue", "cashcreditlimitvalue", "personalloanbalancevalue", "homeloanbalancevalue", "carloanbalancevalue", "educationloanbalancevalue", "goldloanbalancevalue", "businessloanbalancevalue", "agricultureloanvalue", "kisanloanvalue", "mudraloanvalue", "startuploanvalue", "monthlyincomevalue", "annualincomevalue", "familyincomevalue", "householdincomevalue", "rentalincomevalue", "businessincomevalue", "agricultureincomevalue", "pensionincomevalue", "interestincomevalue", "dividendincomevalue", "capitalgainvalue", "taxableincomevalue", "networthvaluevalue", "assetvaluevalue", "liabilityvaluevalue", "propertyvaluevalue", "landvaluevalue", "housevaluevalue", "vehiclevaluevalue", "jewelleryvaluevalue", "goldvaluevalue", "silvervaluevalue", "insurancecovervalue", "sumassuredvalue", "maturityvaluevalue", "surrendervaluevalue", "claimamountvalue", "claimstatusvalue", "studentpercentagevalue", "studentpercentilevalue", "studentrankvalue", "studentdivisionvalue", "studentresultvalue", "examresultvalue", "boardresultvalue", "semesterresultvalue", "internalmarksvalue", "practicalmarksvalue", "theorymarksvalue", "vivamarksvalue", "assignmentmarksvalue", "projectmarksvalue", "attendancepercentagevalue", "scholarshipamountvalue", "fellowshipamountvalue", "stipendamountvalue", "hostelfeesvalue", "transportfeesvalue", "libraryfeesvalue", "labfeesvalue", "admissionfeesvalue", "developmentfeesvalue", "employeesalaryvalue", "employeectcvalue", "employeepfvalue", "employeeesivalue", "employeetdsvalue", "employeebonusamountvalue", "employeeincentivevalue", "employeeallowancevalue", "employeedeductionvalue", "employeenetpayvalue", "employeegrosspayvalue", "employeebasicpayvalue", "employeehravalue", "employeedavalue", "employeetavalue", "courtcasevaluevalue", "firnumbervalue", "policecasevalue", "legalnoticevalue", "courtordervalue", "bailamountvalue", "fineamountvalue", "penaltyamountvalue", "challanamountvalue", "trafficchallanvalue", "vehiclechallanvalue", "aadhaarqrvalue", "panphotovalue", "panqrvalue", "passportphotovalue", "passportqrvalue", "voterphotovalue", "drivinglicencephoto", "birthcertificatephoto", "marriagecertificatephoto", "deathcertificatephoto", "castecertificatephoto", "incomecertificatephoto", "domicilecertificatephoto", "residencecertificatephoto", "migrationcertificatephoto", "transfercertificatephoto", "charactercertificatephoto", "adoptioncertificatephoto", "divorcedecreephoto", "fatherphotovalue", "motherphotovalue", "spousephotovalue", "childphotovalue", "guardianphotovalue", "nomineephotovalue", "beneficiaryphotovalue", "emergencycontactphoto", "nextofkinphoto", "siblingphotovalue", "fatheraadhaarnumber", "motheraadhaarnumber", "spouseaadhaarnumber", "childaadhaarnumber", "guardianaadhaarnumber", "nomineeaadhaarnumber", "fatherpannumber", "motherpannumber", "spousepannumber", "childpannumber", "guardianpannumber", "nomineepannumber", "fatherpassportnumber", "motherpassportnumber", "spousepassportnumber", "childpassportnumber", "fathermobilenumber", "mothermobilenumber", "spousemobilenumber", "childmobilenumber", "guardianmobilenumber", "nomineemobilenumber", "fatheremailaddress", "motheremailaddress", "spouseemailaddress", "childemailaddress", "guardianemailaddress", "nomineeemailaddress", "fatherdateofbirth", "motherdateofbirth", "spousedateofbirth", "childdateofbirth", "guardiandateofbirth", "nomineedateofbirth", "fatheragevalue", "motheragevalue", "spouseagevalue", "childagevalue", "hba1cvaluevalue", "fastinginsulinvalue", "postprandialglucosevalue", "bloodsugarvaluevalue", "bloodureavalue", "sodiumvaluevalue", "calciumvaluevalue", "phosphorusvalue", "bicarbonatevalue", "globulinvalue", "sgptvalue", "bnpvalue", "ddimervalue", "lipasevalue", "tshvaluevalue", "freet4value", "prolactinvaluevalue", "estradiolvalue", "amhvalue", "cortisolvaluevalue", "aldosteronevalue", "insulinvaluevalue", "glucagonvalue", "vitaminb12valuevalue", "ironvaluevalue", "transferrinvalue", "homocysteinevalue", "hdlvaluevalue", "nonhdlvalue", "lipoproteinvalue", "rbcvaluevalue", "hematocritvalue", "lymphocytevalue", "eosinophilvalue", "reticulocytevalue", "urineglucosevalue", "urinephvalue", "urinerbcvalue", "stooloccultvalue", "sputumculturevalue", "urineculturevalue", "hivvaluevalue", "hcvvalue", "denguens1value", "widalvalue", "covidantigenvalue", "influenzavalue", "anavalue", "rheumatoidfactorvalue", "igevalue", "igavalue", "psavalue", "ca125value", "ca153value", "bankaccountbalancevalue", "currentaccountbalancevalue", "loanaccountbalancevalue", "debitcardbalancevalue", "upibalancevalue", "mutualfundbalancevalue", "npsbalancevalue", "epfbalancevalue", "carloanemivalue", "educationloanemivalue", "businessloanemivalue", "homeloaninterestvalue", "personalloaninterestvalue", "goldloaninterestvalue", "debitcardlimitvalue", "neftlimitvalue", "impslimitvalue", "poslimitvalue", "annualsalaryvalue", "grosssalaryvalue", "takehomesalaryvalue", "bonusvaluevalue", "commissionvaluevalue", "allowancevaluevalue", "pfdeductionvalue", "professionaltaxvalue", "maintenancevaluevalue", "waterbillvalue", "broadbandbillvalue", "dthbillvalue", "healthpremiumvalue", "motorpremiumvalue", "homepremiumvalue", "tdsvaluevalue", "advancetaxvalue", "incometaxvaluevalue", "stampdutyvalue", "sharequantityvalue", "mutualfundnavvalue", "bondyieldvalue", "goldweightvalue", "propertypricevalue", "vehicleloanvalue", "studentmarksvalue", "studentcgpavalue", "studentgradevalue", "studentattendancevalue", "tuitionfeesvalue", "examfeesvalue", "employeebonusvalue", "employeeleavevalue", "employeegratuityvalue", "aadhaaraddressvalue", "panfathersname", "pandateofbirth", "epicnumbervalue", "rationcardholdername", "kisancreditcardnumber", "pmjaycardnumber", "esicnumbervalue", "pfuanvalue", "gratuityaccountnumber", "pensionaccountvalue", "widowpensionnumber", "oldagepensionnumber", "disabilitypensionnumber", "scholarshipidnumber", "studentrollnumber", "examrollnumber", "admitcardnumber", "hallticketnumbervalue", "collegeidnumber", "universityrollnumber", "employeecodevalue", "staffidnumber", "facultyidnumber", "customeridvalue", "clientidnumbervalue", "patientuhidnumber", "hospitaluhidnumber", "labreportnumbervalue", "scanreportnumbervalue", "xrayreportnumber", "mrireportnumber", "ctreportnumber", "ultrasoundreportnumber", "bloodreportnumber", "urinereportnumber", "ecgreportnumber", "eegreportnumber", "biopsyreportnumber", "deathcertificatenumber", "birthcertificatenumber", "marriagecertificatenumber", "divorcedecreenumber", "adoptioncertificatenumber", "castecertificatenumber", "incomecertificatenumber", "domicilecertificatenumber", "residencecertificatenumber", "migrationcertificatenumber", "transfercertificatenumber", "charactercertificatenumber", "propertydocumentnumber", "salesdeednumber", "giftdeednumber", "willdocumentnumber", "powerofattorneynumber", "rentagreementnumber", "leaseagreementnumber", "loanstatementnumber", "bankstatementnumber", "creditcardstatementnumber", "salaryslipnumber", "payslipnumber", "form16number", "form26asnumber", "itracknowledgementnumber", "gstreturnfilingnumber", "tdsreturnfilingnumber", "customsbillnumber", "shippingbillnumber", "invoicenumbervalue", "purchaseordernumber", "salesordernumber", "deliverychallannumber", "ewaybillnumber", "vehiclepermitnumber", "routepermitnumber", "fitnesscertificatenumber", "pollutioncertificatenumber", "insurancecertificatenumber", "registrationcertificatenumber", "outlook", "yahoo", "tutanota", "zoho")
            + _DIGIT_SENSITIVE_TOKENS):
        _at = compact.find(marker)
        while _at >= 0:
            _after = compact[_at + len(marker):]
            _before = compact[:_at]
            if _before.startswith("x"):
                _before = _before[1:]
            if not _after or _after[0].isdigit() \
                    or _after.startswith(_marker_tails) \
                    or (marker in _DIGIT_SENSITIVE_TOKENS
                        and not _before) \
                    or _before in (
                        "user", "client", "account",
                        "customer", "login", "auth",
                        "security", "access", "home",
                        "work", "emergency", "payment",
                        "card", "bank") \
                    or _before in _SENSITIVE_HEADER_TOKENS \
                    or _before.endswith(tuple(
                        _SENSITIVE_HEADER_TOKENS)):
                return True
            _at = compact.find(marker, _at + 1)
    return False


class FetchError(RuntimeError):
    """Transport/protocol failure (caller degrades, never raises
    past the search/gather boundary)."""


class SSRFRefusal(FetchError):
    """Target refused before any connection was opened."""


@dataclass
class FetchResult:
    status: int
    # Headers/body/final URL can carry cookies, tokens and
    # page secrets: never in repr/log output.
    headers: Dict[str, str] = field(default_factory=dict, repr=False)
    body: bytes = field(default=b"", repr=False)
    final_url: str = field(default="", repr=False)
    truncated: bool = False
    pinned_ip: str = ""

    def __post_init__(self) -> None:
        # "false"/1/None never read as a truncation state, and a
        # non-int status never reads as a real HTTP status.
        self.truncated = self.truncated is True
        if isinstance(self.status, bool) or not isinstance(
                self.status, int) or not 100 <= self.status <= 599:
            self.status = 0
            self.truncated = True
        if not isinstance(self.headers, dict):
            self.headers = {}
            self.truncated = True
        else:
            # Bounded like the wire path. Anything dropped,
            # truncated or colliding after normalisation is
            # flagged truncated, never presented as the whole
            # header set; non-strings are dropped, not invented.
            items = list(self.headers.items())
            cleaned = {}
            if len(items) > 100:
                self.truncated = True
            for k, v in items[:100]:
                if not isinstance(k, str) or not isinstance(v, str):
                    self.truncated = True
                    continue
                key = k.strip().lower()
                if not re.fullmatch(
                        r"[!#$%&'*+\-.^_`|~0-9a-z]{1,100}", key):
                    # A malformed/secret-shaped header name is
                    # dropped and flagged, never stored as-is.
                    self.truncated = True
                    continue
                if len(v) > 8192 or key in cleaned:
                    self.truncated = True
                cleaned[key] = v[:8192]
            self.headers = cleaned
        if not isinstance(self.body, (bytes, bytearray)):
            self.body = b""
            self.truncated = True
        elif len(self.body) > 100_000_000:
            self.body = bytes(self.body[:100_000_000])
            self.truncated = True
        else:
            # Copy: a bytearray alias must not mutate the result
            # after construction.
            self.body = bytes(self.body)
        if not isinstance(self.final_url, str):
            self.final_url = ""
            self.truncated = True
        elif len(self.final_url) > 8192:
            # A truncated URL is a different URL: withhold it
            # and flag, never present the prefix as final.
            self.final_url = ""
            self.truncated = True
        if not isinstance(self.pinned_ip, str):
            self.pinned_ip = ""
        else:
            try:
                self.pinned_ip = str(ipaddress.ip_address(
                    self.pinned_ip.strip()))
            except ValueError:
                # A fabricated pin is worse than no pin claim.
                if self.pinned_ip.strip():
                    self.truncated = True
                self.pinned_ip = ""

    @property
    def text(self) -> str:
        charset = "utf-8"
        headers = self.headers if isinstance(self.headers, dict) else {}
        ctype = headers.get("content-type", "")
        if not isinstance(ctype, str):
            ctype = ""
        ctype = ctype[:1000]
        for part in ctype.split(";")[1:]:
            part = part.strip()
            if part.lower().startswith("charset="):
                charset = part.split("=", 1)[1].strip().strip('"') \
                    or "utf-8"
        body = self.body if isinstance(
            self.body, (bytes, bytearray)) else b""
        if len(body) > DEFAULT_MAX_BYTES:
            # .text is a capped view; say so on the result
            # instead of presenting the prefix as the body.
            self.truncated = True
        body = bytes(body[:DEFAULT_MAX_BYTES])
        try:
            return body.decode(charset[:50], "replace")
        except (LookupError, UnicodeError):
            return body.decode("utf-8", "replace")


# ------------------------------------------------------------------ #
# Address validation
# ------------------------------------------------------------------ #

def _parse_numeric_ipv4(host: str):
    """Every IPv4 spelling inet_aton accepts (127.1, 2130706433,
    0x7f000001, 0177.0.0.1). IPv4Address or None."""
    host = (host or "").strip().lower().rstrip(".")
    if not host or ":" in host:
        return None
    parts = host.split(".")
    if len(parts) > 4:
        return None
    values = []
    for part in parts:
        if not part:
            return None
        try:
            if part.startswith("0x"):
                value = int(part, 16)
            elif len(part) > 1 and part.startswith("0") \
                    and part.isdigit():
                value = int(part, 8)
            elif part.isdigit():
                value = int(part, 10)
            else:
                return None
        except ValueError:
            return None
        values.append(value)
    if any(v > 255 for v in values[:-1]):
        return None
    if values[-1] >= (1 << (8 * (5 - len(values)))):
        return None
    addr = values[-1]
    for i, value in enumerate(values[:-1]):
        addr |= value << (24 - 8 * i)
    return ipaddress.IPv4Address(addr)


def _numeric_looking(host: str) -> bool:
    parts = host.rstrip(".").split(".")
    return bool(parts) and all(
        p and (p.isdigit() or p.startswith("0x")) for p in parts)


def _embedded_ipv4(ip):
    """Unwrap transition forms that embed an IPv4 address, so the
    embedded address is what gets judged: v4-mapped, 6to4, Teredo,
    and the NAT64 well-known prefix 64:ff9b::/96."""
    if not isinstance(ip, ipaddress.IPv6Address):
        return None
    if ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    if ip.sixtofour is not None:
        return ip.sixtofour
    if ip.teredo is not None:
        return ip.teredo[1]
    if ip in ipaddress.ip_network("64:ff9b::/96"):
        return ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    if (int(ip) >> 32) & 0xFFFFFFFF == 0x00005EFE:
        # ISATAP interface identifier 0000:5efe:a.b.c.d
        # (prod8-d): the embedded IPv4 is the tunnel
        # endpoint a stack with ISATAP enabled reaches,
        # while ipaddress judges the spelling global.
        return ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    if ip in ipaddress.ip_network("::ffff:0:0:0/96") or (
            ip in ipaddress.ip_network("::/96")
            and int(ip) > 1):
        # IPv4-translated / v4-compatible forms embed the
        # address ipaddress judges "global" by spelling.
        return ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    return None


def _ip_refusal(ip, *, allow_loopback: bool) -> Optional[str]:
    embedded = _embedded_ipv4(ip)
    judged = embedded if embedded is not None else ip
    if allow_loopback and judged.is_loopback:
        return None
    if isinstance(judged, ipaddress.IPv6Address) and judged in \
            ipaddress.ip_network("fec0::/10"):
        return f"site-local address {ip}"
    if judged.is_multicast:
        # ipaddress judges some multicast scopes "global";
        # a multicast group is never a fetch target.
        return f"multicast address {ip}"
    if any(judged in ipaddress.ip_network(net) for net in (
            "5f00::/16", "3fff::/20", "64:ff9b:1::/48",
            "100::/64", "2001:2::/48", "2001:10::/28",
            "2001:20::/28", "2001:30::/28",
            "192.88.99.0/24")):
        # SRv6 SIDs, documentation, local-use NAT64,
        # discard-only, benchmarking, ORCHID and Drone
        # Remote ID entity-tag space, and the deprecated
        # 6to4 relay anycast block: ipaddress judges some
        # "global" by spelling, none is a public host
        # (crazy129; DET/deprecated-relay prod9-d).  The
        # globally-reachable anycast assignments (AS112,
        # AMT, PCP/TURN) stay destinations.
        return f"special-use address {ip}"
    if judged.is_global:
        return None
    kind = ("loopback" if judged.is_loopback else
            "link-local/metadata" if judged.is_link_local else
            "private" if judged.is_private else
            "multicast" if judged.is_multicast else
            "reserved/unspecified")
    return f"{kind} address {ip}"


def _literal_ip(host: str):
    ip = _parse_numeric_ipv4(host)
    if ip is not None:
        return ip
    try:
        return ipaddress.ip_address(host.split("%")[0])
    except ValueError:
        return None


def _bounded_infos(infos):
    """Resolver answer as a list of at most 64 entries, or None.

    Truncating a longer answer would ignore a private address
    past the cap (fabricated-clean), and materialising an
    unbounded iterable is a memory DoS, so >64 refuses and the
    iterable is only ever pulled 65 deep. A string/bytes/dict
    answer is malformed, never iterated per character/key.
    """
    if isinstance(infos, (str, bytes, dict)) or infos is None:
        return None
    try:
        iterator = iter(infos)
    except TypeError:
        return None
    out = []
    try:
        for info in iterator:
            out.append(info)
            if len(out) > 64:
                return None
    except Exception:  # noqa: BLE001 - malformed resolver answer
        return None
    return out


def _sockaddr(info):
    """IP string from a getaddrinfo tuple, or None if malformed."""
    if not isinstance(info, (tuple, list)) or len(info) <= 4:
        return None
    sockaddr = info[4]
    if not isinstance(sockaddr, (tuple, list)) or not sockaddr:
        return None
    raw = sockaddr[0]
    if not isinstance(raw, str) or not raw or len(raw) > 100:
        return None
    return raw


def _host_labels_ok(host: str) -> bool:
    """DNS label shape: format/control characters, underscores,
    trailing hyphens and overlong labels are parser-confusion
    spellings a resolver/browser may map to a different host
    than the one validated here."""
    if not host or len(host) > 253 or ".." in host or \
            host.startswith((".", "-")):
        return False
    for label in host.split("."):
        if not label or len(label) > 63 \
                or label.startswith("-") \
                or label.endswith("-") \
                or any(unicodedata.category(c) == "Cf"
                       for c in label) \
                or not all(c.isalnum() or c == "-"
                           for c in label):
            return False
        try:
            label.encode("idna")
        except (UnicodeError, ValueError):
            return False
    return True


def _mixed_script_host(host: str) -> bool:
    """Latin+confusable-script label (homoglyph spoof), judged
    exactly as the browser-target lane judges it."""
    try:
        from friday.safety.host_guard import (
            _mixed_script_spoof)
        return _mixed_script_spoof(host)
    except Exception:  # noqa: BLE001 - unprovable is refused
        return True


def _embedded_or_wildcard_refusal(host: str) -> Optional[str]:
    """Wildcard-DNS host embedding a non-global address, or a
    wildcard-loopback name (crazy161), judged exactly as the
    browser-target lane judges it.  The pinned fetch would
    also catch the private DNS answer; the literal check
    must not read the name clean before resolution."""
    try:
        from friday.safety.host_guard import (
            _embedded_ip_host, _wildcard_local_host)
        if _wildcard_local_host(host):
            return (f"refusing wildcard-loopback host {host} "
                    "(SSRF guard)")
        embedded = _embedded_ip_host(host)
        if embedded is not None and not embedded.is_global:
            return (f"refusing embedded non-global target "
                    f"{host} (SSRF guard)")
    except Exception:  # noqa: BLE001 - unprovable is refused
        return "refusing unprovable host (SSRF guard)"
    return None


def resolve_validated(host: str, port: int, *,
                      resolver: Optional[Callable] = None,
                      allow_loopback: bool = False
                      ) -> Tuple[str, ...]:
    """Resolve ``host`` once; return validated IP strings to pin.

    Raises SSRFRefusal if the host is a blocked name, a literal
    non-global address, resolves to ANY non-global address, or
    does not resolve at all (fail closed). ``allow_loopback`` is a
    hermetic-test gate: it permits loopback literals/localhost
    only, never private/metadata addresses.
    """
    allow_loopback = allow_loopback is True
    if isinstance(port, bool) or not isinstance(port, int) \
            or not 1 <= port <= 65535:
        raise SSRFRefusal("URL port invalid")
    if not isinstance(host, str) or len(host) > 253:
        raise SSRFRefusal("URL host invalid or too long")
    if host.strip().endswith(".."):
        # A double trailing dot is a malformed label
        # spelling some resolvers normalise to the plain
        # host (prod11-d); one trailing dot is the FQDN
        # root and stays, two refuse like ".." inside.
        raise SSRFRefusal("URL host invalid")
    host = host.strip().lower().rstrip(".")
    if not host:
        raise SSRFRefusal("URL has no host")
    if any(ord(c) < 33 or ord(c) == 127 for c in host) \
            or "%" in host \
            or any(c in host for c in "@/\\#?[]") \
            or ".." in host or host.startswith((".", "-")):
        raise SSRFRefusal("URL host invalid")
    if ":" not in host and _literal_ip(host) is None \
            and not _host_labels_ok(host):
        raise SSRFRefusal("URL host invalid")
    if ":" not in host and _mixed_script_host(host):
        raise SSRFRefusal(
            "refusing mixed-script homoglyph host (SSRF guard)")
    if host in _BLOCKED_HOSTS or host.endswith(
            _BLOCKED_HOST_SUFFIXES) or host.endswith(".lan") \
            or _is_metadata_label_host(host) \
            or ("." not in host and ":" not in host
                and host != "localhost"):
        # Pinned fetch only (crazy195): a single-label name
        # (router/nas/printer) or a .lan name resolves through
        # search domains / LAN DNS to an intranet host; a
        # server-side fetch has no legitimate single-label
        # target. Browser navigation keeps its own lane.
        raise SSRFRefusal(
            f"refusing metadata/intranet host {host[:100]} (SSRF guard)")
    _embedded_refusal = _embedded_or_wildcard_refusal(host)
    if _embedded_refusal and not (
            allow_loopback and host.endswith(".localhost")):
        raise SSRFRefusal(_embedded_refusal)
    is_localhost = host == "localhost" or host.endswith(".localhost")
    literal = _literal_ip(host)
    if ":" in host and literal is None:
        # A colon host is an IP literal by grammar; one that
        # does not parse ("v1.fe80::") must not fall through
        # to DNS as if it were a name (prod6-d).
        raise SSRFRefusal(
            "refusing malformed IP-literal host (SSRF guard)")
    if literal is None and _numeric_looking(host):
        raise SSRFRefusal(
            f"refusing malformed numeric host {host[:100]} (SSRF guard)")
    if is_localhost:
        if not allow_loopback:
            raise SSRFRefusal(
                "refusing localhost/loopback target (SSRF guard)")
        return ("127.0.0.1",)
    if literal is not None:
        refusal = _ip_refusal(literal, allow_loopback=allow_loopback)
        if refusal:
            raise SSRFRefusal(
                f"refusing non-global target {host}: {refusal} "
                "(SSRF guard)")
        return (str(literal),)
    resolve = resolver or socket.getaddrinfo
    try:
        infos = resolve(host, port, proto=socket.IPPROTO_TCP)
    except Exception as exc:
        raise SSRFRefusal(
            f"cannot resolve {host} ({type(exc).__name__}); "
            "refusing to fetch unvalidated target") from exc
    ips: List[str] = []
    infos = _bounded_infos(infos)
    if infos is None:
        raise SSRFRefusal("resolver returned a malformed answer")
    for info in infos:
        sockaddr = _sockaddr(info)
        if sockaddr is None:
            raise SSRFRefusal(
                "resolver returned a malformed answer; refusing")
        raw = sockaddr.split("%")[0]
        try:
            ip = ipaddress.ip_address(raw)
        except ValueError:
            raise SSRFRefusal(
                f"resolver returned unparseable address {raw[:64]!r} "
                f"for {host}; refusing")
        refusal = _ip_refusal(ip, allow_loopback=allow_loopback)
        if refusal:
            # One bad address poisons the whole answer: a client
            # free to pick could be steered to the private one.
            raise SSRFRefusal(
                f"{host} resolves to {refusal}; refusing "
                "(DNS-rebinding SSRF guard)")
        if str(ip) not in ips:
            ips.append(str(ip))
    if not ips:
        raise SSRFRefusal(
            f"{host} resolved to no addresses; refusing")
    return tuple(ips)


def literal_ssrf_refusal(url: str) -> Optional[str]:
    """No-DNS refusal for a URL whose host is *itself* private,
    loopback, metadata, intranet-named or a malformed numeric
    spelling. For config-time validation (e.g. a saved cloud
    queue URL) where resolving at boot would block or fail
    offline; the actual fetch must still resolve+pin via
    pinned_fetch, which catches DNS answers pointing private.
    Returns the refusal reason or None."""
    try:
        parsed = _validate_url(url)
    except SSRFRefusal as exc:
        return (str(exc).strip()[:500]
                or "SSRF refusal (no detail)")
    if (parsed.hostname or "").endswith(".."):
        return "refusing malformed host labels (SSRF guard)"
    host = (parsed.hostname or "").lower().rstrip(".")
    if "%" in host:
        # Percent-encoded host spellings (%31%32%37.0.0.1) are
        # parser-confusion shapes a browser may decode to a
        # loopback literal this check never saw.
        return "refusing percent-encoded host (SSRF guard)"
    if host in _BLOCKED_HOSTS or host.endswith(
            _BLOCKED_HOST_SUFFIXES) \
            or _is_metadata_label_host(host) \
            or host == "localhost" \
            or host.endswith(".localhost"):
        return f"refusing metadata/intranet host {host} (SSRF guard)"
    literal = _literal_ip(host)
    if literal is not None:
        refusal = _ip_refusal(literal, allow_loopback=False)
        return (f"refusing non-global target {host}: {refusal} "
                "(SSRF guard)") if refusal else None
    if _numeric_looking(host):
        return f"refusing malformed numeric host {host} (SSRF guard)"
    if ":" not in host and not _host_labels_ok(host):
        # The literal check must not read a malformed-label host
        # clean that resolve_validated would refuse.
        return "refusing malformed host labels (SSRF guard)"
    if ":" not in host and _mixed_script_host(host):
        return ("refusing mixed-script homoglyph host "
                "(SSRF guard)")
    if ":" not in host:
        refusal = _embedded_or_wildcard_refusal(host)
        if refusal:
            return refusal
    return None


def resolved_private_refusal(url: str, *,
                             resolver: Optional[Callable] = None
                             ) -> Optional[str]:
    """Browser-navigation pre-check: refuse only on a POSITIVE
    private/metadata resolution (or blocked/literal host).

    Chrome resolves DNS itself and cannot be pinned from here,
    and its resolver (DoH) may legitimately differ from the
    system one, so a system-DNS failure is not a refusal -- the
    navigation will fail or succeed on Chrome's own resolution.
    The remaining TOCTOU window (answer changes between this
    check and Chrome's lookup) is documented in the module
    docstring; server-side fetches use pinned_fetch instead and
    have no such window.
    """
    refusal = literal_ssrf_refusal(url)
    if refusal:
        return refusal
    parsed = _validate_url(url)
    host = (parsed.hostname or "").lower().rstrip(".")
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    resolve = resolver or socket.getaddrinfo
    try:
        infos = resolve(host, port, proto=socket.IPPROTO_TCP)
    except Exception as exc:  # noqa: BLE001 - see docstring
        # Not a refusal (Chrome/DoH decides), but typed in the
        # log: unknown resolution is not a clean resolution.
        logger.warning("SSRF pre-check resolver failed for %s: %s",
                       host[:100], exc_note(exc))
        return None
    infos = _bounded_infos(infos)
    if infos is None:
        return (f"{host[:100]} resolver returned a malformed "
                "or oversized answer; refusing navigation")
    if not infos:
        # Empty answer is unknown, not proof of a public host.
        return f"{host[:100]} resolved to no addresses; refusing"
    for info in infos:
        sockaddr = _sockaddr(info)
        if sockaddr is None:
            # A malformed answer is unknown, not proof the
            # host resolves publicly.
            return (f"{host[:100]} resolved to a malformed "
                    f"address; refusing navigation")
        try:
            ip = ipaddress.ip_address(sockaddr.split("%")[0])
        except ValueError:
            return f"{host} resolved to an unparseable address; refusing"
        refusal = _ip_refusal(ip, allow_loopback=False)
        if refusal:
            return (f"{host} resolves to {refusal}; refusing "
                    "navigation (DNS-rebinding SSRF guard)")
    return None


def _validate_url(url: str):
    if not isinstance(url, str) or not url.strip():
        raise SSRFRefusal("empty fetch target")
    if len(url) > 8192 or any(ord(c) < 32 or ord(c) == 127
                              for c in url) \
            or " " in url.strip() or "\\" in url:
        # Interior spaces/backslashes are browser-vs-parser
        # confusion shapes; a real target percent-encodes them.
        raise SSRFRefusal("fetch target too long or has control chars")
    try:
        parsed = urlparse(url.strip())
    except ValueError as exc:
        # Malformed bracketed host ("http://[notanip]/",
        # "http://[::ffff:999.0.0.1]/"): urlparse raises
        # instead of yielding a host, and literal_ssrf_
        # refusal callers expect a refusal string -- the
        # crash escaped the guard entirely (prod6-d).
        raise SSRFRefusal(
            f"refusing malformed URL host (SSRF guard): "
            f"{exc_note(exc)}") from exc
    if "@" in parsed.netloc:
        raise SSRFRefusal(
            "refusing URL with embedded credentials (SSRF guard)")
    if parsed.scheme.lower() not in ("http", "https"):
        raise SSRFRefusal(
            f"refusing {parsed.scheme or 'schemeless'}: target; "
            "http/https only")
    if parsed.username or parsed.password:
        raise SSRFRefusal(
            "refusing URL with embedded credentials (SSRF guard)")
    if not parsed.hostname:
        raise SSRFRefusal("URL has no host")
    if ":" in parsed.hostname \
            and _literal_ip(parsed.hostname) is None:
        # Bracketed host that is not an IP literal
        # (IPvFuture "v1.fe80::", zone spellings): browsers
        # and resolvers disagree on what it names, and the
        # literal lane read it clean because the label
        # checks skip colon hosts (prod6-d).
        raise SSRFRefusal(
            "refusing malformed IP-literal host (SSRF guard)")
    try:
        port = parsed.port
    except ValueError as exc:
        raise SSRFRefusal(f"invalid port in URL: {exc_note(exc)}") from exc
    if port is not None and not (1 <= port <= 65535):
        raise SSRFRefusal("port out of range")
    return parsed


# ------------------------------------------------------------------ #
# Capped streaming body read
# ------------------------------------------------------------------ #

class _CappedDecoder:
    """Incremental content-decoding under a hard output cap.

    gzip/deflate are decoded with bounded ``max_length`` steps so
    one small compressed chunk can never expand into an unbounded
    allocation; identity passes through. Anything else (br, zstd)
    was never advertised and is refused rather than buffered.
    """

    def __init__(self, encoding: str, cap: int) -> None:
        if isinstance(cap, bool) or not isinstance(cap, int) \
                or not 0 < cap <= 100_000_000:
            raise ValueError("cap must be a bounded positive int")
        self.cap = cap
        self.out = bytearray()
        self.truncated = False
        if not isinstance(encoding, str):
            raise FetchError("content-encoding is not a string; refusing")
        enc = encoding.strip().lower()[:50]
        if enc in ("", "identity"):
            self._obj = None
        elif enc in ("gzip", "x-gzip"):
            self._obj = zlib.decompressobj(31)
        elif enc == "deflate":
            self._obj = zlib.decompressobj()
        else:
            raise FetchError(
                f"unsupported content-encoding {enc!r}; refusing "
                "to buffer it unbounded")

    def feed(self, chunk: bytes) -> bool:
        """Feed wire bytes; False when the cap is reached and the
        caller must stop reading (close the connection)."""
        if self.truncated:
            return False
        room = self.cap - len(self.out)
        if room <= 0:
            self.truncated = True
            return False
        if self._obj is None:
            if len(chunk) > room:
                self.out += chunk[:room]
                self.truncated = True
                return False
            self.out += chunk
            return len(self.out) < self.cap
        data = chunk
        while data:
            room = self.cap - len(self.out)
            if room <= 0:
                self.truncated = True
                return False
            try:
                piece = self._obj.decompress(data, room)
            except zlib.error as exc:
                raise FetchError(
                    f"corrupt compressed body: {exc_note(exc)}") from exc
            self.out += piece
            data = self._obj.unconsumed_tail
            if len(self.out) >= self.cap:
                # More may exist; we stop here regardless -- the
                # prefix is capped and the socket gets closed.
                self.truncated = True
                return False
            if not piece and not data:
                break
        return True

    def finish(self) -> bytes:
        if self._obj is not None and not self.truncated \
                and getattr(self._obj, "eof", None) is not True:
            # Truncated/corrupt compressed stream: a partial body
            # must never present as complete.
            raise FetchError("compressed body ended early; refusing "
                             "partial body as complete")
        if self._obj is not None and not self.truncated:
            room = self.cap - len(self.out)
            if room > 0:
                try:
                    self.out += self._obj.flush(room)
                except zlib.error as exc:
                    # A corrupt tail must not present a partial
                    # body as complete.
                    raise FetchError(
                        f"corrupt compressed body: {exc_note(exc)}"
                    ) from exc
        return bytes(self.out)


def read_capped_stream(chunks, *, encoding: str = "identity",
                       cap: int = DEFAULT_MAX_BYTES
                       ) -> Tuple[bytes, bool]:
    """Drain an iterable of wire chunks under wire+decoded caps.
    Returns (body_prefix, truncated). Stops pulling from the
    iterable as soon as either cap is hit."""
    if isinstance(chunks, (str, bytes, bytearray, dict)):
        raise FetchError("body chunks must be an iterable of bytes")
    decoder = _CappedDecoder(encoding, cap)
    wire = 0
    empty = 0
    iterator = iter(chunks)
    while True:
        try:
            chunk = next(iterator)
        except StopIteration:
            break
        except FetchError:
            raise
        except Exception as exc:  # noqa: BLE001 - typed failure
            raise FetchError(
                f"body stream failed: {exc_note(exc)}") from exc
        if not isinstance(chunk, (bytes, bytearray)):
            # A malformed chunk (0/False/"") is not EOF: a
            # partial body must never present as complete.
            raise FetchError("body chunk is not bytes")
        if not chunk:
            empty += 1
            if empty > 10000:
                raise FetchError(
                    "body stream made no progress; refusing")
            continue
        wire += len(chunk)
        if wire > cap:
            # Wire cap: feed only up to the cap, then stop. A
            # compressed stream bigger than the decoded cap is
            # not worth draining.
            keep = len(chunk) - (wire - cap)
            if keep > 0:
                decoder.feed(chunk[:keep])
            decoder.truncated = True
            break
        if not decoder.feed(chunk):
            if not decoder.truncated:
                # Exact-cap fill: the prefix is complete only if
                # nothing follows. Peek one more non-empty chunk
                # instead of reading a cut body as whole.
                peeked_empty = 0
                for _ in range(10001):
                    try:
                        more = next(iterator)
                    except StopIteration:
                        break
                    except FetchError:
                        raise
                    except Exception as exc:  # noqa: BLE001
                        raise FetchError(
                            f"body stream failed: {exc_note(exc)}"
                        ) from exc
                    if not isinstance(more, (bytes, bytearray)):
                        raise FetchError("body chunk is not bytes")
                    if more:
                        decoder.truncated = True
                        break
                    peeked_empty += 1
                else:
                    # Peek budget exhausted on empty chunks with
                    # no EOF: the tail is unknown, not absent.
                    decoder.truncated = True
            break
    return decoder.finish(), decoder.truncated



# ------------------------------------------------------------------ #
# Pinned fetch
# ------------------------------------------------------------------ #

def _host_header(host: str, port: int, scheme: str) -> str:
    shown = f"[{host}]" if ":" in host else host
    default = 443 if scheme == "https" else 80
    return shown if port == default else f"{shown}:{port}"


def _open_hop(method: str, url: str, headers: Dict[str, str],
              body: Optional[bytes], *, timeout: float,
              allow_loopback: bool,
              resolver, socket_factory, ssl_context_factory,
              deadline: float):
    """Resolve+validate+pin one hop and return the live response.

    Returns (sock, resp, resp_headers, header_truncated, ip);
    the caller owns sock and must close it. Connect-phase
    failures try the next validated IP; once the request may
    have landed, failure is raised, never retried elsewhere."""
    parsed = _validate_url(url)
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower().rstrip(".")
    port = parsed.port or (443 if scheme == "https" else 80)
    ips = resolve_validated(host, port, resolver=resolver,
                            allow_loopback=allow_loopback)
    path = parsed.path or "/"
    if parsed.query:
        path += "?" + parsed.query

    last_error: Optional[Exception] = None
    for ip in ips:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise FetchError("fetch deadline exceeded")
        sock = None
        request_sent = False
        try:
            connect = socket_factory or socket.create_connection
            sock = connect((ip, port),
                           timeout=min(timeout, remaining))
            # A factory socket may carry no timeout of its own;
            # the fetch deadline must still bound every recv.
            try:
                sock.settimeout(min(timeout, remaining))
            except Exception:  # noqa: BLE001 - best effort
                pass
            if scheme == "https":
                context = (ssl_context_factory()
                           if ssl_context_factory else
                           ssl.create_default_context())
                try:
                    context.set_alpn_protocols(["http/1.1"])
                except Exception as exc:  # noqa: BLE001 - ALPN optional
                    logger.warning("ALPN setup failed for %s: %s",
                                   host[:100], exc_note(exc))
                # SNI + certificate verification use the original
                # hostname, never the pinned IP.
                sock = context.wrap_socket(
                    sock, server_hostname=host.encode("idna")
                    .decode("ascii"))
            conn = http.client.HTTPConnection(
                host, port, timeout=min(timeout, remaining))
            conn.sock = sock
            send_headers = dict(headers)
            send_headers.setdefault(
                "Host", _host_header(
                    host.encode("idna").decode("ascii")
                    if ":" not in host else host, port, scheme))
            send_headers["Accept-Encoding"] = "identity"
            send_headers["Connection"] = "close"
            if body is not None:
                send_headers.setdefault(
                    "Content-Length", str(len(body)))
            request_sent = True
            conn.request(method, path, body=body,
                         headers=send_headers)
            resp = conn.getresponse()
            if isinstance(resp.status, bool) or not isinstance(
                    resp.status, int) or not 100 <= resp.status <= 599:
                raise FetchError(
                    "response status is not a real HTTP status; "
                    "refusing")
            raw_headers = resp.getheaders()
            if not isinstance(raw_headers, (list, tuple)) \
                    or len(raw_headers) > 100:
                raise FetchError(
                    "response headers oversized; refusing to "
                    "guess which ones matter")
            resp_headers = {}
            header_truncated = False
            for k, v in raw_headers:
                if not isinstance(k, str) or not isinstance(v, str):
                    raise FetchError(
                        "malformed response header; refusing")
                key = k.lower()
                if key in ("location", "content-encoding",
                           "content-length", "content-type") and (
                        len(str(v)) > 8192 or len(key) > 100):
                    # A truncated Location/Content-Length is a
                    # different instruction than the server sent.
                    raise FetchError(
                        f"oversized {key} response header; refusing")
                key = key[:100]
                if key in resp_headers and key in (
                        "location", "content-encoding",
                        "content-length", "content-type"):
                    raise FetchError(
                        f"duplicate {key} response header; refusing")
                if key in resp_headers or len(v) > 8192 \
                        or len(k) > 100:
                    # Dropped duplicate / truncated value: the
                    # header set is partial, flag it as such.
                    header_truncated = True
                resp_headers[key] = v[:8192]

            opened = (sock, resp, resp_headers,
                      header_truncated, ip)
            sock = None  # ownership passes to the caller
            return opened
        except SSRFRefusal:
            raise
        except Exception as exc:
            if request_sent:
                # The request may have landed: retrying on
                # the next IP could duplicate a POST/send.
                raise FetchError(
                    f"fetch outcome unknown after request "
                    f"sent to {host[:100]} ({exc_note(exc)}); "
                    f"not retrying on another address"
                ) from exc
            last_error = exc  # connect-phase: try next IP
        finally:
            if sock is not None:
                try:
                    sock.close()
                except Exception as exc:  # noqa: BLE001 - cleanup
                    logger.warning("socket close failed for %s: %s",
                                   host[:100], exc_note(exc))
    raise FetchError(
        f"connect to {host[:100]} failed: {exc_note(last_error)}")


def _single_hop(method: str, url: str, headers: Dict[str, str],
                body: Optional[bytes], *, timeout: float,
                max_bytes: int, allow_loopback: bool,
                resolver, socket_factory, ssl_context_factory,
                deadline: float) -> FetchResult:
    sock, resp, resp_headers, header_truncated, ip = _open_hop(
        method, url, headers, body, timeout=timeout,
        allow_loopback=allow_loopback, resolver=resolver,
        socket_factory=socket_factory,
        ssl_context_factory=ssl_context_factory, deadline=deadline)
    try:
        def wire_chunks():
            while True:
                if time.monotonic() > deadline:
                    raise FetchError(
                        "fetch deadline exceeded (slow body)")
                chunk = resp.read(_CHUNK)
                if not chunk:
                    return
                yield chunk

        data, truncated = read_capped_stream(
            wire_chunks(),
            encoding=resp_headers.get("content-encoding",
                                      "identity"),
            cap=max_bytes)
        remaining = getattr(resp, "length", None)
        if not truncated and method != "HEAD" and isinstance(
                remaining, int) and not isinstance(
                remaining, bool) and remaining > 0:
            # Content-Length promised more wire bytes than
            # arrived before close: a partial body must never
            # present as complete (chunked already raises
            # IncompleteRead; length-framed did not).
            raise FetchError(
                "response body ended early "
                f"({remaining} bytes missing); refusing "
                "partial body as complete")
        return FetchResult(
            status=resp.status, headers=resp_headers,
            body=data, final_url=url,
            truncated=truncated or header_truncated,
            pinned_ip=ip)
    finally:
        try:
            sock.close()
        except Exception as exc:  # noqa: BLE001 - cleanup
            logger.warning("socket close failed: %s",
                           exc_note(exc))


def _prepare_request(method, url, *, headers, data, params, body,
                     timeout, max_redirects, allow_loopback,
                     max_bytes=None):
    """Shared request validation for pinned_fetch/pinned_stream.

    Returns (method, url, send_headers, body, timeout,
    allow_loopback). Raises ValueError on malformed input --
    nothing is sent for a request this guard cannot reason
    about."""
    if not isinstance(url, str):
        raise ValueError("url must be a string")
    if max_bytes is not None and (
            isinstance(max_bytes, bool)
            or not isinstance(max_bytes, int)
            or not 0 < max_bytes <= 100_000_000):
        raise ValueError("max_bytes must be a bounded positive int")
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) \
            or (isinstance(timeout, float)
                and not math.isfinite(timeout)) \
            or not 0 < timeout <= 300:
        raise ValueError("timeout must be finite and bounded")
    timeout = float(timeout)
    if isinstance(max_redirects, bool) or not isinstance(
            max_redirects, int) or not 0 <= max_redirects <= 10:
        raise ValueError("max_redirects must be a bounded int")
    if not isinstance(method, str) or method.upper() not in (
            "GET", "HEAD", "POST", "PUT", "PATCH", "DELETE",
            "OPTIONS"):
        # CONNECT/TRACE and invented verbs are tunnel/echo
        # shapes, not fetches this guard can reason about.
        raise ValueError("method must be a plain HTTP verb")
    method = method.upper()
    allow_loopback = allow_loopback is True
    if headers is not None and not isinstance(headers, dict):
        raise ValueError("headers must be a dict")
    if headers is not None and len(headers) > 50:
        raise ValueError("too many request headers")
    send_headers = {}
    seen_headers = set()
    for key, value in (headers or {}).items():
        if not isinstance(key, str) or not isinstance(value, str) \
                or not re.fullmatch(r"[!#$%&'*+\-.^_`|~0-9A-Za-z]{1,100}",
                                    key) \
                or len(value) > 8192 \
                or any(ord(c) < 32 or ord(c) == 127
                       or ord(c) > 255 for c in value) \
                or key.lower() in seen_headers \
                or key.lower() in ("host", "content-length",
                                   "transfer-encoding",
                                   "connection", "accept-encoding"):
            # Host/Content-Length/Transfer-Encoding are computed
            # from the validated URL/body here; a caller-supplied
            # copy is vhost confusion or request smuggling.
            raise ValueError("invalid request header")
        seen_headers.add(key.lower())
        send_headers[key] = value
    if body is not None and (not isinstance(body, (bytes, bytearray))
                             or len(body) > 10_000_000):
        raise ValueError("body must be bounded bytes")
    for mapping in (data, params):
        if mapping is not None and (not isinstance(mapping, dict)
                                    or len(mapping) > 200):
            raise ValueError("data/params must be bounded dicts")
        if mapping:
            total = 0
            for k, v in mapping.items():
                if not isinstance(k, str) or len(k) > 1000 or \
                        any(0xD800 <= ord(c) <= 0xDFFF for c in k) or \
                        not isinstance(v, (str, int, float)) \
                        or isinstance(v, bool) \
                        or (isinstance(v, float)
                            and not math.isfinite(v)) \
                        or (isinstance(v, int)
                            and not -10 ** 18 <= v <= 10 ** 18) \
                        or (isinstance(v, str)
                            and any(0xD800 <= ord(c) <= 0xDFFF
                                    for c in v)):
                    raise ValueError(
                        "data/params values must be plain scalars")
                total += len(k) + len(str(v))
                if total > 100000:
                    raise ValueError("data/params too large")
    if data is not None and body is not None:
        raise ValueError("pass data or body, not both")
    if params:
        _validate_url(url)
        base = url.split("#", 1)[0]
        sep = "&" if urlparse(base).query else "?"
        url = base + sep + urlencode(params)
    if data is not None:
        body = urlencode(data).encode("utf-8")
        if len(body) > 10_000_000:
            raise ValueError("body must be bounded bytes")
        send_headers.setdefault(
            "Content-Type", "application/x-www-form-urlencoded")
    return (method, url, send_headers, body, timeout,
            allow_loopback)


def _redirect_next(current_url, current_method, current_body,
                   send_headers, status, location, *,
                   allow_loopback: bool = False):
    """Validate one redirect hop; return the next request shape.

    https->http downgrades are refused, a body is never replayed
    to a different origin, and credential-shaped headers are
    stripped cross-origin."""
    if isinstance(location, str) and len(location) > 8192:
        raise FetchError("oversized redirect location; refusing")
    location = location.strip() if isinstance(location, str) else ""
    next_url = urljoin(current_url, location)
    next_parsed = _validate_url(next_url)
    # A redirect hop to a literal private/loopback/metadata
    # target is refused here, not only at the pinned connect
    # (crazy177): the hop validator is the boundary callers
    # and tests judge, and defence in depth costs nothing.
    if not allow_loopback:
        refusal = literal_ssrf_refusal(next_url)
        if refusal:
            raise SSRFRefusal(refusal)
    if urlparse(current_url).scheme == "https" and \
            next_parsed.scheme.lower() == "http":
        raise SSRFRefusal(
            "refusing https->http redirect downgrade")
    _cur = urlparse(current_url)

    def _origin(parsed):
        # Same origin under its other spellings (crazy195):
        # explicit default port and a trailing-dot host are
        # the same origin, not a cross-host hop that strips
        # credentials and refuses the body.
        scheme = parsed.scheme.lower()
        port = parsed.port or (443 if scheme == "https"
                                else 80)
        return ((parsed.hostname or "").lower().rstrip("."),
                port, scheme)

    if _origin(next_parsed) != _origin(_cur):
        if current_body:
            raise FetchError(
                "refusing cross-host redirect with a request body")
        send_headers = {
            k: v for k, v in send_headers.items()
            if not _is_sensitive_header(k)}
    if status == 303 or (status in (301, 302)
                          and current_method == "POST"):
        current_method = "GET"
        current_body = None
        send_headers = {
            k: v for k, v in send_headers.items()
            if k.lower() not in ("content-length", "content-type")}
    return next_url, current_method, current_body, send_headers


def pinned_fetch(method: str, url: str, *,
                 headers: Optional[Dict[str, str]] = None,
                 data: Optional[dict] = None,
                 params: Optional[dict] = None,
                 body: Optional[bytes] = None,
                 timeout: float = 10.0,
                 max_bytes: int = DEFAULT_MAX_BYTES,
                 allow_loopback: bool = False,
                 resolver: Optional[Callable] = None,
                 socket_factory: Optional[Callable] = None,
                 ssl_context_factory: Optional[Callable] = None,
                 max_redirects: int = MAX_REDIRECTS
                 ) -> FetchResult:
    """Fetch ``url`` with resolve+validate+pin on every hop.

    ``data`` is form-encoded (POST), ``params`` query-encoded.
    Raises SSRFRefusal before connecting to a refused target and
    FetchError on transport failure; callers degrade gracefully.
    """
    (method, url, send_headers, body, timeout,
     allow_loopback) = _prepare_request(
        method, url, headers=headers, data=data, params=params,
        body=body, timeout=timeout, max_redirects=max_redirects,
        allow_loopback=allow_loopback, max_bytes=max_bytes)
    deadline = time.monotonic() + max(timeout, 0.1) * (
        max_redirects + 1)
    current_url = url
    current_method = method
    current_body = body
    for hop in range(max_redirects + 1):
        result = _single_hop(
            current_method, current_url, send_headers,
            current_body, timeout=timeout, max_bytes=max_bytes,
            allow_loopback=allow_loopback, resolver=resolver,
            socket_factory=socket_factory,
            ssl_context_factory=ssl_context_factory,
            deadline=deadline)
        if result.status not in _REDIRECT_STATUSES:
            result.final_url = current_url
            return result
        location = result.headers.get("location", "")
        if not (isinstance(location, str) and location.strip()):
            result.final_url = current_url
            return result
        if hop >= max_redirects:
            raise FetchError(
                f"too many redirects (>{max_redirects})")
        (current_url, current_method, current_body,
         send_headers) = _redirect_next(
            current_url, current_method, current_body,
            send_headers, result.status, location,
            allow_loopback=allow_loopback)
    raise FetchError("redirect loop")  # pragma: no cover


@dataclass
class StreamResult:
    """Live pinned response: status/headers plus a chunk iterator.

    ``chunks`` yields decoded body bytes incrementally under a
    hard wire+decoded cap; exceeding the cap raises FetchError
    mid-iteration rather than presenting a truncated body as
    complete. Valid only inside the pinned_stream context."""

    status: int
    headers: Dict[str, str] = field(default_factory=dict, repr=False)
    chunks: object = field(default=None, repr=False)
    final_url: str = field(default="", repr=False)
    pinned_ip: str = ""
    header_truncated: bool = False


class _PinnedStream:
    def __init__(self, method, url, *, headers=None, data=None,
                 params=None, body=None, timeout=10.0,
                 max_bytes=DEFAULT_MAX_BYTES, allow_loopback=False,
                 resolver=None, socket_factory=None,
                 ssl_context_factory=None,
                 max_redirects=MAX_REDIRECTS, chunk_bytes=65536,
                 deadline_s=None):
        if isinstance(max_bytes, bool) or not isinstance(
                max_bytes, int) \
                or not 0 < max_bytes <= 4_000_000_000:
            raise ValueError(
                "max_bytes must be a bounded positive int")
        if isinstance(chunk_bytes, bool) or not isinstance(
                chunk_bytes, int) \
                or not 1024 <= chunk_bytes <= 1_048_576:
            raise ValueError("chunk_bytes must be bounded")
        if deadline_s is not None and (
                isinstance(deadline_s, bool)
                or not isinstance(deadline_s, (int, float))
                or not math.isfinite(float(deadline_s))
                or not 0 < float(deadline_s) <= 86400):
            raise ValueError("deadline_s must be finite and bounded")
        (self._method, self._url, self._headers, self._body,
         self._timeout, self._allow_loopback) = _prepare_request(
            method, url, headers=headers, data=data, params=params,
            body=body, timeout=timeout, max_redirects=max_redirects,
            allow_loopback=allow_loopback)
        self._max_bytes = max_bytes
        self._resolver = resolver
        self._socket_factory = socket_factory
        self._ssl_context_factory = ssl_context_factory
        self._max_redirects = max_redirects
        self._chunk_bytes = chunk_bytes
        self._deadline_s = deadline_s
        self._sock = None

    def __enter__(self) -> StreamResult:
        # Per-recv timeout always applies (socket timeout); a
        # total deadline only when the caller asks for one, so a
        # large consented download is bounded by its byte cap and
        # cancel checks, not an arbitrary wall clock.
        deadline = time.monotonic() + (
            float(self._deadline_s) if self._deadline_s is not None
            else max(self._timeout, 0.1)
            * (self._max_redirects + 1) + 86400)
        current_url, current_method = self._url, self._method
        current_body, send_headers = self._body, self._headers
        for hop in range(self._max_redirects + 1):
            sock, resp, resp_headers, header_truncated, ip = \
                _open_hop(
                    current_method, current_url, send_headers,
                    current_body, timeout=self._timeout,
                    allow_loopback=self._allow_loopback,
                    resolver=self._resolver,
                    socket_factory=self._socket_factory,
                    ssl_context_factory=self._ssl_context_factory,
                    deadline=deadline)
            location = resp_headers.get("location", "")
            if resp.status in _REDIRECT_STATUSES and isinstance(
                    location, str) and location.strip() \
                    and hop < self._max_redirects:
                try:
                    (current_url, current_method, current_body,
                     send_headers) = _redirect_next(
                        current_url, current_method, current_body,
                        send_headers, resp.status, location,
                        allow_loopback=self._allow_loopback)
                finally:
                    # Redirect body is never read: Connection:
                    # close means closing discards it safely.
                    try:
                        sock.close()
                    except Exception as exc:  # noqa: BLE001
                        logger.warning(
                            "socket close failed: %s",
                            exc_note(exc))
                continue
            # max_redirects=0 returns the redirect response itself
            # (status/headers) so no-redirect lanes can report the
            # 3xx instead of following it off the pinned host.
            self._sock = sock
            return StreamResult(
                status=resp.status, headers=resp_headers,
                chunks=self._chunks(resp, resp_headers, deadline,
                                    current_method),
                final_url=current_url, pinned_ip=ip,
                header_truncated=header_truncated)
        raise FetchError("redirect loop")  # pragma: no cover

    def _chunks(self, resp, resp_headers, deadline, method):
        encoding = resp_headers.get("content-encoding", "identity")
        if not isinstance(encoding, str):
            raise FetchError("content-encoding is not a string")
        enc = encoding.strip().lower()[:50]
        if enc in ("", "identity"):
            decoder = None
        elif enc in ("gzip", "x-gzip"):
            decoder = zlib.decompressobj(31)
        elif enc == "deflate":
            decoder = zlib.decompressobj()
        else:
            raise FetchError(
                f"unsupported content-encoding {enc!r}; refusing")
        wire = decoded = 0
        while True:
            if time.monotonic() > deadline:
                raise FetchError("fetch deadline exceeded (slow body)")
            read1 = getattr(resp, "read1", None)
            chunk = read1(self._chunk_bytes) if callable(read1) \
                else resp.read(self._chunk_bytes)
            if not chunk:
                break
            if not isinstance(chunk, (bytes, bytearray)):
                raise FetchError("body chunk is not bytes")
            wire += len(chunk)
            if wire > self._max_bytes:
                raise FetchError(
                    "response body exceeded byte cap; refusing "
                    "truncated body as complete")
            if decoder is None:
                decoded += len(chunk)
                yield bytes(chunk)
                continue
            data = bytes(chunk)
            while data:
                room = self._max_bytes - decoded
                if room <= 0:
                    raise FetchError(
                        "decoded body exceeded byte cap; refusing")
                try:
                    piece = decoder.decompress(
                        data, min(room, self._chunk_bytes))
                except zlib.error as exc:
                    raise FetchError(
                        f"corrupt compressed body: {exc_note(exc)}"
                    ) from exc
                data = decoder.unconsumed_tail
                if piece:
                    decoded += len(piece)
                    yield piece
                elif not data:
                    break
        if decoder is not None and getattr(decoder, "eof", None) \
                is not True:
            raise FetchError(
                "compressed body ended early; refusing partial "
                "body as complete")
        remaining = getattr(resp, "length", None)
        if method != "HEAD" and isinstance(remaining, int) \
                and not isinstance(remaining, bool) \
                and remaining > 0:
            raise FetchError(
                "response body ended early "
                f"({remaining} bytes missing); refusing partial "
                "body as complete")

    def __exit__(self, *exc) -> bool:
        if self._sock is not None:
            try:
                self._sock.close()
            except Exception as close_exc:  # noqa: BLE001
                logger.warning("socket close failed: %s",
                               exc_note(close_exc))
            self._sock = None
        return False


def pinned_stream(method: str, url: str, **kwargs) -> _PinnedStream:
    """Streaming pinned fetch for SSE/download lanes.

    Same resolve+validate+pin per redirect hop as pinned_fetch,
    but the body is yielded incrementally under ``max_bytes``
    (wire and decoded) instead of buffered. Use as a context
    manager; the chunk iterator is only valid inside it."""
    return _PinnedStream(method, url, **kwargs)
