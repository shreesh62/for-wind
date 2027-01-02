"""Bounded subprocess execution for production helper lanes.

One semantics for every short-lived helper child (agent-desktop,
vendor escalation CLIs, PowerShell probes, schtasks/tasklist,
ffmpeg/ffprobe, ability version probes, import-health checks):
the final output a caller judges must be produced without the
child being able to balloon daemon RAM, inherit JARVIS provider
keys, be planted in the daemon's working directory, or hold the
caller hostage after it has already exited.

Defects this closes (prod3-d, reproduced with real children):
``subprocess.run(capture_output=True)`` buffered unbounded
output before any caller cap was checked (20MB envelope, 20MB
CLI answer, 10MB ffmpeg stderr all landed in RAM first); every
helper inherited the full daemon environment, provider keys
included; a bare ``powershell.exe``/``tasklist``/``claude``
name resolves through the current directory first on Windows,
so a planted binary in a user-writable cwd ran instead; and a
child that exited after spawning a helper holding its stdout
pipe read as a timeout (agent-desktop) or lost its completed
answer entirely (escalation CLI), because communicate() waits
for pipe EOF, not for the child's own exit.

Semantics:
- argv list only, never a shell. A bare program name resolves
  to an absolute path from absolute PATH entries only (cwd and
  relative PATH entries are skipped, never searched); known
  Windows system tools prefer System32. A program path with a
  separator is made absolute as named (explicit configuration).
- Environment is an allowlist by default (same containment as
  the terminal runner / repair sandbox): provider keys, tokens
  and loader variables never reach a helper. Callers that need
  a specific extra variable name it in ``extra_keep``; an
  explicit ``env`` dict is passed through as the caller's own
  already-scrubbed environment.
- Stdout/stderr stream through capped readers: at most the
  caller's cap is kept (head, or tail for ffmpeg-style error
  logs), the rest is counted and discarded, so RAM is bounded
  however much the child spews. ``overflow_kill_chars`` kills
  the tree once a stream passes it, for lanes where output
  past the cap is itself the failure verdict.
- Timeout, kill-switch and overflow kills reap the whole
  process tree/group (friday.process_kill), including helpers
  that outlive a dead leader while holding the pipes.
- A child that exits cleanly is judged on its exit and the
  output already captured: readers get a short EOF grace, and
  a helper still holding a pipe after that sets ``pipe_open``
  instead of turning a completed command into a timeout. The
  helper is not killed on the success path (it may be an app
  the command legitimately launched).
"""
from __future__ import annotations

import collections
import logging
import math
import os
import re
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from typing import Callable, Dict, Iterable, List, Optional, Sequence

log = logging.getLogger(__name__)

# Allowlist, not denylist: anything not named here (provider
# keys, tokens, cloud credentials, loader/pager/node vars)
# stays in the daemon. HOME/APPDATA stay so signed-in vendor
# CLIs and agent-desktop find their own config; that is their
# credential store, not JARVIS's environment.
_ENV_KEEP = frozenset({
    "PATH", "PATHEXT", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR",
    "COMSPEC", "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA",
    "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMDATA",
    "TEMP", "TMP", "TMPDIR", "LANG", "TZ", "TERM", "SHELL",
    "USER", "USERNAME", "HOSTNAME", "OS",
    "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE",
    "PROCESSOR_IDENTIFIER", "PROCESSOR_LEVEL",
    "PROCESSOR_REVISION",
})

# Windows system tools live in System32 (PowerShell in its
# subfolder); a same-named binary earlier on PATH or in cwd
# is not the system tool these lanes mean.
_WINDOWS_SYSTEM_TOOLS = {
    "powershell.exe": ("System32", "WindowsPowerShell", "v1.0",
                       "powershell.exe"),
    "tasklist.exe": ("System32", "tasklist.exe"),
    "schtasks.exe": ("System32", "schtasks.exe"),
    "taskkill.exe": ("System32", "taskkill.exe"),
}


# Code-loading variables: naming one in extra_keep must not
# resurrect it (prod4-d: the installer build kept PYTHONPATH
# from the operator env into pip/PyInstaller, i.e. arbitrary
# sitecustomize code in the release build). A lane that
# genuinely needs one sets an explicit override value it
# chose, never the inherited one.
_CODE_LOADING_VARS = frozenset({
    "PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP",
    "PYTHONBREAKPOINT", "NODE_OPTIONS", "RUBYOPT",
    "RUBYLIB", "PERL5OPT", "PERL5LIB", "JAVA_TOOL_OPTIONS",
    "_JAVA_OPTIONS", "JDK_JAVA_OPTIONS", "OPENSSL_CONF",
    "SSLKEYLOGFILE", "GCONV_PATH", "HOSTALIASES",
    "BASH_ENV", "ENV", "ZDOTDIR", "PROMPT_COMMAND",
    # Command-execution variables (prod6-d): each names a
    # program a child tool runs on the daemon's behalf
    # (git's ssh/pager/diff, askpass prompts, less's
    # preprocessor, the browser/editor a CLI opens), and
    # git-config injection can set core.sshCommand itself.
    # extra_keep naming one must not resurrect it, exactly
    # like the loader variables above; a lane that needs
    # one sets an explicit override it chose.
    "GIT_SSH", "GIT_SSH_COMMAND", "GIT_ASKPASS",
    "SSH_ASKPASS", "SUDO_ASKPASS", "GIT_EXTERNAL_DIFF",
    "GIT_PAGER", "PAGER", "MANPAGER", "LESSOPEN",
    "LESSCLOSE", "BROWSER", "EDITOR", "VISUAL", "FCEDIT",
    "GIT_CONFIG_COUNT", "GIT_CONFIG_GLOBAL",
    "GIT_CONFIG_SYSTEM", "DOTNET_STARTUP_HOOKS",
    "CORECLR_PROFILER", "CORECLR_PROFILER_PATH",
    "COR_ENABLE_PROFILING", "COR_PROFILER",
    "OPENSSL_ENGINES", "OPENSSL_MODULES",
    "PYTHONINSPECT", "NODE_EXTRA_CA_CERTS",
    # Redirection variables (prod7-d): each repoints a
    # child tool at attacker-chosen state -- another git
    # dir/object store/exec path, an editor/proxy command
    # git runs, the SSH agent (sign as the user), a proxy
    # or CA bundle (MITM the child's network), a package
    # index/registry (supply-chain the build), a Docker
    # daemon or kubeconfig (control plane + credentials),
    # or a credential file.  Same rule as above: an
    # explicit override a lane chose, never the inherited
    # value resurrected by extra_keep.
    "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_COMMON_DIR",
    "GIT_NAMESPACE", "GIT_EXEC_PATH", "GIT_TEMPLATE_DIR",
    "GIT_PROXY_COMMAND", "GIT_EDITOR",
    "GIT_SEQUENCE_EDITOR", "GIT_SSL_NO_VERIFY",
    "GIT_SSL_CAINFO", "GIT_SSL_CAPATH",
    "SSH_AUTH_SOCK", "SSH_ASKPASS_REQUIRE", "GNUPGHOME",
    "GPG_AGENT_INFO", "SSL_CERT_FILE", "SSL_CERT_DIR",
    "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE",
    "PIP_INDEX_URL", "PIP_EXTRA_INDEX_URL",
    "PIP_CONFIG_FILE", "UV_INDEX_URL", "UV_DEFAULT_INDEX",
    "NPM_CONFIG_REGISTRY", "NPM_CONFIG_USERCONFIG",
    "DOCKER_HOST", "DOCKER_CONFIG", "DOCKER_CONTEXT",
    "KUBECONFIG", "GOOGLE_APPLICATION_CREDENTIALS",
    "AWS_SHARED_CREDENTIALS_FILE", "AWS_CONFIG_FILE",
    "AZURE_CONFIG_DIR", "VAULT_ADDR",
    # Compiler/wrapper/option variables (prod8-d): each
    # names code a child build tool runs (a compiler or
    # rustc wrapper is arbitrary execution, JVM *_OPTS can
    # carry -javaagent, GOFLAGS -toolexec, ELECTRON_RUN_AS
    # _NODE turns an app binary into a Node interpreter),
    # repoints a credential/config store (netrc/curl/wget
    # config, Kerberos cache, cloud config dirs, browser
    # executable substitution), or redirects a package
    # fetch (Go proxy/sumdb).  Same rule as above.
    "PYTHONEXECUTABLE", "MAVEN_OPTS", "GRADLE_OPTS",
    "ANT_OPTS", "SBT_OPTS", "JAVA_OPTS", "RUSTC_WRAPPER",
    "RUSTC_WORKSPACE_WRAPPER", "CARGO_BUILD_RUSTC_WRAPPER",
    "CC", "CXX", "AR", "LD", "AS", "NM", "RANLIB",
    "STRIP", "OBJCOPY", "LESS", "LESSKEY", "INPUTRC",
    "CDPATH", "IFS", "PSMODULEPATH",
    "ELECTRON_RUN_AS_NODE", "ELECTRON_NO_ASAR",
    "CHROME_EXECUTABLE", "PUPPETEER_EXECUTABLE_PATH",
    "PLAYWRIGHT_BROWSERS_PATH", "WEBDRIVER_CHROME_DRIVER",
    "GOPROXY", "GONOSUMDB", "GONOSUMCHECK", "GOSUMDB",
    "GOPRIVATE", "GOFLAGS", "GIT_SSL_KEY", "GIT_SSL_CERT",
    "DENO_CERT", "NETRC", "CURL_HOME", "WGETRC",
    "KRB5_CONFIG", "KRB5CCNAME", "AWS_PROFILE",
    "CLOUDSDK_CONFIG", "HELM_HOME", "MINIKUBE_HOME",
    # Connection-string / bearer names with no secret
    # suffix to catch them (prod8-d): a database URL
    # carries its password inline exactly like a token.
    "BEARER", "AUTH", "DATABASE_URL", "REDIS_URL",
    "MONGO_URI", "MONGODB_URI", "CONNECTION_STRING",
    # Compiler/toolchain/interpreter substitution and
    # TLS-verification switches (prod9-d): RUSTC/GOTOOLCHAIN
    # name or fetch the code that runs, NODE_TLS_REJECT_
    # UNAUTHORIZED / PYTHONHTTPSVERIFY turn off the child's
    # certificate checks, and credential-file locators
    # (web-identity token, vault password, private key,
    # docker certs, composer auth) hand over the store
    # exactly like the credential itself.  Search-path
    # variables for code (CLASSPATH, GEM/BUNDLE/LUA/R
    # library paths, Qt/GTK/GStreamer plugin paths) are
    # loader variables under other runtimes' names;
    # NODE_PATH/FONTCONFIG_* stay keepable because app/
    # font lanes name them deliberately.
    "RUSTC", "RUSTDOC", "CARGO_BUILD_RUSTC",
    "CARGO_BUILD_RUSTDOC", "GOTOOLCHAIN", "GOWORK",
    "GOENV", "BUNDLE_GEMFILE", "COMPOSER_AUTH",
    "ANSIBLE_VAULT_PASSWORD_FILE",
    "ANSIBLE_PRIVATE_KEY_FILE", "TF_CLI_CONFIG_FILE",
    "UV_CONFIG_FILE", "PIP_TRUSTED_HOST",
    "NODE_TLS_REJECT_UNAUTHORIZED", "PYTHONHTTPSVERIFY",
    "DOCKER_CERT_PATH", "DOCKER_TLS_VERIFY",
    "AWS_CONTAINER_CREDENTIALS_RELATIVE_URI",
    "AWS_CONTAINER_CREDENTIALS_FULL_URI",
    "AWS_WEB_IDENTITY_TOKEN_FILE", "AWS_ACCESS_KEY_ID",
    "CLASSPATH", "GEM_PATH", "BUNDLE_PATH", "LUA_PATH",
    "LUA_CPATH", "TCLLIBPATH", "R_LIBS", "R_LIBS_USER",
    "JULIA_DEPOT_PATH", "QT_PLUGIN_PATH",
    "QML2_IMPORT_PATH", "GTK_PATH", "GIO_MODULE_DIR",
    "GST_PLUGIN_PATH", "LIBPATH", "SHLIB_PATH",
    "PERL_MM_OPT", "PERL_MB_OPT", "MODULEBUILDRC",
    "CORECLR_ENABLE_PROFILING", "GIT_CONFIG",
    "AMQP_URL", "CELERY_BROKER_URL",
    # Toolchain/compiler search-path substitution and
    # package-manager config families (prod10-d):
    # RUSTUP_TOOLCHAIN/GOROOT/DOTNET_ROOT/SDKROOT name
    # the toolchain that runs, CPATH/INCLUDE/LIB and
    # friends are compiler search paths exactly like
    # CLASSPATH, and NPM_CONFIG_SCRIPT_SHELL is a
    # command a child package script runs.
    "RUSTUP_TOOLCHAIN", "RUSTUP_HOME", "GOROOT",
    # prod14-d: library-path / terminal spellings with
    # no underscore suffix for the families below.
    "PERLLIB", "OCAMLPATH", "TERMINAL", "ENVIRONMENT",
    # Bare credential env spellings with no underscore
    # for the suffix families (prod11-d).
    "SSHPASS", "PGPASSWORD",
    "DOTNET_ROOT", "SDKROOT", "MSBUILDSDKSPATH",
    "VCTARGETSPATH", "GCC_EXEC_PREFIX", "COMPILER_PATH",
    "CPATH", "C_INCLUDE_PATH", "CPLUS_INCLUDE_PATH",
    "OBJC_INCLUDE_PATH", "LIBRARY_PATH", "INCLUDE",
    "LIB", "NPM_CONFIG_SCRIPT_SHELL", "PIP_CERT",
    "UV_PYTHON", "ANSIBLE_CONFIG",
    "ANSIBLE_HOST_KEY_CHECKING",
    # Loader/debugger/shell-option spellings (prod15-d):
    # a user site-packages base, pycache prefix, Node
    # inspector/REPL history, Perl debugger/local-lib,
    # shell options and PS4 (command substitution in a
    # prompt) name code or state a child runs exactly
    # like PYTHONPATH above; git discovery and the SSH
    # agent pid repoint the repo/principal it acts on.
    "PYTHONUSERBASE", "PYTHONPYCACHEPREFIX",
    "NODE_DEBUG", "NODE_REPL_HISTORY", "NODE_ICU_DATA",
    "PERL_LOCAL_LIB_ROOT", "PERL5DB", "SHELLOPTS",
    "BASHOPTS", "PS4", "GLOBIGNORE", "FIGNORE",
    "MAILPATH", "GIT_CEILING_DIRECTORIES",
    "GIT_DISCOVERY_ACROSS_FILESYSTEM", "SSH_AGENT_PID",
    # Loader/debugger/archive-option spellings
    # (prod16-d): archive option variables inject
    # extraction flags, prompt/history/terminfo/man
    # and plugin search paths name code or state a
    # child runs, credential-file locators (pgpass,
    # ldap config, TNS admin) hand over the store,
    # and glibc/malloc/coverage knobs repoint the
    # child's runtime exactly like LD_* above.
    # Toolchain homes a lane names deliberately
    # (CARGO_HOME/JAVA_HOME/NODE_PATH/FONTCONFIG_FILE)
    # stay keepable.
    "GZIP", "ZIPOPT", "UNZIPOPT", "GIT_CURL_VERBOSE",
    "HGEDITOR", "HGRCPATH", "CVSEDITOR", "PS1", "PS2",
    "PS3", "HISTFILE", "TERMINFO", "TERMINFO_DIRS",
    "MANPATH", "INFOPATH", "LADSPA_PATH", "DSSI_PATH",
    "LV2_PATH", "VST_PATH", "CLAP_PATH",
    "MAGICK_CONFIGURE_PATH", "GS_LIB", "SASL_PATH",
    "LDAPCONF", "LDAPRC", "PGPASSFILE", "PGHOST",
    "PGPORT", "PGUSER", "PGDATABASE", "PGSERVICEFILE",
    "PGSYSCONFDIR", "MYSQL_TCP_PORT", "TNS_ADMIN",
    "GLIBC_TUNABLES", "MALLOC_CHECK",
    "MALLOC_PERTURB", "MALLOC_TRACE",
    "LIBC_FATAL_STDERR", "COVERAGE_FILE",
    "NODE_V8_COVERAGE", "LOCALDOMAIN",
    "RESOLV_HOST_CONF", "NLSPATH", "TZDIR", "LOCPATH",
    # Loader/credential-store locators next families
    # (prod17-d): PHP ini scan dir/path and PHPRC name
    # code/config a PHP child loads, PASSWORD_STORE_DIR
    # hands over the pass store, VAGRANT_HOME the VM
    # state/keys exactly like GNUPGHOME above.
    # XDG_CONFIG_HOME/XDG_DATA_HOME stay keepable: GUI
    # lanes name them deliberately (GUI_ENV_KEEP).
    "PHP_INI_SCAN_DIR", "PHP_INI_PATH", "PHPRC",
    "PASSWORD_STORE_DIR", "VAGRANT_HOME",
    # prod18-d locators: a Kerberos keytab path hands
    # over the key store, SSH_TTY names the session
    # terminal, and OTEL exporter headers carry the
    # bearer credential in header form.
    "KRB5_KTNAME", "SSH_TTY",
    # prod19-d locators: a boot classpath and
    # terraform's data directory name code/state a
    # child loads exactly like KRB5_KTNAME above
    # (the Kerberos credential cache KRB5CCNAME is
    # already listed with the credential locators).
    "BOOTCLASSPATH", "TF_DATA_DIR",
    "OTEL_EXPORTER_OTLP_HEADERS",
    "OTEL_EXPORTER_OTLP_TRACES_HEADERS",
    "OTEL_EXPORTER_OTLP_METRICS_HEADERS",
    "OTEL_EXPORTER_OTLP_LOGS_HEADERS",
    # prod22-d CI build-context exact names: the
    # bare-name lane below only judges underscore-free
    # names, so BUILD_NUMBER/JOB_NAME and kin need
    # the exact check (BUILD_ID stays keepable like
    # REQUEST_ID, prod19/20-d pin).
    "BUILD_NUMBER", "BUILD_URL", "JOB_NAME",
    "JOB_URL", "WORKSPACE_ID",
    # prod23-d exact names: Azure DevOps build/system
    # context, Jenkins home, shell/REPL history
    # locators and the MORE pager options name the
    # build context, session state or code a child
    # loads exactly like the families above; CI
    # itself, REQUEST_ID/BUILD_ID and toolchain
    # homes stay keepable.
    "BUILD_SOURCESDIRECTORY",
    "BUILD_ARTIFACTSTAGINGDIRECTORY",
    "BUILD_BINARIESDIRECTORY",
    "SYSTEM_TEAMFOUNDATIONCOLLECTIONURI",
    "SYSTEM_COLLECTIONURI", "TF_BUILD",
    "JENKINS_HOME", "HUDSON_HOME", "MORE",
    "PSQL_HISTORY", "HISTSIZE", "HISTFILESIZE",
    "HISTCONTROL", "HISTIGNORE", "HISTTIMEFORMAT",
    # prod24-d exact names: REPL init/history and
    # the GHA credential-file locator name session
    # state / code a child loads exactly like
    # above; XDG_RUNTIME_DIR stays GUI-keepable.
    "IRBRC", "GOOGLE_GHA_CREDS_PATH",
})


def _code_loading_var(upper: str) -> bool:
    # Spelling variants name the same variable family
    # (prod14-d): FOO.TOKEN / FOO-TOKEN / FOO_TOKEN_ /
    # FOO_TOKEN2 are the token variable however the
    # separator or trailing digit is spelled, so judge
    # the canonical underscore form.  VIRTUAL_ENV is a
    # toolchain home a lane names deliberately and stays
    # keepable despite the _ENV family below.
    upper = re.sub(r"[^A-Z0-9]+", "_", upper).strip("_")
    if upper in _CODE_LOADING_VARS:
        # Exact names first (prod15-d): PS4 is the prompt
        # variable itself, and the digit-strip below
        # judged it as PS and let extra_keep resurrect it.
        return True
    if upper in ("SERVER_ADDRESS", "BIND_ADDRESS",
                 "LISTEN_ADDRESS", "XDG_RUNTIME_DIR",
                 # Named toolchain roots a lane keeps
                 # deliberately (suite58-b): the prod21-d
                 # _PREFIX/_ROOT locator families claimed
                 # them exactly as *_ADDRESS claimed the
                 # listen address above.  The exemption
                 # is named only -- generic *_ROOT/
                 # *_PREFIX stay blocked below, and the
                 # exact-blocked DOTNET_ROOT/
                 # GCC_EXEC_PREFIX/PERL_LOCAL_LIB_ROOT/
                 # SDKROOT returned True above.
                 "ANDROID_SDK_ROOT", "ANDROID_NDK_ROOT",
                 "VCPKG_ROOT", "CONDA_PREFIX",
                 "MAMBA_ROOT_PREFIX", "PYENV_ROOT",
                 "RBENV_ROOT", "NODENV_ROOT"):
        # A listen/bind address names the socket a lane
        # chose, not the principal (prod15-d); the
        # *_ADDRESS identity family below must not claim
        # it, exactly like VIRTUAL_ENV and the _ENV family.
        return False
    upper = re.sub(r"(_[A-Z]+)\d+$", r"\1", upper)
    # Digit-spelled segments name the same family
    # (prod16-d): SAML2_IDP/OAUTH2/CLIENT_ID2/TOKEN2
    # are the SAML/OAuth/client-id/token variables
    # however numbered, exactly like the trailing
    # digit strip above.  Exact names (PS4) already
    # returned; toolchain homes carry no such segment.
    upper = re.sub(r"([A-Z])\d+(?=_|$)", r"\1", upper)
    if "_" not in upper:
        upper = re.sub(r"([A-Z])\d+$", r"\1", upper)
        if upper in ("TOKEN", "SECRET", "PASSWORD",
                     "PASSWD", "PASSPHRASE", "PASSCODE",
                     "CREDENTIAL", "CREDENTIALS", "AUTH",
                     "BEARER", "SESSION", "COOKIE",
                     "APIKEY", "PRIVATE", "DSN", "JWT",
                     "OTP", "PIN", "SSN", "IBAN", "HMAC",
                     "NONCE", "LICENSE", "SERIAL",
                     "TERMINAL", "CONTEXT", "DOCKER",
                     "GIT", "ASKPASS", "DATABASE", "DB",
                     "REDIS", "MONGO", "SMTP", "MAIL",
                     "VPN", "WIFI", "SSID", "ENV",
                     "ENVIRONMENT",
                     # Bare identity/auth/service names
                     # (prod15-d) state the principal or
                     # context with no prefix for the
                     # suffix families to catch.
                     "PASSPORT", "AADHAAR", "PAN", "VOTER",
                     "DOB", "PHONE", "MOBILE", "EMAIL",
                     "ADDRESS", "SALARY", "IFSC", "UPI",
                     "WALLET", "IMEI", "IMSI", "MAC",
                     "SIM", "PUK", "ESIM", "CHASSIS",
                     "ENGINE", "VEHICLE", "REGISTRATION",
                     "GSTIN", "TAN", "CIN", "UAN", "DEMAT",
                     "FOLIO", "CHEQUE", "FINGERPRINT",
                     "BIOMETRIC", "BLOOD", "MEDICAL",
                     "PATIENT", "INSURANCE", "POLICY",
                     "CLAIM", "LOAN", "CREDIT", "DEBIT",
                     "CUSTOMER", "EMPLOYEE", "STUDENT",
                     "OAUTH", "SAML", "SSO", "LDAP",
                     "KERBEROS", "RADIUS", "SNMP",
                     "COMMUNITY", "VNC", "RDP", "FTP",
                     "SFTP", "MODEM", "DNS", "WIREGUARD",
                     "OPENVPN", "IPSEC", "CSRF", "XSRF",
                     "REFRESH", "ACCESS", "HINT",
                     "SECURITY", "MASTER", "DECRYPTION",
                     "WPA", "PSK", "KUBERNETES", "KUBE",
                     "HELM", "TERRAFORM", "ANSIBLE",
                     "JENKINS", "GITLAB", "GITHUB",
                     "SLACK", "DISCORD", "TELEGRAM",
                     "WHATSAPP", "TWILIO", "STRIPE",
                     "PAYPAL", "AWS", "AZURE", "GCP",
                     "GOOGLE", "FIREBASE", "SUPABASE",
                     "POSTGRES", "MYSQL", "KAFKA",
                     "RABBITMQ", "ELASTIC", "CASSANDRA",
                     "DYNAMODB", "MEMCACHED", "NGINX",
                     "APACHE", "TOMCAT", "SAP",
                     "SALESFORCE", "HUBSPOT", "ZENDESK",
                     "CHAT", "BOT", "LOCATION", "GPS",
                     "HEALTH", "DIAGNOSIS",
                     "PRESCRIPTION", "DOCTOR", "TEACHER",
                     "MANAGER", "DEPARTMENT", "BONUS",
                     "TAX", "PAYROLL",
                     # prod16-d bare identity/location.
                     "ICCID", "CITY", "STATE", "COUNTRY",
                     "PINCODE", "AGE", "GENDER",
                     "NATIONALITY", "ATTENDANCE",
                     "RATING", "TOWN", "DISTRICT",
                     "STREET", "VILLAGE", "BUILDING",
                     "HOUSE", "FLAT", "ROOM", "SEAT",
                     "TRAIN", "KIN", "HANDLE", "COORDS",
                     "DN", "IDP",
                     # prod17-d bare identity/health/
                     # financial names.
                     "INCOME", "RELIGION", "CASTE",
                     "HEIGHT", "WEIGHT", "ALLERGY",
                     "MEDICATION", "BENEFICIARY",
                     "MAIDEN", "PET", "EMPLOYER",
                     "SUPPLIER", "BIC", "TIN", "EIN",
                     "NOMINEE",
                     # prod18-d bare identity/health/
                     # financial names.
                     "WAGES", "PENSION", "VAT", "SPOUSE", "GUARDIAN", "SIBLING", "OCCUPATION", "EMPLOYMENT", "DISABILITY", "ETHNICITY", "RACE", "PRONOUNS", "BMI", "CHOLESTEROL", "GLUCOSE", "VACCINE", "HOSPITAL", "PREMIUM", "DEDUCTIBLE", "MORTGAGE", "DEBT", "BANKRUPTCY", "FICO", "DEGREE", "GPA", "VIN", "EPF", "PRAN", "VPA", "CIF", "VISA", "CITIZENSHIP", "FATHER", "MOTHER", "CHILDREN", "PARTNER", "THERAPY", "PREGNANCY", "HIV", "DOSAGE", "LEASE", "RENT", "ALLOWANCE", "STIPEND", "SCHOLARSHIP", "TUITION", "FEES", "BALANCE", "SAVINGS", "INVESTMENT", "DIVIDEND", "PAYSLIP", "SWIFT", "MICR", "GST", "ESIC", "NPS", "PPF", "EMI", "CTC", "HRA", "LATITUDE", "LONGITUDE",
                     # prod19-d bare identity/health/
                     # financial names.
                     "BIRTHPLACE", "HOMETOWN", "MARITAL", "DIVORCED", "WIDOW", "WIDOWER", "ASTHMA", "DIABETES", "CANCER", "SURGERY", "DEPRESSION", "ANXIETY", "ADDICTION", "SMOKING", "ALCOHOL", "EXPENSES", "OVERDRAFT", "ARREARS", "KYC", "DEPENDENT", "HOUSEHOLD", "ROLL", "MARKSHEET", "TRANSCRIPT", "CGPA", "PERCENTILE", "HOSTEL", "COUSIN", "UNCLE", "AUNT", "NEPHEW", "NIECE", "GRANDPARENT", "GRANDFATHER", "GRANDMOTHER", "WIFE", "HUSBAND", "DAUGHTER", "SON", "BROTHER", "SISTER", "FAMILY", "RELATIVE", "SYMPTOMS", "TREATMENT", "IMMUNIZATION", "MENSTRUAL", "FERTILITY", "INSULIN", "DIALYSIS", "CHEMOTHERAPY", "BIOPSY", "PROGNOSIS", "REMISSION", "FORECLOSURE", "GARNISHMENT", "LIEN", "ESCROW", "ANNUITY", "ROYALTIES", "COMMISSION", "OVERTIME", "GRATUITY", "PROVIDENT", "SEVERANCE", "UNEMPLOYMENT", "WELFARE", "INHERITANCE", "TESTAMENT", "PROBATE", "COORDINATES", "ALTITUDE", "DNA", "GENOME", "GENOTYPE", "BLOODTYPE", "BLOODPRESSURE", "HEARTRATE", "PULSE", "HEMOGLOBIN", "CREATININE", "BILIRUBIN", "PLATELET",
                     # prod20-d bare identity/health/
                     # financial names.
                     "TRIBE", "CLAN", "SUBCASTE", "MOTHERTONGUE", "NATIVELANGUAGE", "RETINA", "IRIS", "HANDWRITING", "PERMIT", "ADMISSION", "ENROLLMENT", "RESIDENCY", "DOMICILE", "QUALIFICATION", "MARKS", "GRADE", "THYROID", "HYPERTENSION", "EPILEPSY", "MIGRAINE", "ARTHRITIS", "HEPATITIS", "TUBERCULOSIS", "CHRONIC", "REHAB", "COUNSELLING", "COUNSELING", "PHARMACY", "SURGEON", "CLINIC", "XRAY", "ULTRASOUND", "ECG", "SUGAR", "KIDNEY", "LIVER", "LUNG", "DENTAL", "VISION", "HEARING", "WHEELCHAIR", "SPECTACLES", "CONTRACEPTIVE", "FEVER", "DISEASE", "ILLNESS", "DISORDER", "INFECTION", "WAGE", "INCENTIVE", "REMITTANCE", "FOREX", "MUTUALFUND", "SHARES", "TRADING", "PORTFOLIO", "CAPITALGAINS", "TAXRETURN", "INVOICE", "BILLING", "PAYMENT", "REFUND", "CASHBACK", "TRANSACTION", "PASSBOOK", "INSTALLMENT", "INSTALMENT", "DEPOSIT", "BROKERAGE", "STAMPDUTY", "KHATA", "OUTSTANDING", "DUES", "NEFT", "RTGS", "IMPS", "BLOODGROUP", "MARITALSTATUS", "EMERGENCYCONTACT", "NEXTOFKIN", "CREDITCARD", "DEBITCARD", "RATIONCARD", "BANKACCOUNT", "SAVINGSACCOUNT", "CURRENTACCOUNT", "LOANACCOUNT", "DEMATACCOUNT", "MEDICALRECORD", "HEALTHRECORD", "PATIENTRECORD", "CRIMINALRECORD", "EMPLOYMENTRECORD", "INSURANCEPOLICY", "HEALTHPOLICY", "LIFEPOLICY", "MOTORPOLICY", "SALARYAMOUNT", "INCOMEAMOUNT", "LOANAMOUNT", "RENTAMOUNT", "PREMIUMAMOUNT", "RESPIRATORYRATE", "OXYGENLEVEL", "SUGARLEVEL", "CHOLESTEROLLEVEL", "ACCOUNTNUMBER", "CARDNUMBER", "PASSPORTNUMBER", "LICENCENUMBER", "LICENSENUMBER", "POLICYNUMBER", "CLAIMNUMBER", "VOTERID", "EMPLOYEEID", "STUDENTID", "HALLTICKET", "SEATNUMBER", "BIRTHDATE", "DEATHDATE", "WEDDINGDATE", "ANNIVERSARYDATE", "JOININGDATE", "RETIREMENTDATE", "ADMISSIONDATE", "CREDITLIMIT", "FAMILYNAME", "FATHERNAME", "MOTHERNAME", "SPOUSENAME", "CHILDNAME", "GUARDIANNAME",
                     # prod21-d bare identity/health/financial names.
                     "ANCESTRY", "ASSET", "LIABILITY", "EQUITIES", "ANCESTRIES", "LINEAGE", "GENEALOGY", "BLOODLINE", "FAITH", "DENOMINATION", "SECT", "AFFILIATION", "HANDICAP", "IMPAIRMENT", "COVID", "DENGUE", "MALARIA", "TYPHOID", "JAUNDICE", "ANEMIA", "HEARTBEAT", "SPO2", "GENETIC", "CHROMOSOME", "SYMPTOM", "TRANSPLANT", "VACCINATION", "ANTIBODY", "ANTIGEN", "HORMONE", "TESTOSTERONE", "ESTROGEN", "CORTISOL", "NETWORTH", "ASSETS", "LIABILITIES", "EQUITY", "CREDITSCORE", "CIBIL", "COLLATERAL", "GUARANTOR", "PROVIDENTFUND", "ENDOWMENT", "COPAY", "COMPENSATION", "ROYALTY", "HONORARIUM", "OCI", "ITIN", "UDYAM", "FSSAI", "SURVEYNUMBER", "PLOTNUMBER", "FLATNUMBER", "VEHICLENUMBER", "MACADDRESS", "DEVICEID", "VOICEPRINT", "SIGNATURE",
                     # prod22-d bare identity/health/financial names.
                     "MARRIAGE", "DIVORCE", "SEXUALITY", "ORIENTATION", "HERITAGE", "CREED", "WORSHIP", "POLITICAL", "IDEOLOGY", "ACTIVIST", "PROTEST", "MIGRATION", "REFUGEE", "ASYLUM", "ANCESTOR", "DESCENDANT", "ORPHAN", "DEPENDENTS", "BIRTHCERTIFICATE", "DRIVINGLICENCE", "DRIVINGLICENSE", "PHYSICIAN", "VIRUS", "BACTERIA", "PAIN", "WOUND", "INJURY", "FRACTURE", "MENSTRUATION", "MENOPAUSE", "ABORTION", "MENTAL", "BIPOLAR", "SCHIZOPHRENIA", "AUTISM", "ADHD", "DEMENTIA", "ALZHEIMER", "PARKINSON", "RESPIRATION", "CALORIES", "DIET", "NUTRITION", "ALLERGIES", "ECZEMA", "PSORIASIS", "TUMOR", "TUMOUR", "LEUKEMIA", "LYMPHOMA", "MELANOMA", "CARCINOMA", "PNEUMONIA", "BRONCHITIS", "SINUSITIS", "OSTEOPOROSIS", "INSOMNIA", "NICOTINE", "CANNABIS", "OPIOID", "QUARANTINE", "ISOLATION", "VENTILATOR", "OXYGEN", "RADIATION", "MRI", "CTSCAN", "EEG", "LABREPORT", "PATHOLOGY", "RADIOLOGY", "BLEEDING", "HOSPITALIZATION", "ICU", "REVENUE", "PROFIT", "TURNOVER", "BUDGET", "EXPENSE", "EXPENDITURE", "STOCK", "BOND", "WITHDRAWAL", "INTEREST", "TENURE", "EXPIRY", "RECEIPT", "CHARGEBACK", "DISPUTE", "FRAUD", "COVERAGE", "RETIREMENT", "CAPITAL", "VALUATION", "FUNDING", "GRANT", "SUBSIDY", "PROPERTY", "APARTMENT", "ZIPCODE", "ADOPTION", "SURROGACY", "INFERTILITY", "MISCARRIAGE", "STILLBIRTH", "LACTATION", "BREASTFEEDING", "PUBERTY", "OVULATION", "CONTRACEPTION", "SEXUALHEALTH", "SEXUALORIENTATION", "GENDERIDENTITY", "ETHNICORIGIN", "RACIALORIGIN", "NATIONALORIGIN", "PLACEOFBIRTH", "COUNTRYOFBIRTH", "RELIGIONSTATUS", "POLITICALAFFILIATION", "UNIONMEMBERSHIP", "VOTERREGISTRATION", "POSTCODE", "GEOLOCATION", "GUARDIANSHIP", "CUSTODY", "ALIMONY", "CHILDSUPPORT", "CRIMINALHISTORY", "CONVICTION", "PROBATION", "PAROLE", "LITIGATION", "LAWSUIT", "IMMIGRATIONSTATUS", "DEPORTATION", "WORKPERMIT", "RESIDENCEPERMIT", "LIVINGWILL", "POWEROFATTORNEY", "ORGANDONOR", "HIVSTATUS", "IMMUNISATION", "CONTACTTRACING", "ANAESTHESIA", "ANESTHESIA", "REHABILITATION", "PTSD", "EATINGDISORDER", "MEDICALHISTORY", "FAMILYHISTORY", "BLOODSUGAR", "HBA1C", "LIPIDPROFILE", "FERRITIN", "HAEMOGLOBIN", "PLATELETCOUNT", "KIDNEYFUNCTION", "LIVERFUNCTION", "BONEDENSITY", "SLEEPDURATION", "STEPCOUNT", "BLOODOXYGEN", "BODYTEMPERATURE", "PAINSCORE", "SUBSTANCEUSE", "SMOKINGSTATUS", "ALCOHOLUSE", "INSOLVENCY", "EVICTION", "AMOUNTDUE", "OUTSTANDINGBALANCE", "LOANBALANCE", "MORTGAGEBALANCE", "INTERESTRATE", "SALARYSLIP", "GROSSPAY", "NETPAY", "HOUSEHOLDINCOME", "ANNUALINCOME", "MONTHLYINCOME", "PROPERTYVALUE", "SUMASSURED", "CLAIMAMOUNT", "SHAREHOLDING", "CRYPTOBALANCE", "WALLETBALANCE", "SEEDPHRASE", "MAIDENNAME", "DEADNAME", "CHOSENNAME", "LEGALNAME", "BIRTHNAME", "PREFERREDNAME", "STEPPARENT", "FOSTERCARE", "FOSTERPARENT", "HALFSIBLING", "MENTALHEALTH", "SELFHARM", "SUICIDALTHOUGHTS", "OVERDOSE", "BLOODDONOR", "MENSTRUALCYCLE", "CYCLETRACKING", "FERTILITYTREATMENT", "IVFSTATUS", "SPERMDONOR", "EGGDONOR", "GENETICTEST", "DNARESULT", "ANCESTRYRESULT", "CREDITCARDBALANCE", "MINIMUMPAYMENT", "REPOSSESSION", "WAGEGARNISHMENT", "BANKRUPTCYSTATUS", "FORECLOSURESTATUS", "TAXLIEN", "CHILDCARECOST", "ALIMONYAMOUNT", "PENSIONAMOUNT", "RETIREMENTBALANCE", "SUPERANNUATION", "EPFBALANCE", "PPFBALANCE", "NPSBALANCE", "MUTUALFUNDBALANCE", "DEMATBALANCE", "HOMELOANBALANCE", "CARLOANBALANCE", "PERSONALLOANBALANCE", "STUDENTLOANBALANCE", "EDUCATIONLOANBALANCE", "GOLDLOANBALANCE", "CREDITUTILISATION", "CREDITUTILIZATION", "DEBTTOINCOME", "NETWORTHAMOUNT", "HOUSEHOLDDEBT", "TOTALDEBT", "TOTALASSETS", "TAKEHOMEPAY", "COSTTOCOMPANY", "CTCAMOUNT", "BONUSAMOUNT", "INCENTIVEAMOUNT", "STOCKOPTIONS", "RSUGRANT", "ESOPGRANT", "VESTINGSCHEDULE", "HOMEADDRESS", "WORKADDRESS", "SCHOOLADDRESS", "CURRENTLOCATION", "LIVELOCATION", "GPSCOORDINATES", "TRAVELHISTORY", "LOCATIONHISTORY", "BROWSINGHISTORY", "SEARCHHISTORY", "PURCHASEHISTORY", "ORDERHISTORY", "CALLHISTORY", "MESSAGEHISTORY", "CHATHISTORY", "EMAILADDRESS", "PHONENUMBER", "MOBILENUMBER", "WHATSAPPNUMBER", "TELEGRAMHANDLE", "INSTAGRAMHANDLE", "SOCIALHANDLE", "DATEOFDEATH", "CAUSEOFDEATH", "DEATHCERTIFICATE", "MARRIAGECERTIFICATE", "DIVORCEDECREE", "ADOPTIONCERTIFICATE", "CITIZENSHIPSTATUS", "RESIDENCYSTATUS", "VISASTATUS", "PASSPORTSTATUS", "VACCINATIONSTATUS", "COVIDSTATUS", "TESTRESULT", "LABRESULT", "SCANRESULT", "BIOPSYRESULT", "PATHOLOGYREPORT", "DISCHARGESUMMARY", "SURGERYDATE", "DIAGNOSISCODE", "ICDCODE", "TREATMENTPLAN", "MEDICATIONLIST", "PRESCRIPTIONLIST", "ALLERGYLIST", "HEALTHCONDITION", "CHRONICCONDITION", "DISABILITYSTATUS", "CAREGIVERSTATUS", "DEPENDENTSTATUS", "HOUSEHOLDSIZE", "FAMILYSIZE", "NUMBEROFCHILDREN", "CHILDRENCOUNT", "MARITALHISTORY", "RELATIONSHIPSTATUS", "DATINGHISTORY", "SEXUALHISTORY", "PARTNERCOUNT", "CRIMINALCHARGE", "ARRESTRECORD", "COURTCASE", "CASESTATUS", "BAILAMOUNT", "SENTENCELENGTH", "PRISONRECORD", "JAILRECORD", "POLICERECORD", "FIRNUMBER", "COMPLAINTNUMBER", "POLITICALPARTY", "PARTYMEMBERSHIP", "RELIGIOUSBELIEF", "CASTECERTIFICATE", "GOTRA", "HOROSCOPE", "KUNDLI", "BIRTHCHART", "ZODIACSIGN", "MOTHERSNAME", "FATHERSNAME", "NOMINEENAME", "BENEFICIARYNAME", "BIRTHCITY", "BIRTHCOUNTRY", "SKINCOLOR", "EYECOLOR", "HAIRCOLOR", "FACEID", "RETINASCAN", "IRISSCAN", "PALMPRINT", "DNAPROFILE", "AADHAARNUMBER", "PANNUMBER", "BIRTHWEIGHT", "BIRTHHEIGHT", "HEIGHTCM", "WEIGHTKG", "GLUCOSELEVEL", "RADIOTHERAPY", "TRANSPLANTSTATUS", "IMPLANT", "PACEMAKER", "HEARINGAID", "VISUALIMPAIRMENT", "HEARINGLOSS", "MOBILITYAID", "REHABSTATUS", "SOBRIETYDATE", "DRUGUSE", "PREGNANCYSTATUS", "DUEDATE", "GESTATIONALAGE", "FERTILITYSTATUS", "ABORTIONHISTORY", "HEPATITISSTATUS", "DIABETESSTATUS", "ASTHMASTATUS", "SEIZUREHISTORY", "STROKEHISTORY", "HEARTATTACK", "CANCERSTATUS", "BANKBALANCE", "ACCOUNTBALANCE", "CASHBALANCE", "SAVINGSBALANCE", "FIXEDDEPOSIT", "RECURRINGDEPOSIT", "OVERDRAFTLIMIT", "EMIAMOUNT", "PRINCIPALAMOUNT", "INSURANCEPREMIUM", "POLICYAMOUNT", "DEDUCTIBLEAMOUNT", "COPAYAMOUNT", "TAXAMOUNT", "TAXREFUND", "TDSAMOUNT", "GSTAMOUNT", "RECEIVABLES", "PAYABLES", "PROFITMARGIN", "REVENUEAMOUNT", "EXPENSEAMOUNT", "WAGEAMOUNT", "HOURLYWAGE", "COMMISSIONAMOUNT", "ROYALTYAMOUNT", "DIVIDENDAMOUNT", "CAPITALGAIN", "CAPITALLOSS", "PORTFOLIOVALUE", "NATIONALINSURANCE", "SOCIALINSURANCE", "TAXIDNUMBER", "PARTNERNAME", "ARRESTHISTORY", "CONVICTIONHISTORY", "PROBATIONSTATUS", "HBA1CLEVEL", "INSULINDOSE", "MENTALHEALTHSTATUS", "DEPRESSIONSTATUS", "ANXIETYSTATUS", "BIPOLARSTATUS", "PTSDSTATUS", "ADDICTIONSTATUS", "STDSTATUS", "GENETICTESTRESULT", "DNASEQUENCE", "MORTGAGEAMOUNT", "SWIFTCODE", "IFSCCODE", "UPIPIN", "ATMPIN", "MONTHLYSALARY", "GRATUITYAMOUNT", "VOTERIDNUMBER", "EMPLOYEEIDNUMBER", "STUDENTIDNUMBER", "PATIENTIDNUMBER", "MEMBERIDNUMBER", "CUSTOMERIDNUMBER", "PASSPORTEXPIRYDATE", "VISANUMBER", "GREENCARDNUMBER", "WORKAUTHORIZATION", "BLOODPRESSURELEVEL", "THYROIDLEVEL", "VITAMINDLEVEL", "EPILEPSYSTATUS", "HEARTHISTORY", "SURGERYHISTORY", "ALLERGYHISTORY", "BANKACCOUNTNUMBER", "DEBITLIMIT", "FIXEDDEPOSITAMOUNT", "RECURRINGDEPOSITAMOUNT", "MUTUALFUNDVALUE", "ANNUALSALARY", "DAILYWAGE", "LEASEAMOUNT", "SECURITYDEPOSITAMOUNT", "MAINTENANCECHARGE", "FATHERBIRTHDATE", "MOTHERBIRTHDATE", "HOMEADDRESSLINE", "PERMANENTADDRESS", "CORRESPONDENCEADDRESS", "PHONENUMBERVALUE", "MOBILENUMBERVALUE", "EMAILADDRESSVALUE", "PERSONALEMAIL", "OFFICIALEMAIL", "FINGERPRINTDATA", "FACEDATA", "IRISDATA", "RETINADATA", "PALMDATA", "GAITDATA", "GENETICMARKER", "CHROMOSOMECOUNT", "KARYOTYPE", "BLOODGROUPVALUE", "MENTALHEALTHDIAGNOSIS", "PSYCHIATRICDIAGNOSIS", "THERAPYHISTORY", "COUNSELLINGHISTORY", "SUBSTANCEHISTORY", "SMOKINGHISTORY", "DRINKINGHISTORY", "COURTRECORD", "TAXRETURNINCOME", "TAXABLEINCOME", "DIVIDENDINCOME", "RENTALINCOME", "PROVIDENTFUNDAMOUNT", "GRATUITYSTATUS", "BIRTHREGISTRATIONNUMBER", "DEATHREGISTRATIONNUMBER", "MARRIAGEREGISTRATIONNUMBER", "ADOPTIONRECORDNUMBER", "CITIZENSHIPNUMBER", "NATURALIZATIONNUMBER", "IMMIGRATIONNUMBER", "ALIENREGISTRATIONNUMBER", "ASYLUMCASENUMBER", "WORKPERMITNUMBER", "RESIDENCEPERMITNUMBER", "VEHICLEREGISTRATIONNUMBER", "CHASSISNUMBER", "ENGINENUMBER", "SIMNUMBER", "IMEINUMBER", "ICCIDNUMBER", "DEVICEFINGERPRINT", "ADVERTISINGIDVALUE", "BLOODOXYGENLEVEL", "OXYGENSATURATION", "BODYMASSINDEX", "TRIGLYCERIDELEVEL", "BLOODSUGARLEVEL", "FASTINGGLUCOSELEVEL", "CREATININELEVEL", "HEMOGLOBINLEVEL", "TESTOSTERONELEVEL", "CORTISOLLEVEL", "OVULATIONDATE", "LASTPERIODDATE", "PREGNANCYTESTRESULT", "TUBERCULOSISSTATUS", "COVIDTESTRESULT", "VACCINEDOSEDATE", "BLOODDONATIONDATE", "EYESIGHTPOWER", "SPECTACLEPOWER", "DENTALRECORD", "DIALYSISSTATUS", "CHEMOTHERAPYSTATUS", "INSULINPUMPSETTING", "PACEMAKERSETTING", "CPAPSETTING", "CREDITCARDLIMIT", "CARDOUTSTANDING", "LOANOUTSTANDING", "PRINCIPALOUTSTANDING", "MATURITYAMOUNT", "SURRENDERVALUE", "NAVVALUE", "UNITSHELD", "SHARESHELD", "RENTALDEPOSIT", "ADVANCERENT", "PROPERTYTAXAMOUNT", "STAMPDUTYAMOUNT", "BROKERAGEAMOUNT", "GSTNUMBER", "VATNUMBER", "EINNUMBER", "TINNUMBER", "TANNUMBER", "UDYAMNUMBER", "FSSAINUMBER", "TRADELICENCENUMBER", "MICRCODE", "LOANACCOUNTNUMBER", "DEMATACCOUNTNUMBER", "TRADINGACCOUNTNUMBER", "MUTUALFUNDFOLIONUMBER", "INSURANCEPOLICYNUMBER", "HEALTHPOLICYNUMBER", "PENSIONACCOUNTNUMBER", "UANNUMBER", "PRANNUMBER", "DRIVINGLICENCENUMBER", "NHSNUMBER", "MEDICARENUMBER", "MEDICAIDNUMBER", "HEALTHINSURANCENUMBER", "CLAIMNUMBERVALUE", "POLICYHOLDERNAME", "PASSPORTISSUEDATE", "PASSPORTISSUEPLACE", "VISACATEGORY", "VISASPONSORNAME", "RESIDENCEADDRESSVALUE", "TEMPORARYADDRESS", "NATIVEPLACE", "ANCESTRALVILLAGE", "FAMILYORIGIN", "TRIBENAME", "CLANNAME", "SUBCASTENAME", "RELIGIONNAME", "DENOMINATIONNAME", "PARISHNAME", "MEMBERSHIPNUMBER", "VOTERCARDNUMBER", "ELECTIONIDNUMBER", "RATIONCARDNUMBER", "AYUSHMANCARDNUMBER", "ABHANUMBER", "HEALTHIDNUMBER", "BLOODPRESSUREDIASTOLIC", "BLOODPRESSURESYSTOLIC", "PULSERATEVALUE", "BODYWEIGHTVALUE", "BODYHEIGHTVALUE", "WAISTCIRCUMFERENCE", "HIPCIRCUMFERENCE", "LDLLEVEL", "HDLLEVEL", "URICACIDLEVEL", "BILIRUBINLEVEL", "ALBUMINLEVEL", "CALCIUMLEVEL", "SODIUMLEVEL", "POTASSIUMLEVEL", "MAGNESIUMLEVEL", "IRONLEVEL", "TSHLEVEL", "HCGLEVEL", "PROLACTINLEVEL", "ESTROGENLEVEL", "PROGESTERONELEVEL", "SPERMCOUNTVALUE", "PAPSMEARRESULT", "MAMMOGRAMRESULT", "COLONOSCOPYRESULT", "ENDOSCOPYRESULT", "ULTRASOUNDRESULT", "XRAYRESULT", "CTSCANRESULT", "MRISCANRESULT", "ECGRESULT", "EEGRESULT", "SPIROMETRYRESULT", "AUDIOMETRYRESULT", "ALLERGYTESTRESULT", "BLOODCULTURERESULT", "URINECULTURERESULT", "DENGUETESTRESULT", "MALARIATESTRESULT", "HIVTESTRESULT", "HPVTESTRESULT", "VACCINEBATCHNUMBER", "DOCTORREGISTRATIONNUMBER", "HOSPITALREGISTRATIONNUMBER", "INSURANCECLAIMAMOUNT", "CLAIMSETTLEMENTAMOUNT", "PREMIUMPAIDAMOUNT", "POLICYRENEWALDATE", "SUMINSUREDVALUE", "LOANINTERESTRATE", "EMIDUEDATE", "CREDITCARDEXPIRYDATE", "DEBITCARDEXPIRYDATE", "CARDHOLDERNAMEVALUE", "CVVNUMBERVALUE", "PINNUMBERVALUE", "OTPNUMBERVALUE", "BANKBRANCHNAME", "BANKBRANCHCODE", "ACCOUNTOPENINGDATE", "NOMINEERELATION", "SALARYACCOUNTNUMBER", "CURRENTACCOUNTNUMBER", "SAVINGSACCOUNTNUMBER", "NROACCOUNTNUMBER", "NREACCOUNTNUMBER", "LOANAGREEMENTNUMBER", "MORTGAGEDEEDNUMBER", "PROPERTYREGISTRATIONNUMBER", "KHATANUMBERVALUE", "PLOTNUMBERVALUE", "FLATNUMBERVALUE", "ELECTRICITYCONSUMERNUMBER", "GASCONSUMERNUMBER", "BROADBANDACCOUNTNUMBER", "DTHACCOUNTNUMBER", "VEHICLEINSURANCENUMBER", "DRIVINGLICENCEEXPIRY", "AADHAARVIDNUMBER", "VIRTUALIDNUMBER", "MASKEDAADHAARNUMBER",
                     # prod30-d identity/health/
                     # financial stems.
                     "AADHAARADDRESSVALUE", "AADHAARMOBILENUMBER", "AADHAARPHOTOVALUE", "AADHAARPHOTOFILE", "PANPHOTOFILE", "PASSPORTPHOTOFILE", "VOTERPHOTOFILE", "AADHAARSCANVALUE", "PANSCANVALUE", "PASSPORTSCANVALUE", "AADHAARIMAGEVALUE", "PANIMAGEVALUE", "PASSPORTIMAGEVALUE", "AADHAARPDFVALUE", "PANPDFVALUE", "FATHERSIGNATUREVALUE", "MOTHERSIGNATUREVALUE", "SPOUSESIGNATUREVALUE", "CHILDSIGNATUREVALUE", "GUARDIANSIGNATUREVALUE", "NOMINEESIGNATUREVALUE", "FATHERTHUMBPRINTVALUE", "MOTHERTHUMBPRINTVALUE", "SPOUSETHUMBPRINTVALUE", "FATHERFINGERPRINTVALUE", "MOTHERFINGERPRINTVALUE", "GRANDFATHERAADHAARNUMBER", "GRANDMOTHERAADHAARNUMBER", "BROTHERAADHAARNUMBER", "SISTERAADHAARNUMBER", "UNCLEAADHAARNUMBER", "AUNTAADHAARNUMBER", "GRANDFATHERPANNUMBER", "GRANDMOTHERPANNUMBER", "BROTHERPANNUMBER", "SISTERPANNUMBER", "GRANDFATHERMOBILENUMBER", "GRANDMOTHERMOBILENUMBER", "BROTHERMOBILENUMBER", "SISTERMOBILENUMBER", "GRANDFATHERDATEOFBIRTH", "GRANDMOTHERDATEOFBIRTH", "BROTHERDATEOFBIRTH", "SISTERDATEOFBIRTH", "WIFEAADHAARNUMBER", "HUSBANDAADHAARNUMBER", "WIFEPANNUMBER", "HUSBANDPANNUMBER", "WIFEMOBILENUMBER", "HUSBANDMOBILENUMBER", "DAUGHTERAADHAARNUMBER", "SONAADHAARNUMBER", "DAUGHTERPANNUMBER", "SONPANNUMBER", "HOMEADDRESSVALUE", "PERMANENTADDRESSVALUE", "CURRENTADDRESSVALUE", "CORRESPONDENCEADDRESSVALUE", "OFFICEADDRESSVALUE", "WORKADDRESSVALUE", "NATIVEADDRESSVALUE", "VILLAGEADDRESSVALUE", "DISTRICTADDRESSVALUE", "PINCODEVALUE", "POSTALCODEVALUE", "ZIPCODEVALUE", "AREACODEVALUE", "LATITUDEVALUEVALUE", "LONGITUDEVALUEVALUE", "GPSCOORDINATESVALUE", "LOCATIONHISTORYVALUE", "TRAVELHISTORYVALUE", "BROWSINGHISTORYVALUE", "SEARCHHISTORYVALUE", "CALLHISTORYVALUE", "CHATHISTORYVALUE", "MESSAGEHISTORYVALUE", "CONTACTLISTVALUE", "PHOTOLIBRARYVALUE", "VIDEOLIBRARYVALUE", "FASTINGBLOODSUGARVALUE", "RANDOMBLOODSUGARVALUE", "HBA1CRESULTVALUE", "CHOLESTEROLRESULTVALUE", "TRIGLYCERIDERESULTVALUE", "CREATININERESULTVALUE", "UREARESULTVALUE", "BILIRUBINRESULTVALUE", "ALBUMINRESULTVALUE", "PLATELETRESULTVALUE", "HEMOGLOBINRESULTVALUE", "WBCRESULTVALUE", "POTASSIUMRESULTVALUE", "MAGNESIUMRESULTVALUE", "CHLORIDERESULTVALUE", "FERRITINRESULTVALUE", "VITAMINDRESULTVALUE", "VITAMINB12RESULTVALUE", "THYROIDRESULTVALUE", "PROGESTERONERESULTVALUE", "TESTOSTERONERESULTVALUE", "PREGNANCYRESULTVALUE", "BLOODGROUPVALUE", "RHFACTORVALUE", "ALLERGYHISTORYVALUE", "MEDICALHISTORYVALUE", "SURGICALHISTORYVALUE", "FAMILYHISTORYVALUE", "DIAGNOSISVALUEVALUE", "PRESCRIPTIONVALUEVALUE", "MEDICATIONVALUEVALUE", "DOSAGEVALUEVALUE", "VACCINATIONVALUEVALUE", "COVIDVACCINEVALUE", "POLIOVACCINEVALUE", "HEPATITISVALUEVALUE", "MENTALHEALTHVALUE", "DEPRESSIONVALUEVALUE", "ANXIETYVALUEVALUE", "DISABILITYVALUEVALUE", "BLOODPRESSUREVALUE", "SYSTOLICVALUEVALUE", "DIASTOLICVALUEVALUE", "PULSERATEVALUE", "HEARTRATEVALUEVALUE", "OXYGENSATURATIONVALUE", "SPO2VALUEVALUE", "BODYMASSINDEXVALUE", "HEIGHTVALUEVALUE", "WEIGHTVALUEVALUE", "WAISTVALUEVALUE", "SAVINGSACCOUNTBALANCEVALUE", "SALARYACCOUNTBALANCEVALUE", "JOINTACCOUNTBALANCEVALUE", "NRIACCOUNTBALANCEVALUE", "FCNRBALANCEVALUE", "RECURRINGDEPOSITVALUE", "FIXEDDEPOSITVALUE", "DEMATBALANCEVALUE", "TRADINGBALANCEVALUE", "CRYPTOBALANCEVALUE", "WALLETBALANCEVALUE", "PAYTMBALANCEVALUE", "PHONEPEBALANCEVALUE", "GPAYBALANCEVALUE", "CREDITCARDOUTSTANDINGVALUE", "CREDITCARDDUEVALUE", "MINIMUMDUEVALUE", "TOTALDUEVALUE", "OVERDRAFTLIMITVALUE", "CASHCREDITLIMITVALUE", "PERSONALLOANBALANCEVALUE", "HOMELOANBALANCEVALUE", "CARLOANBALANCEVALUE", "EDUCATIONLOANBALANCEVALUE", "GOLDLOANBALANCEVALUE", "BUSINESSLOANBALANCEVALUE", "AGRICULTURELOANVALUE", "KISANLOANVALUE", "MUDRALOANVALUE", "STARTUPLOANVALUE", "MONTHLYINCOMEVALUE", "ANNUALINCOMEVALUE", "FAMILYINCOMEVALUE", "HOUSEHOLDINCOMEVALUE", "RENTALINCOMEVALUE", "BUSINESSINCOMEVALUE", "AGRICULTUREINCOMEVALUE", "PENSIONINCOMEVALUE", "INTERESTINCOMEVALUE", "DIVIDENDINCOMEVALUE", "CAPITALGAINVALUE", "TAXABLEINCOMEVALUE", "NETWORTHVALUEVALUE", "ASSETVALUEVALUE", "LIABILITYVALUEVALUE", "PROPERTYVALUEVALUE", "LANDVALUEVALUE", "HOUSEVALUEVALUE", "VEHICLEVALUEVALUE", "JEWELLERYVALUEVALUE", "GOLDVALUEVALUE", "SILVERVALUEVALUE", "INSURANCECOVERVALUE", "SUMASSUREDVALUE", "MATURITYVALUEVALUE", "SURRENDERVALUEVALUE", "CLAIMAMOUNTVALUE", "CLAIMSTATUSVALUE", "STUDENTPERCENTAGEVALUE", "STUDENTPERCENTILEVALUE", "STUDENTRANKVALUE", "STUDENTDIVISIONVALUE", "STUDENTRESULTVALUE", "EXAMRESULTVALUE", "BOARDRESULTVALUE", "SEMESTERRESULTVALUE", "INTERNALMARKSVALUE", "PRACTICALMARKSVALUE", "THEORYMARKSVALUE", "VIVAMARKSVALUE", "ASSIGNMENTMARKSVALUE", "PROJECTMARKSVALUE", "ATTENDANCEPERCENTAGEVALUE", "SCHOLARSHIPAMOUNTVALUE", "FELLOWSHIPAMOUNTVALUE", "STIPENDAMOUNTVALUE", "HOSTELFEESVALUE", "TRANSPORTFEESVALUE", "LIBRARYFEESVALUE", "LABFEESVALUE", "ADMISSIONFEESVALUE", "DEVELOPMENTFEESVALUE", "EMPLOYEESALARYVALUE", "EMPLOYEECTCVALUE", "EMPLOYEEPFVALUE", "EMPLOYEEESIVALUE", "EMPLOYEETDSVALUE", "EMPLOYEEBONUSAMOUNTVALUE", "EMPLOYEEINCENTIVEVALUE", "EMPLOYEEALLOWANCEVALUE", "EMPLOYEEDEDUCTIONVALUE", "EMPLOYEENETPAYVALUE", "EMPLOYEEGROSSPAYVALUE", "EMPLOYEEBASICPAYVALUE", "EMPLOYEEHRAVALUE", "EMPLOYEEDAVALUE", "EMPLOYEETAVALUE", "COURTCASEVALUEVALUE", "FIRNUMBERVALUE", "POLICECASEVALUE", "LEGALNOTICEVALUE", "COURTORDERVALUE", "BAILAMOUNTVALUE", "FINEAMOUNTVALUE", "PENALTYAMOUNTVALUE", "CHALLANAMOUNTVALUE", "TRAFFICCHALLANVALUE", "VEHICLECHALLANVALUE", "AADHAARQRVALUE", "PANPHOTOVALUE", "PANQRVALUE", "PASSPORTPHOTOVALUE", "PASSPORTQRVALUE", "VOTERPHOTOVALUE", "DRIVINGLICENCEPHOTO", "BIRTHCERTIFICATEPHOTO", "MARRIAGECERTIFICATEPHOTO", "DEATHCERTIFICATEPHOTO", "CASTECERTIFICATEPHOTO", "INCOMECERTIFICATEPHOTO", "DOMICILECERTIFICATEPHOTO", "RESIDENCECERTIFICATEPHOTO", "MIGRATIONCERTIFICATEPHOTO", "TRANSFERCERTIFICATEPHOTO", "CHARACTERCERTIFICATEPHOTO", "ADOPTIONCERTIFICATEPHOTO", "DIVORCEDECREEPHOTO", "FATHERPHOTOVALUE", "MOTHERPHOTOVALUE", "SPOUSEPHOTOVALUE", "CHILDPHOTOVALUE", "GUARDIANPHOTOVALUE", "NOMINEEPHOTOVALUE", "BENEFICIARYPHOTOVALUE", "EMERGENCYCONTACTPHOTO", "NEXTOFKINPHOTO", "SIBLINGPHOTOVALUE", "FATHERAADHAARNUMBER", "MOTHERAADHAARNUMBER", "SPOUSEAADHAARNUMBER", "CHILDAADHAARNUMBER", "GUARDIANAADHAARNUMBER", "NOMINEEAADHAARNUMBER", "FATHERPANNUMBER", "MOTHERPANNUMBER", "SPOUSEPANNUMBER", "CHILDPANNUMBER", "GUARDIANPANNUMBER", "NOMINEEPANNUMBER", "FATHERPASSPORTNUMBER", "MOTHERPASSPORTNUMBER", "SPOUSEPASSPORTNUMBER", "CHILDPASSPORTNUMBER", "FATHERMOBILENUMBER", "MOTHERMOBILENUMBER", "SPOUSEMOBILENUMBER", "CHILDMOBILENUMBER", "GUARDIANMOBILENUMBER", "NOMINEEMOBILENUMBER", "FATHEREMAILADDRESS", "MOTHEREMAILADDRESS", "SPOUSEEMAILADDRESS", "CHILDEMAILADDRESS", "GUARDIANEMAILADDRESS", "NOMINEEEMAILADDRESS", "FATHERDATEOFBIRTH", "MOTHERDATEOFBIRTH", "SPOUSEDATEOFBIRTH", "CHILDDATEOFBIRTH", "GUARDIANDATEOFBIRTH", "NOMINEEDATEOFBIRTH", "FATHERAGEVALUE", "MOTHERAGEVALUE", "SPOUSEAGEVALUE", "CHILDAGEVALUE", "HBA1CVALUEVALUE", "FASTINGINSULINVALUE", "POSTPRANDIALGLUCOSEVALUE", "BLOODSUGARVALUEVALUE", "BLOODUREAVALUE", "SODIUMVALUEVALUE", "CALCIUMVALUEVALUE", "PHOSPHORUSVALUE", "BICARBONATEVALUE", "GLOBULINVALUE", "SGPTVALUE", "BNPVALUE", "DDIMERVALUE", "LIPASEVALUE", "TSHVALUEVALUE", "FREET4VALUE", "PROLACTINVALUEVALUE", "ESTRADIOLVALUE", "AMHVALUE", "CORTISOLVALUEVALUE", "ALDOSTERONEVALUE", "INSULINVALUEVALUE", "GLUCAGONVALUE", "VITAMINB12VALUEVALUE", "IRONVALUEVALUE", "TRANSFERRINVALUE", "HOMOCYSTEINEVALUE", "HDLVALUEVALUE", "NONHDLVALUE", "LIPOPROTEINVALUE", "RBCVALUEVALUE", "HEMATOCRITVALUE", "LYMPHOCYTEVALUE", "EOSINOPHILVALUE", "RETICULOCYTEVALUE", "URINEGLUCOSEVALUE", "URINEPHVALUE", "URINERBCVALUE", "STOOLOCCULTVALUE", "SPUTUMCULTUREVALUE", "URINECULTUREVALUE", "HIVVALUEVALUE", "HCVVALUE", "DENGUENS1VALUE", "WIDALVALUE", "COVIDANTIGENVALUE", "INFLUENZAVALUE", "ANAVALUE", "RHEUMATOIDFACTORVALUE", "IGEVALUE", "IGAVALUE", "PSAVALUE", "CA125VALUE", "CA153VALUE", "BANKACCOUNTBALANCEVALUE", "CURRENTACCOUNTBALANCEVALUE", "LOANACCOUNTBALANCEVALUE", "DEBITCARDBALANCEVALUE", "UPIBALANCEVALUE", "MUTUALFUNDBALANCEVALUE", "NPSBALANCEVALUE", "EPFBALANCEVALUE", "CARLOANEMIVALUE", "EDUCATIONLOANEMIVALUE", "BUSINESSLOANEMIVALUE", "HOMELOANINTERESTVALUE", "PERSONALLOANINTERESTVALUE", "GOLDLOANINTERESTVALUE", "DEBITCARDLIMITVALUE", "NEFTLIMITVALUE", "IMPSLIMITVALUE", "POSLIMITVALUE", "ANNUALSALARYVALUE", "GROSSSALARYVALUE", "TAKEHOMESALARYVALUE", "BONUSVALUEVALUE", "COMMISSIONVALUEVALUE", "ALLOWANCEVALUEVALUE", "PFDEDUCTIONVALUE", "PROFESSIONALTAXVALUE", "MAINTENANCEVALUEVALUE", "WATERBILLVALUE", "BROADBANDBILLVALUE", "DTHBILLVALUE", "HEALTHPREMIUMVALUE", "MOTORPREMIUMVALUE", "HOMEPREMIUMVALUE", "TDSVALUEVALUE", "ADVANCETAXVALUE", "INCOMETAXVALUEVALUE", "STAMPDUTYVALUE", "SHAREQUANTITYVALUE", "MUTUALFUNDNAVVALUE", "BONDYIELDVALUE", "GOLDWEIGHTVALUE", "PROPERTYPRICEVALUE", "VEHICLELOANVALUE", "STUDENTMARKSVALUE", "STUDENTCGPAVALUE", "STUDENTGRADEVALUE", "STUDENTATTENDANCEVALUE", "TUITIONFEESVALUE", "EXAMFEESVALUE", "EMPLOYEEBONUSVALUE", "EMPLOYEELEAVEVALUE", "EMPLOYEEGRATUITYVALUE", "ADMITCARDNUMBER", "ADOPTIONCERTIFICATENUMBER", "AVAILABLECREDITVALUE", "B12LEVEL", "BANKSTATEMENTNUMBER", "BILLINGCYCLEVALUE", "BIOPSYREPORTNUMBER", "BIRTHCERTIFICATENUMBER", "BLOODDONORIDNUMBER", "BLOODRELATIONVALUE", "BLOODREPORTNUMBER", "CASTECERTIFICATENUMBER", "CHARACTERCERTIFICATENUMBER", "CHILDNAMEVALUE", "CLIENTIDNUMBERVALUE", "COLLEGEIDNUMBER", "CREATININEVALUEVALUE", "CREDITCARDSTATEMENTNUMBER", "CREDITLIMITAMOUNT", "CRPVALUE", "CTREPORTNUMBER", "CUSTOMERIDVALUE", "CUSTOMSBILLNUMBER", "DEATHCERTIFICATENUMBER", "DELIVERYCHALLANNUMBER", "DIAGNOSISNAMEVALUE", "DISABILITYPENSIONNUMBER", "DIVORCEDECREENUMBER", "DOMICILECERTIFICATENUMBER", "DOSAGEAMOUNTVALUE", "DRIVINGLICENCEADDRESS", "ECGREPORTNUMBER", "EEGREPORTNUMBER", "EMERGENCYCONTACTNAMEVALUE", "EMERGENCYCONTACTNUMBERVALUE", "EMPLOYEECODEVALUE", "EPICNUMBERVALUE", "ESICNUMBERVALUE", "ESRVALUE", "EWAYBILLNUMBER", "EXAMROLLNUMBER", "FACULTYIDNUMBER", "FASTINGGLUCOSEVALUE", "FERRITINVALUE", "FITNESSCERTIFICATENUMBER", "FOLATELEVEL", "FOREXCARDNUMBER", "FORM16NUMBER", "FORM26ASNUMBER", "GIFTDEEDNUMBER", "GRATUITYACCOUNTNUMBER", "GSTRETURNFILINGNUMBER", "GUARDIANNAMEVALUE", "HALLTICKETNUMBERVALUE", "HEMOGLOBINVALUE", "HOSPITALADMISSIONDATE", "HOSPITALDISCHARGEDATE", "HOSPITALUHIDNUMBER", "ICDCODEVALUE", "INCOMECERTIFICATENUMBER", "INSURANCECERTIFICATENUMBER", "INSURANCEPOLICYHOLDERNAME", "INTERESTCHARGEDVALUE", "INVOICENUMBERVALUE", "ITRACKNOWLEDGEMENTNUMBER", "KISANCREDITCARDNUMBER", "LABREPORTNUMBERVALUE", "LATEFEEVALUE", "LEASEAGREEMENTNUMBER", "LOANSTATEMENTNUMBER", "MARRIAGECERTIFICATENUMBER", "MEDICINENAMEVALUE", "MIGRATIONCERTIFICATENUMBER", "MINIMUMDUEVALUE", "MRIREPORTNUMBER", "NEXTOFKINNAMEVALUE", "OLDAGEPENSIONNUMBER", "OPERATIONNAMEVALUE", "ORGANDONORIDNUMBER", "OUTSTANDINGAMOUNTVALUE", "PANDATEOFBIRTH", "PANFATHERSNAME", "PASSPORTFATHERSNAME", "PASSPORTMOTHERSNAME", "PASSPORTSPOUSENAME", "PATIENTUHIDNUMBER", "PAYSLIPNUMBER", "PENSIONACCOUNTVALUE", "PFUANVALUE", "PLATELETCOUNTVALUE", "PMJAYCARDNUMBER", "POLLUTIONCERTIFICATENUMBER", "POSTPRANDIALVALUE", "POWEROFATTORNEYNUMBER", "PRESCRIPTIONIDNUMBER", "PROPERTYDOCUMENTNUMBER", "PURCHASEORDERNUMBER", "RATIONCARDHOLDERNAME", "RBCCOUNTVALUE", "REGISTRATIONCERTIFICATENUMBER", "RENTAGREEMENTNUMBER", "RESIDENCECERTIFICATENUMBER", "RESPIRATORYRATEVALUE", "ROUTEPERMITNUMBER", "SALARYSLIPNUMBER", "SALESDEEDNUMBER", "SALESORDERNUMBER", "SCANREPORTNUMBERVALUE", "SCHOLARSHIPIDNUMBER", "SHIPPINGBILLNUMBER", "SIBLINGNAMEVALUE", "SPO2VALUE", "SPOUSENAMEVALUE", "STAFFIDNUMBER", "STATEMENTDATEVALUE", "STUDENTROLLNUMBER", "SURGERYNAMEVALUE", "TDSRETURNFILINGNUMBER", "TOTALCHOLESTEROLVALUE", "TRANSFERCERTIFICATENUMBER", "TRAVELCARDNUMBER", "TRIGLYCERIDEVALUE", "ULTRASOUNDREPORTNUMBER", "UNIVERSITYROLLNUMBER", "UREAVALUE", "URINEREPORTNUMBER", "VEHICLEOWNERADDRESS", "VEHICLEOWNERNAME", "VEHICLEPERMITNUMBER", "VITAMINB12LEVEL", "VOTERADDRESSVALUE", "VOTERAGEVALUE", "WBCCOUNTVALUE", "WIDOWPENSIONNUMBER", "WILLDOCUMENTNUMBER", "XRAYREPORTNUMBER",
                     "FPATH", "VERCEL", "NETLIFY", "DYNO",
                     # prod22-d CI/service-context bare
                     # names exactly like the prefix
                     # families below (CIRCLECI/TRAVIS/
                     # APPVEYOR and kin name the build
                     # context with no suffix to catch).
                     "CIRCLECI", "TRAVIS", "APPVEYOR",
                     "BUILDKITE", "DRONE", "BITRISE",
                     "CODECOV", "SONAR", "BAMBOO",
                     "TEAMCITY", "CONCOURSE",
                     "SPINNAKER", "ARGO", "FLUX",
                     "TEKTON", "LESSHISTFILE"):
            return True
    if upper == "VIRTUAL_ENV":
        return False
    if upper in _CODE_LOADING_VARS:
        return True
    # Bare secret names (prod9-d): API_KEY/SECRET_KEY/
    # PRIVATE_KEY/ACCESS_KEY carry no prefix for the
    # suffix families below to catch, and a mnemonic/
    # recovery phrase is the wallet key spelled out.
    if upper in ("API_KEY", "SECRET_KEY", "PRIVATE_KEY",
                 "ACCESS_KEY", "CLIENT_SECRET",
                 "MNEMONIC_PHRASE", "RECOVERY_PHRASE",
                 "SEED_PHRASE"):
        return True
    # Restricted identity compounds (prod15-d): an
    # identity *_ID/*_NAME/*_NUMBER/*_ADDRESS/*_DATE
    # states the principal exactly like *_ACCOUNT, while
    # request/trace/build ids, build/version/port
    # numbers, server/bind addresses and build/release
    # dates name the run, not the person, and stay
    # keepable for a lane that names them deliberately.
    _segments = upper.split("_")
    if len(_segments) > 1:
        _stem, _tail = _segments[-2], _segments[-1]
        if _tail == "ID" and _stem in (
                "CLIENT", "TENANT", "SUBSCRIPTION",
                "ACCOUNT", "USER", "CUSTOMER", "DEVICE",
                "EMPLOYEE", "STUDENT", "PATIENT",
                "MERCHANT", "VENDOR", "SELLER", "BUYER",
                "ORDER", "INVOICE", "TRANSACTION",
                "TICKET", "RESERVATION", "FLIGHT",
                "HOTEL", "BOOKING", "KEY", "VISITOR",
                "ANONYMOUS", "DISTINCT", "GOOGLE",
                "FACEBOOK", "MICROSOFT", "LINKEDIN",
                "TWITTER", "INSTAGRAM", "YOUTUBE",
                "APPLE", "GITHUB", "GITLAB", "SLACK",
                "DISCORD", "TELEGRAM", "WHATSAPP",
                "STRIPE", "PAYPAL", "AMAZON", "NETFLIX",
                "SPOTIFY", "UBER", "OLA", "ZOMATO",
                "SWIGGY", "FLIPKART", "MYNTRA", "PAYTM",
                "PHONEPE", "GPAY",
                "INSTALLATION", "INSTANCE", "MEMBER",
                "TEAM", "WORKSPACE", "ORG", "GROUP",
                "PROJECT", "COMPANY", "SHOP", "STORE",
                "ACTOR", "PRINCIPAL", "SUBJECT",
                "IDENTITY", "APPLICATION", "APP",
                "ENTITLEMENT", "SUBSCRIPTION",
                "SUPPLIER", "BENEFICIARY"):
            return True
        if _tail == "NAME" and _stem in (
                "FULL", "FIRST", "LAST", "MIDDLE",
                "DISPLAY", "MAIDEN", "FATHER", "MOTHER",
                "PARENT", "GUARDIAN", "SPOUSE", "WIFE",
                "HUSBAND", "CHILD", "EMERGENCY",
                "CONTACT", "CUSTOMER", "EMPLOYEE",
                "STUDENT", "PATIENT", "DOCTOR",
                "TEACHER", "MANAGER", "ACCOUNT", "BANK",
                "BRANCH", "USER", "HOST", "DEVICE",
                "TENANT", "CLIENT", "MERCHANT",
                "VENDOR", "SELLER", "BUYER", "OWNER",
                "AUTHOR", "EDITOR", "CREATOR",
                "ASSIGNEE", "REPORTER", "APPROVER",
                "REVIEWER", "MACHINE", "SCHOOL",
                "COLLEGE", "COMPANY", "ORGANIZATION",
                "ORGANISATION",
                # prod16-d restricted name stems.
                "DISTRICT", "STREET", "VILLAGE", "TOWN",
                "BUILDING", "TEAM", "WORKSPACE",
                "DEPARTMENT", "DIVISION", "UNIT",
                "SECTION", "POD", "BENEFICIARY", "EMPLOYER",
                "PET", "NOMINEE",
                # prod19-d restricted name stems.
                "DAUGHTER", "SON",
                "BROTHER", "SISTER", "COUSIN", "UNCLE",
                "AUNT", "NEPHEW", "NIECE", "GRANDFATHER",
                "GRANDMOTHER", "GRANDPARENT", "RELATIVE",
                "DEPENDENT", "FAMILY"):
            return True
        if _tail == "NAME" and _stem == "MEMBER" \
                and len(_segments) > 2 \
                and _segments[-3] in (
                    "FAMILY", "RELATIVE", "DEPENDENT"):
            # FAMILY_MEMBER_NAME (prod19-d): the member
            # segment does not anonymise the principal.
            return True
        if _tail == "NUMBER" and _stem in (
                "ACCOUNT", "CARD", "PHONE", "MOBILE",
                "PASSPORT", "LICENSE", "LICENCE",
                "SERIAL", "REGISTRATION", "ROLL",
                "POLICY", "CLAIM", "LOAN", "CUSTOMER",
                "EMPLOYEE", "STUDENT", "PATIENT",
                "AADHAAR", "PAN", "VOTER", "GSTIN",
                "TAN", "CIN", "UAN", "DEMAT", "FOLIO",
                "CHEQUE", "IMEI", "IMSI", "SIM",
                "CHASSIS", "ENGINE", "VEHICLE", "PLATE",
                "INVOICE", "ORDER", "TICKET", "BOOKING",
                "RESERVATION", "FLIGHT", "HOTEL",
                "TRANSACTION", "REFERENCE", "TRACKING",
                "AWB", "LR", "BILL", "RECEIPT",
                # prod16-d restricted number stems.
                "CLIENT", "TENANT", "MERCHANT", "VENDOR",
                "SELLER", "BUYER", "OWNER", "AUTHOR",
                "EDITOR", "CREATOR", "ASSIGNEE",
                "REPORTER", "APPROVER", "REVIEWER",
                "MACHINE", "SCHOOL", "COLLEGE",
                "COMPANY", "ORGANIZATION",
                "ORGANISATION", "DISTRICT", "STREET",
                "HOUSE", "FLAT", "ROOM", "SEAT",
                "TRAIN", "BUS", "COACH", "BERTH",
                "CABIN", "DECK", "GATE", "PLATFORM",
                "COUNTER", "QUEUE", "TIN", "EIN",
                "BIC", "WHATSAPP", "TELEGRAM",
                # prod19-d restricted number stems.
                "MARKSHEET", "TRANSCRIPT", "KYC",
                "DEPENDENT", "HOUSEHOLD",
                # prod20-d restricted number stems.
                "ADMISSION", "ENROLLMENT",
                "PERMIT", "SURVEY", "PLOT",
                "FLAT", "VEHICLE", "MAC", "DEVICE"):
            return True
        if _tail == "ADDRESS" and _stem in (
                "EMAIL", "HOME", "IP", "MAC", "WALLET",
                "BILLING", "SHIPPING", "POSTAL",
                "PERMANENT", "CURRENT", "RESIDENTIAL",
                "OFFICE", "WORK", "PERSONAL", "CONTACT",
                "CUSTOMER", "EMPLOYEE", "STUDENT",
                "PATIENT", "BANK", "BRANCH"):
            return True
        if _tail == "DATE" and _stem in (
                "BIRTH", "EXPIRY", "JOINING", "LEAVING",
                "RETIREMENT", "ADMISSION", "GRADUATION",
                "WEDDING", "ANNIVERSARY", "DEATH",
                "ISSUE", "VALIDITY", "REGISTRATION",
                "EXPIRATION"):
            return True
    return upper.startswith(
        ("LD_", "DYLD_", "_RLD", "LDR_",
         # GIT_CONFIG_KEY_n/VALUE_n inject arbitrary git
         # config (core.sshCommand, protocol.ext.allow)
         # into any git child (prod6-d).
         "GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_",
         # GIT_TRACE* writes child traces to a named file.
         "GIT_TRACE",
         # Profiler/startup-hook families (prod9-d):
         # CORECLR_*/COMPlus_* select the profiler DLL a
         # .NET child loads before its own code runs.
         "CORECLR_", "COMPLUS_",
         # Package-manager config and terraform-variable
         # families (prod10-d): NPM_CONFIG_*/PIP_* repoint
         # registry/config/script-shell wholesale, and a
         # TF_VAR_* value is a stated variable that is
         # routinely the credential itself.
         "NPM_CONFIG_", "PIP_", "TF_VAR_",
         # prod18-d: GSSAPI mechanism/config locators
         # name code and credential state a child
         # loads exactly like KRB5_CONFIG above.
         "GSSAPI_",
         # prod19-d: OTEL exporter/resource, Kerberos
         # and SASL families carry header credentials,
         # ticket/keytab locators and mechanism config
         # exactly like GSSAPI_ above.
         "OTEL_", "KRB5_", "SASL_",
         # prod20-d CI/service-context prefix
         # families carry build/service identity and
         # token locators exactly like OTEL_ above.
         "CIRCLECI_", "TRAVIS_", "APPVEYOR_",
         "BUILDKITE_", "DRONE_", "WOODPECKER_",
         "GITEA_", "FORGEJO_", "ARGOCD_",
         "TEKTON_", "CONSUL_",
         # prod21-d CI/service-context prefix families.
         "GITHUB_", "GITLAB_", "TEAMCITY_",
         "BITBUCKET_", "CODEBUILD_", "VERCEL_",
         "NETLIFY_", "FLY_", "HEROKU_",
         # prod22-d CI/service-context prefix families.
         "CIRCLE_", "CIRCLECI_", "BITRISE_",
         "CODECOV_", "SONAR_", "BAMBOO_",
         "CONCOURSE_", "SPINNAKER_", "ARGO_",
         "FLUX_", "RUNNER_", "AGENT_",
         "EXECUTOR_",
         # prod23-d CI/service-context prefix
         # families exactly like above (CI itself
         # stays keepable; CI_* names the run).
         "CI_", "SYSTEM_", "JENKINS_", "HUDSON_",
         "AZURE_", "GCLOUD_", "GOOGLE_CLOUD_",
         "AWS_")) or upper.endswith(
        # Proxy family and secret-named variables
        # (prod7-d): extra_keep naming one must not hand a
        # helper the daemon's credentials or network path;
        # a lane that truly needs a key passes an explicit
        # override value it chose for that child.
        ("_PROXY", "_API_KEY", "_TOKEN", "_SECRET",
         "_PASSWORD", "_PASSWD", "_PRIVATE_KEY",
         "_ACCESS_KEY", "_CREDENTIALS",
         # Session/cookie/webhook/seed families (prod8-d):
         # a session cookie or webhook URL is a bearer
         # credential, a wallet seed/mnemonic is the key.
         "_COOKIE", "_WEBHOOK", "_SEED", "_MNEMONIC",
         "_SESSION", "_JWT", "_DSN",
         # Option/flag/argument families (prod9-d): any
         # *_OPTS/*_OPTIONS/*_FLAGS/*_ARGS variable is
         # parsed by its tool as command-line options
         # (MAVEN_ARGS, RUSTFLAGS, CFLAGS, CATALINA_OPTS
         # can each carry -javaagent/-toolexec/@file
         # shapes), and a *_WEBHOOK_URL is the webhook
         # credential with its scheme spelled out.
         "_OPTS", "_OPTIONS", "_FLAGS", "FLAGS", "_ARGS",
         "_WEBHOOK_URL", "_TOKEN_FILE", "_KEY_FILE",
         "_PASSWORD_FILE", "_CREDENTIAL_FILE",
         # Secret/config-file suffix families (prod10-d):
         # *_PASS/*_PWD/*_AUTH/*_BEARER/*_CREDENTIAL/
         # *_APIKEY/*_KEY state or name the credential
         # with no prefix for the families above, and a
         # *_CONFIG_FILE/*_SECRET_FILE locator hands over
         # the store exactly like *_PASSWORD_FILE.
         "_PASS", "_PWD", "_AUTH", "_BEARER",
         "_CREDENTIAL", "_APIKEY", "_KEY",
         "_CONNECTION_STRING", "_CONFIG_FILE",
         "_CONFIG_PATH", "_SECRET_FILE", "_AUTH_FILE",
         "_CERT_FILE", "_PRIVATE",
         # Command/locator/verification families
         # (prod11-d): *_COMMAND/*_SHELL/*_EXECUTABLE
         # and kin name code a child runs, *_PLUGIN_PATH
         # and kin are loader search paths, *_REGISTRY/
         # *_INDEX_URL/*_MIRROR redirect a package fetch,
         # *_VERIFY/*_INSECURE/*_CA_* switch or repoint
         # TLS verification, and *_CERT/*_PEM/
         # *_KEYSTORE/*_SALT/*_SIGNATURE/*_OTP state or
         # name credential material -- all exactly like
         # the exact-name families above, so extra_keep
         # cannot resurrect them either.  A lane that
         # needs one sets an explicit override it chose.
         "_COMMAND", "_CMD", "_SHELL", "_EXECUTABLE",
         "_BINARY", "_PROGRAM", "_SCRIPT", "_HOOK",
         "_EDITOR", "_BROWSER", "_PLUGIN_PATH",
         "_EXTENSION_PATH", "_MODULE_PATH",
         "_LIBRARY_PATH", "_LOAD_PATH", "_INCLUDE_PATH",
         "_SEARCH_PATH", "_REGISTRY", "_INDEX_URL",
         "_MIRROR", "_PROXY_URL", "_AGENT_SOCK", "_SOCK",
         "_CREDENTIALS_FILE", "_SECRET_PATH",
         "_TOKEN_PATH", "_PASSWORD_PATH",
         "_PRIVATE_KEY_PATH", "_SESSION_ID",
         "_COOKIE_FILE", "_NETRC", "_KUBECONFIG",
         "_DOCKER_HOST", "_VERIFY", "_INSECURE",
         "_CA_BUNDLE", "_CA_CERT", "_CERT", "_PEM",
         "_KEYSTORE", "_TRUSTSTORE", "_SALT",
         "_SIGNATURE", "_OTP", "_CONNECTION",
         # Credential/code, endpoint/fetch, code-naming
         # and verification families (prod12-d):
         # *_PASSPHRASE/*_PIN/*_TOTP state the credential,
         # *_ENDPOINT/*_BASE_URL/*_DOWNLOAD_URL repoint
         # the child's network/fetch, *_RUNTIME/
         # *_INTERPRETER/*_LAUNCHER/*_WRAPPER/*_RUNNER/
         # *_HANDLER/*_CALLBACK name code it runs, and
         # *_CAINFO/*_KNOWN_HOSTS/*_HOST_KEY switch or
         # repoint host verification -- exactly like the
         # families above.  Toolchain homes a lane names
         # deliberately (CARGO_HOME/JAVA_HOME) stay.
         "_PASSPHRASE", "_PIN", "_MPIN", "_CVV", "_CVC",
         "_TOTP", "_MFA", "_2FA", "_BACKUP_CODE",
         "_SEED_PHRASE", "_RECOVERY_CODE", "_ENDPOINT",
         "_BASE_URL", "_DOWNLOAD_URL", "_UPDATE_URL",
         "_RUNTIME", "_INTERPRETER", "_LAUNCHER",
         "_WRAPPER", "_RUNNER", "_HANDLER", "_CALLBACK",
         "_SOCKET", "_CAINFO", "_CAPATH", "_KNOWN_HOSTS",
         "_HOST_KEY", "_HOST_KEY_CHECKING", "_EXEC",
         # Credential/endpoint/code/identity families
         # (prod13-d): *_DATABASE_URL/*_DSN kin state a
         # connection credential, *_HOST/*_SERVER/
         # *_URL/*_URI repoint the child's network,
         # *_PLUGIN/*_MODULE/*_TOOL/*_COMPILER kin name
         # code it loads or runs, *_PROFILE/*_ACCOUNT/
         # *_TENANT/*_ORG/*_WORKSPACE/*_LOGIN kin name
         # the principal it acts as, and *_CODE/
         # *_CHALLENGE/*_ANSWER/*_RECOVERY/*_GRANT kin
         # state a one-time credential -- exactly like
         # the families above.  Toolchain homes and
         # locator paths a lane names deliberately
         # (CARGO_HOME/JAVA_HOME/FONTCONFIG_FILE/
         # NODE_PATH) stay keepable: no _HOME/_FILE/
         # _PATH/_DIR/_ROOT suffix is claimed here.
         "_DATABASE_URL", "_REDIS_URL", "_MONGO_URI",
         "_MONGODB_URI", "_AMQP_URL", "_SIGNING",
         "_ENCRYPTION", "_HOST", "_SERVER", "_URL",
         "_URI", "_PLUGIN", "_EXTENSION", "_ADDON",
         "_MODULE", "_LIBRARY", "_DLL", "_JAR",
         "_PAGER", "_CA", "_CONFIG", "_RC", "_INIT",
         "_STARTUP", "_TOOL", "_COMPILER", "_LINKER",
         "_SDK", "_TOOLCHAIN", "_PROFILE", "_ACCOUNT",
         "_TENANT", "_ORG", "_WORKSPACE", "_LOGIN",
         "_USER", "_USERNAME", "_BUCKET", "_QUEUE",
         "_TOPIC", "_REPOSITORY", "_INDEX", "_FEED",
         "_CHANNEL", "_AGENT", "_DAEMON", "_SERVICE",
         "_WORKER", "_DRIVER", "_ADAPTER", "_PROVIDER",
         "_BACKEND", "_GATEWAY", "_ROUTER", "_BROKER",
         "_CLUSTER", "_NAMESPACE", "_REGION", "_ZONE",
         "_DOMAIN", "_SUBDOMAIN", "_ORIGIN", "_ISSUER",
         "_AUDIENCE", "_CLIENT", "_APPLICATION", "_APP",
         "_PROJECT", "_GROUP", "_ROLE", "_PERMISSION",
         "_SCOPE", "_IDENTITY", "_PRINCIPAL",
         "_SUBJECT", "_ACTOR", "_VAULT", "_WALLET",
         "_KEYRING", "_CODE", "_VERIFICATION",
         "_CHALLENGE", "_ANSWER", "_RECOVERY", "_RESET",
         "_UNLOCK", "_ENCRYPTED", "_CIPHER", "_HASH",
         "_DIGEST", "_FINGERPRINT", "_PROOF", "_GRANT",
         "_TICKET", "_VOUCHER", "_COUPON", "_INVITE",
         "_REFERRAL", "_MAGIC", "_LINK", "_REDIRECT",
         "_RETURN", "_SSH", "_GPG", "_TLS", "_SSL",
         "_TRUST", "_SKIP", "_BYPASS", "_OVERRIDE",
         "_PRELOAD", "_INJECT", "_PATCH", "_SHIM",
         # Credential/PII/connection/code families
         # (prod14-d): *_PASSCODE/*_IBAN/*_SSN/*_HMAC/
         # *_NONCE kin state the credential or identity,
         # *_DATABASE/*_DB/*_REDIS/*_MONGO/*_SMTP/
         # *_MAIL/*_VPN/*_WIFI/*_SSID kin name the
         # connection it acts through, *_LICENSE/
         # *_ACTIVATION/*_SERIAL/*_SUBSCRIPTION/
         # *_ENTITLEMENT/*_BILLING/*_PAYMENT/*_CARD/
         # *_BANK/*_ROUTING kin state the entitlement
         # or payment identity, and *_TERMINAL/
         # *_CONTEXT/*_DOCKER/*_GIT/*_ASKPASS/*_ENV/
         # *_ENVIRONMENT name the execution context or
         # credential helper -- exactly like the
         # families above.  Toolchain homes stay.
         "_PASSCODE", "_CERTIFICATE", "_IBAN", "_SSN",
         "_HMAC", "_NONCE", "_LICENSE", "_LICENCE",
         "_ACTIVATION", "_SERIAL", "_SUBSCRIPTION",
         "_ENTITLEMENT", "_BILLING", "_PAYMENT",
         "_CARD", "_BANK", "_ROUTING", "_TERMINAL",
         "_CONTEXT", "_DOCKER", "_GIT", "_ASKPASS",
         "_ENV", "_ENVIRONMENT", "_DATABASE", "_DB",
         "_REDIS", "_MONGO", "_MONGODB", "_SMTP",
         "_MAIL", "_VPN", "_WIFI", "_SSID",
         # Identity/PII, auth-protocol, service-context
         # and location/health/work families (prod15-d):
         # *_PASSPORT/*_EMAIL/*_PHONE kin state the
         # person, *_OAUTH/*_LDAP/*_SNMP kin name the
         # auth context it acts through, *_GITHUB/
         # *_STRIPE/*_KUBERNETES kin name the service
         # principal exactly like *_DOCKER/*_GIT above,
         # and *_LOCATION/*_GPS/*_PAYROLL kin state
         # where/who -- extra_keep cannot resurrect any
         # of them.  Toolchain homes, request/trace ids
         # and build/version/port numbers stay.
         "_PASSPORT", "_AADHAAR", "_PAN", "_VOTER",
         "_DOB", "_PHONE", "_MOBILE", "_EMAIL",
         "_ADDRESS", "_SALARY", "_IFSC", "_UPI",
         "_WALLET", "_IMEI", "_IMSI", "_MAC", "_SIM",
         "_PUK", "_ESIM", "_CHASSIS", "_ENGINE",
         "_VEHICLE", "_REGISTRATION", "_PLATE",
         "_GSTIN", "_TAN", "_CIN", "_UAN", "_DEMAT",
         "_FOLIO", "_CHEQUE", "_FINGERPRINT",
         "_BIOMETRIC", "_BLOOD", "_MEDICAL",
         "_PATIENT", "_INSURANCE", "_POLICY",
         "_CLAIM", "_LOAN", "_CREDIT", "_DEBIT",
         "_CUSTOMER", "_EMPLOYEE", "_STUDENT",
         "_OAUTH", "_SAML", "_SSO", "_LDAP",
         "_KERBEROS", "_RADIUS", "_SNMP",
         "_COMMUNITY", "_VNC", "_RDP", "_FTP",
         "_SFTP", "_MODEM", "_DNS", "_WIREGUARD",
         "_OPENVPN", "_IPSEC", "_CSRF", "_XSRF",
         "_REFRESH", "_ACCESS", "_HINT", "_SECURITY",
         "_MASTER", "_DECRYPTION", "_WPA", "_PSK",
         "_KUBERNETES", "_KUBE", "_HELM",
         "_TERRAFORM", "_ANSIBLE", "_JENKINS",
         "_GITLAB", "_GITHUB", "_SLACK", "_DISCORD",
         "_TELEGRAM", "_WHATSAPP", "_TWILIO",
         "_STRIPE", "_PAYPAL", "_AWS", "_AZURE",
         "_GCP", "_GOOGLE", "_FIREBASE", "_SUPABASE",
         "_POSTGRES", "_MYSQL", "_KAFKA", "_RABBITMQ",
         "_ELASTIC", "_CASSANDRA", "_DYNAMODB",
         "_MEMCACHED", "_NGINX", "_APACHE",
         "_TOMCAT", "_SAP", "_SALESFORCE",
         "_HUBSPOT", "_ZENDESK", "_CHAT", "_BOT",
         "_LOCATION", "_CITY", "_STATE", "_COUNTRY",
         "_PINCODE", "_ZIPCODE", "_POSTCODE",
         "_LATITUDE", "_LONGITUDE", "_GPS",
         "_COORDINATES", "_ALTITUDE", "_SPEED",
         "_DIRECTION", "_HEADING", "_AGE", "_GENDER",
         "_NATIONALITY", "_RELIGION", "_CASTE",
         "_DISABILITY", "_HEALTH", "_DIAGNOSIS",
         "_PRESCRIPTION", "_DOCTOR", "_TEACHER",
         "_MANAGER", "_DEPARTMENT", "_BONUS", "_TAX",
         "_OFFER", "_LETTER", "_RESIGNATION",
         "_PAYROLL", "_GRATUITY", "_LEAVE",
         "_TIMESHEET", "_ATTENDANCE", "_PERFORMANCE",
         "_RATING", "_FEEDBACK", "_REVIEW",
         "_APPRAISAL", "_PROMOTION", "_TRANSFER",
         "_POSTING", "_BIRTH", "_EXPIRY", "_REPO",
         # prod16-d identity/auth/location suffix
         # families: *_IDP/*_DN/*_HANDLE/*_METHOD/
         # *_BRAND/*_BRANCH/*_TOWN/*_DISTRICT kin state
         # the principal exactly like *_EMAIL above;
         # toolchain homes stay keepable.
         "_IDP", "_DN", "_HANDLE", "_METHOD",
         "_BRAND", "_BRANCH", "_TOWN", "_DISTRICT",
         "_STREET", "_VILLAGE", "_BUILDING", "_FLAT",
         "_ROOM", "_SEAT", "_TRAIN", "_ICCID",
         "_COORDS", "_KIN", "_CONTACT", "_DEVICE",
         "_PLAN", "_BACKUP", "_PLACE", "_HOUSE",
         # prod17-d identity/health/financial and
         # endpoint-list suffix families: *_INCOME/
         # *_ALLERGY/*_BENEFICIARY state the person,
         # *_ADDR/*_SERVERS/*_BROKERS/*_ENDPOINTS
         # repoint the child's network exactly like
         # *_HOST/*_ENDPOINT above; toolchain homes
         # and request/trace ids stay keepable.
         "_INCOME", "_RELIGION", "_CASTE",
         "_HEIGHT", "_WEIGHT", "_ALLERGY",
         "_MEDICATION", "_BENEFICIARY", "_MAIDEN",
         "_PET", "_EMPLOYER", "_SUPPLIER", "_BIC",
         "_TIN", "_EIN", "_NOMINEE", "_ADDR",
         "_SERVERS",
         "_BROKERS", "_SEEDS", "_NODES", "_PEERS",
         "_HOSTS", "_URIS", "_URLS", "_ENDPOINTS",
         "_CONN", "_JDBC", "_ODBC",
         # prod18-d identity/health/financial suffix
         # families, header-carried credentials, and
         # config/home-dir/ktname locators exactly
         # like the families above; toolchain homes
         # (CARGO_HOME/JAVA_HOME/NUGET_PACKAGES) and
         # request/trace ids stay keepable.
         "_WAGES", "_PENSION", "_VAT", "_SPOUSE", "_GUARDIAN", "_SIBLING", "_OCCUPATION", "_EMPLOYMENT", "_DISABILITY", "_ETHNICITY", "_RACE", "_PRONOUNS", "_BMI", "_CHOLESTEROL", "_GLUCOSE", "_VACCINE", "_HOSPITAL", "_PREMIUM", "_DEDUCTIBLE", "_MORTGAGE", "_DEBT", "_BANKRUPTCY", "_FICO", "_DEGREE", "_GPA", "_VIN", "_EPF", "_PRAN", "_VPA", "_CIF", "_VISA", "_CITIZENSHIP", "_FATHER", "_MOTHER", "_CHILDREN", "_PARTNER", "_THERAPY", "_PREGNANCY", "_HIV", "_DOSAGE", "_LEASE", "_RENT", "_ALLOWANCE", "_STIPEND", "_SCHOLARSHIP", "_TUITION", "_FEES", "_BALANCE", "_SAVINGS", "_INVESTMENT", "_DIVIDEND", "_PAYSLIP", "_SWIFT", "_MICR", "_GST", "_ESIC", "_NPS", "_PPF", "_EMI", "_CTC", "_HRA", "_LATITUDE", "_LONGITUDE",
         "_HEADERS", "_CONF", "_HOME_DIR",
         "_KTNAME", "_SCORE", "_SLIP",
         # prod19-d identity/health/financial suffix
         # families and credential-cache/session/
         # plugin-dir locators exactly like the
         # families above; toolchain homes stay.
         "_BIRTHPLACE", "_HOMETOWN", "_MARITAL", "_DIVORCED", "_WIDOW", "_WIDOWER", "_ASTHMA", "_DIABETES", "_CANCER", "_SURGERY", "_DEPRESSION", "_ANXIETY", "_ADDICTION", "_SMOKING", "_ALCOHOL", "_EXPENSES", "_OVERDRAFT", "_ARREARS", "_KYC", "_DEPENDENT", "_HOUSEHOLD", "_ROLL", "_MARKSHEET", "_TRANSCRIPT", "_CGPA", "_PERCENTILE", "_HOSTEL", "_COUSIN", "_UNCLE", "_AUNT", "_NEPHEW", "_NIECE", "_GRANDPARENT", "_GRANDFATHER", "_GRANDMOTHER", "_WIFE", "_HUSBAND", "_DAUGHTER", "_SON", "_BROTHER", "_SISTER", "_FAMILY", "_RELATIVE", "_SYMPTOMS", "_TREATMENT", "_IMMUNIZATION", "_MENSTRUAL", "_FERTILITY", "_INSULIN", "_DIALYSIS", "_CHEMOTHERAPY", "_BIOPSY", "_PROGNOSIS", "_REMISSION", "_FORECLOSURE", "_GARNISHMENT", "_LIEN", "_ESCROW", "_ANNUITY", "_ROYALTIES", "_COMMISSION", "_OVERTIME", "_GRATUITY", "_PROVIDENT", "_SEVERANCE", "_UNEMPLOYMENT", "_WELFARE", "_INHERITANCE", "_TESTAMENT", "_PROBATE", "_COORDINATES", "_ALTITUDE", "_DNA", "_GENOME", "_GENOTYPE", "_BLOODTYPE", "_BLOODPRESSURE", "_HEARTRATE", "_PULSE", "_HEMOGLOBIN", "_CREATININE", "_BILIRUBIN", "_PLATELET",
         "_KEYTAB", "_CCNAME", "_TICKET_CACHE",
         "_CREDENTIAL_CACHE", "_TOKEN_CACHE",
         "_AUTH_CACHE", "_SESSION_FILE", "_RCFILE",
         "_INIT_FILE", "_STARTUP_FILE", "_PLUGIN_DIR",
         "_EXTENSION_DIR", "_MODULE_DIR",
         "_ADDON_DIR", "_HOOKS_DIR",
         # prod20-d identity/health/financial suffix
         # families and state/cache/config/log/tmp/
         # runtime-dir, credential-store home/dir and
         # history-file locators exactly like the
         # families above; toolchain homes and the
         # GUI XDG locators stay.
         "_TRIBE", "_CLAN", "_SUBCASTE", "_MOTHERTONGUE", "_NATIVELANGUAGE", "_RETINA", "_IRIS", "_HANDWRITING", "_PERMIT", "_ADMISSION", "_ENROLLMENT", "_RESIDENCY", "_DOMICILE", "_QUALIFICATION", "_MARKS", "_GRADE", "_THYROID", "_HYPERTENSION", "_EPILEPSY", "_MIGRAINE", "_ARTHRITIS", "_HEPATITIS", "_TUBERCULOSIS", "_CHRONIC", "_REHAB", "_COUNSELLING", "_COUNSELING", "_PHARMACY", "_SURGEON", "_CLINIC", "_XRAY", "_ULTRASOUND", "_ECG", "_SUGAR", "_KIDNEY", "_LIVER", "_LUNG", "_DENTAL", "_VISION", "_HEARING", "_WHEELCHAIR", "_SPECTACLES", "_CONTRACEPTIVE", "_FEVER", "_DISEASE", "_ILLNESS", "_DISORDER", "_INFECTION", "_WAGE", "_INCENTIVE", "_REMITTANCE", "_FOREX", "_MUTUALFUND", "_SHARES", "_TRADING", "_PORTFOLIO", "_CAPITALGAINS", "_TAXRETURN", "_INVOICE", "_REFUND", "_CASHBACK", "_TRANSACTION", "_PASSBOOK", "_INSTALLMENT", "_INSTALMENT", "_DEPOSIT", "_BROKERAGE", "_STAMPDUTY", "_KHATA", "_OUTSTANDING", "_DUES", "_NEFT", "_RTGS", "_IMPS", "_BLOODGROUP", "_MARITALSTATUS", "_EMERGENCYCONTACT", "_NEXTOFKIN", "_CREDITCARD", "_DEBITCARD", "_RATIONCARD", "_BANKACCOUNT", "_SAVINGSACCOUNT", "_CURRENTACCOUNT", "_LOANACCOUNT", "_DEMATACCOUNT", "_MEDICALRECORD", "_HEALTHRECORD", "_PATIENTRECORD", "_CRIMINALRECORD", "_EMPLOYMENTRECORD", "_INSURANCEPOLICY", "_HEALTHPOLICY", "_LIFEPOLICY", "_MOTORPOLICY", "_SALARYAMOUNT", "_INCOMEAMOUNT", "_LOANAMOUNT", "_RENTAMOUNT", "_PREMIUMAMOUNT", "_RESPIRATORYRATE", "_OXYGENLEVEL", "_SUGARLEVEL", "_CHOLESTEROLLEVEL", "_ACCOUNTNUMBER", "_CARDNUMBER", "_PASSPORTNUMBER", "_LICENCENUMBER", "_LICENSENUMBER", "_POLICYNUMBER", "_CLAIMNUMBER", "_VOTERID", "_EMPLOYEEID", "_STUDENTID", "_HALLTICKET", "_SEATNUMBER", "_BIRTHDATE", "_DEATHDATE", "_WEDDINGDATE", "_ANNIVERSARYDATE", "_JOININGDATE", "_RETIREMENTDATE", "_ADMISSIONDATE", "_CREDITLIMIT", "_FAMILYNAME", "_FATHERNAME", "_MOTHERNAME", "_SPOUSENAME", "_CHILDNAME", "_GUARDIANNAME",
         "_CACHE_DIR", "_DATA_DIR", "_STATE_DIR", "_CONFIG_DIR", "_LOG_DIR", "_TMP_DIR", "_RUNTIME_DIR", "_PROFILE_DIR", "_USER_DATA_DIR", "_SESSION_DIR", "_CREDENTIAL_DIR", "_SECRET_DIR", "_TOKEN_DIR", "_KEY_DIR", "_CERT_DIR", "_VAULT_DIR", "_WALLET_DIR", "_SSH_DIR", "_GPG_HOME", "_GNUPG_HOME", "_PASSWORD_STORE", "_KEYCHAIN", "_HISTFILE", "_HISTORY_FILE", "_HISTORY",
         "_CREDS_PATH", "_CREDENTIALS_PATH",
         # prod21-d identity/health/financial suffix
         # families and install/project/repo/build/
         # output/artifact/download/upload/backup/
         # archive/media/document/desktop dir and
         # prefix/root locators exactly like above;
         # toolchain homes stay keepable.
         "_ANCESTRY", "_ASSET", "_LIABILITY", "_EQUITIES", "_ANCESTRIES", "_LINEAGE", "_GENEALOGY", "_BLOODLINE", "_FAITH", "_DENOMINATION", "_SECT", "_AFFILIATION", "_HANDICAP", "_IMPAIRMENT", "_COVID", "_DENGUE", "_MALARIA", "_TYPHOID", "_JAUNDICE", "_ANEMIA", "_HEARTBEAT", "_SPO2", "_GENETIC", "_CHROMOSOME", "_SYMPTOM", "_TRANSPLANT", "_VACCINATION", "_ANTIBODY", "_ANTIGEN", "_HORMONE", "_TESTOSTERONE", "_ESTROGEN", "_CORTISOL", "_NETWORTH", "_ASSETS", "_LIABILITIES", "_EQUITY", "_CREDITSCORE", "_CIBIL", "_COLLATERAL", "_GUARANTOR", "_PROVIDENTFUND", "_ENDOWMENT", "_COPAY", "_COMPENSATION", "_ROYALTY", "_HONORARIUM", "_OCI", "_ITIN", "_UDYAM", "_FSSAI", "_SURVEYNUMBER", "_PLOTNUMBER", "_FLATNUMBER", "_VEHICLENUMBER", "_MACADDRESS", "_DEVICEID", "_VOICEPRINT", "_SIGNATURE",
         # prod22-d identity/health/financial suffix families.
         "_MARRIAGE", "_DIVORCE", "_SEXUALITY", "_ORIENTATION", "_HERITAGE", "_CREED", "_WORSHIP", "_POLITICAL", "_IDEOLOGY", "_ACTIVIST", "_PROTEST", "_MIGRATION", "_REFUGEE", "_ASYLUM", "_ANCESTOR", "_DESCENDANT", "_ORPHAN", "_DEPENDENTS", "_BIRTHCERTIFICATE", "_DRIVINGLICENCE", "_DRIVINGLICENSE", "_PHYSICIAN", "_VIRUS", "_BACTERIA", "_PAIN", "_WOUND", "_INJURY", "_FRACTURE", "_MENSTRUATION", "_MENOPAUSE", "_ABORTION", "_MENTAL", "_BIPOLAR", "_SCHIZOPHRENIA", "_AUTISM", "_ADHD", "_DEMENTIA", "_ALZHEIMER", "_PARKINSON", "_RESPIRATION", "_CALORIES", "_DIET", "_NUTRITION", "_ALLERGIES", "_ECZEMA", "_PSORIASIS", "_TUMOR", "_TUMOUR", "_LEUKEMIA", "_LYMPHOMA", "_MELANOMA", "_CARCINOMA", "_PNEUMONIA", "_BRONCHITIS", "_SINUSITIS", "_OSTEOPOROSIS", "_INSOMNIA", "_NICOTINE", "_CANNABIS", "_OPIOID", "_QUARANTINE", "_ISOLATION", "_VENTILATOR", "_OXYGEN", "_RADIATION", "_MRI", "_CTSCAN", "_EEG", "_LABREPORT", "_PATHOLOGY", "_RADIOLOGY", "_BLEEDING", "_HOSPITALIZATION", "_ICU", "_REVENUE", "_PROFIT", "_TURNOVER", "_BUDGET", "_EXPENSE", "_EXPENDITURE", "_STOCK", "_BOND", "_WITHDRAWAL", "_INTEREST", "_TENURE", "_EXPIRY", "_RECEIPT", "_CHARGEBACK", "_DISPUTE", "_FRAUD", "_COVERAGE", "_RETIREMENT", "_CAPITAL", "_VALUATION", "_FUNDING", "_GRANT", "_SUBSIDY", "_PROPERTY", "_APARTMENT", "_ZIPCODE", "_ADOPTION", "_SURROGACY", "_INFERTILITY", "_MISCARRIAGE", "_STILLBIRTH", "_LACTATION", "_BREASTFEEDING", "_PUBERTY", "_OVULATION", "_CONTRACEPTION", "_SEXUALHEALTH", "_SEXUALORIENTATION", "_GENDERIDENTITY", "_ETHNICORIGIN", "_RACIALORIGIN", "_NATIONALORIGIN", "_PLACEOFBIRTH", "_COUNTRYOFBIRTH", "_RELIGIONSTATUS", "_POLITICALAFFILIATION", "_UNIONMEMBERSHIP", "_VOTERREGISTRATION", "_POSTCODE", "_GEOLOCATION", "_GUARDIANSHIP", "_CUSTODY", "_ALIMONY", "_CHILDSUPPORT", "_CRIMINALHISTORY", "_CONVICTION", "_PROBATION", "_PAROLE", "_LITIGATION", "_LAWSUIT", "_IMMIGRATIONSTATUS", "_DEPORTATION", "_WORKPERMIT", "_RESIDENCEPERMIT", "_LIVINGWILL", "_POWEROFATTORNEY", "_ORGANDONOR", "_HIVSTATUS", "_IMMUNISATION", "_CONTACTTRACING", "_ANAESTHESIA", "_ANESTHESIA", "_REHABILITATION", "_PTSD", "_EATINGDISORDER", "_MEDICALHISTORY", "_FAMILYHISTORY", "_BLOODSUGAR", "_HBA1C", "_LIPIDPROFILE", "_FERRITIN", "_HAEMOGLOBIN", "_PLATELETCOUNT", "_KIDNEYFUNCTION", "_LIVERFUNCTION", "_BONEDENSITY", "_SLEEPDURATION", "_STEPCOUNT", "_BLOODOXYGEN", "_BODYTEMPERATURE", "_PAINSCORE", "_SUBSTANCEUSE", "_SMOKINGSTATUS", "_ALCOHOLUSE", "_INSOLVENCY", "_EVICTION", "_AMOUNTDUE", "_OUTSTANDINGBALANCE", "_LOANBALANCE", "_MORTGAGEBALANCE", "_INTERESTRATE", "_SALARYSLIP", "_GROSSPAY", "_NETPAY", "_HOUSEHOLDINCOME", "_ANNUALINCOME", "_MONTHLYINCOME", "_PROPERTYVALUE", "_SUMASSURED", "_CLAIMAMOUNT", "_SHAREHOLDING", "_CRYPTOBALANCE", "_WALLETBALANCE", "_SEEDPHRASE", "_MAIDENNAME", "_DEADNAME", "_CHOSENNAME", "_LEGALNAME", "_BIRTHNAME", "_PREFERREDNAME", "_STEPPARENT", "_FOSTERCARE", "_FOSTERPARENT", "_HALFSIBLING", "_MENTALHEALTH", "_SELFHARM", "_SUICIDALTHOUGHTS", "_OVERDOSE", "_BLOODDONOR", "_MENSTRUALCYCLE", "_CYCLETRACKING", "_FERTILITYTREATMENT", "_IVFSTATUS", "_SPERMDONOR", "_EGGDONOR", "_GENETICTEST", "_DNARESULT", "_ANCESTRYRESULT", "_CREDITCARDBALANCE", "_MINIMUMPAYMENT", "_REPOSSESSION", "_WAGEGARNISHMENT", "_BANKRUPTCYSTATUS", "_FORECLOSURESTATUS", "_TAXLIEN", "_CHILDCARECOST", "_ALIMONYAMOUNT", "_PENSIONAMOUNT", "_RETIREMENTBALANCE", "_SUPERANNUATION", "_EPFBALANCE", "_PPFBALANCE", "_NPSBALANCE", "_MUTUALFUNDBALANCE", "_DEMATBALANCE", "_HOMELOANBALANCE", "_CARLOANBALANCE", "_PERSONALLOANBALANCE", "_STUDENTLOANBALANCE", "_EDUCATIONLOANBALANCE", "_GOLDLOANBALANCE", "_CREDITUTILISATION", "_CREDITUTILIZATION", "_DEBTTOINCOME", "_NETWORTHAMOUNT", "_HOUSEHOLDDEBT", "_TOTALDEBT", "_TOTALASSETS", "_TAKEHOMEPAY", "_COSTTOCOMPANY", "_CTCAMOUNT", "_BONUSAMOUNT", "_INCENTIVEAMOUNT", "_STOCKOPTIONS", "_RSUGRANT", "_ESOPGRANT", "_VESTINGSCHEDULE", "_HOMEADDRESS", "_WORKADDRESS", "_SCHOOLADDRESS", "_CURRENTLOCATION", "_LIVELOCATION", "_GPSCOORDINATES", "_TRAVELHISTORY", "_LOCATIONHISTORY", "_BROWSINGHISTORY", "_SEARCHHISTORY", "_PURCHASEHISTORY", "_ORDERHISTORY", "_CALLHISTORY", "_MESSAGEHISTORY", "_CHATHISTORY", "_EMAILADDRESS", "_PHONENUMBER", "_MOBILENUMBER", "_WHATSAPPNUMBER", "_TELEGRAMHANDLE", "_INSTAGRAMHANDLE", "_SOCIALHANDLE", "_DATEOFDEATH", "_CAUSEOFDEATH", "_DEATHCERTIFICATE", "_MARRIAGECERTIFICATE", "_DIVORCEDECREE", "_ADOPTIONCERTIFICATE", "_CITIZENSHIPSTATUS", "_RESIDENCYSTATUS", "_VISASTATUS", "_PASSPORTSTATUS", "_VACCINATIONSTATUS", "_COVIDSTATUS", "_TESTRESULT", "_LABRESULT", "_SCANRESULT", "_BIOPSYRESULT", "_PATHOLOGYREPORT", "_DISCHARGESUMMARY", "_SURGERYDATE", "_DIAGNOSISCODE", "_ICDCODE", "_TREATMENTPLAN", "_MEDICATIONLIST", "_PRESCRIPTIONLIST", "_ALLERGYLIST", "_HEALTHCONDITION", "_CHRONICCONDITION", "_DISABILITYSTATUS", "_CAREGIVERSTATUS", "_DEPENDENTSTATUS", "_HOUSEHOLDSIZE", "_FAMILYSIZE", "_NUMBEROFCHILDREN", "_CHILDRENCOUNT", "_MARITALHISTORY", "_RELATIONSHIPSTATUS", "_DATINGHISTORY", "_SEXUALHISTORY", "_PARTNERCOUNT", "_CRIMINALCHARGE", "_ARRESTRECORD", "_COURTCASE", "_CASESTATUS", "_BAILAMOUNT", "_SENTENCELENGTH", "_PRISONRECORD", "_JAILRECORD", "_POLICERECORD", "_FIRNUMBER", "_COMPLAINTNUMBER", "_POLITICALPARTY", "_PARTYMEMBERSHIP", "_RELIGIOUSBELIEF", "_CASTECERTIFICATE", "_GOTRA", "_HOROSCOPE", "_KUNDLI", "_BIRTHCHART", "_ZODIACSIGN", "_MOTHERSNAME", "_FATHERSNAME", "_NOMINEENAME", "_BENEFICIARYNAME", "_BIRTHCITY", "_BIRTHCOUNTRY", "_SKINCOLOR", "_EYECOLOR", "_HAIRCOLOR", "_FACEID", "_RETINASCAN", "_IRISSCAN", "_PALMPRINT", "_DNAPROFILE", "_AADHAARNUMBER", "_PANNUMBER", "_BIRTHWEIGHT", "_BIRTHHEIGHT", "_HEIGHTCM", "_WEIGHTKG", "_GLUCOSELEVEL", "_RADIOTHERAPY", "_TRANSPLANTSTATUS", "_IMPLANT", "_PACEMAKER", "_HEARINGAID", "_VISUALIMPAIRMENT", "_HEARINGLOSS", "_MOBILITYAID", "_REHABSTATUS", "_SOBRIETYDATE", "_DRUGUSE", "_PREGNANCYSTATUS", "_DUEDATE", "_GESTATIONALAGE", "_FERTILITYSTATUS", "_ABORTIONHISTORY", "_HEPATITISSTATUS", "_DIABETESSTATUS", "_ASTHMASTATUS", "_SEIZUREHISTORY", "_STROKEHISTORY", "_HEARTATTACK", "_CANCERSTATUS", "_BANKBALANCE", "_ACCOUNTBALANCE", "_CASHBALANCE", "_SAVINGSBALANCE", "_FIXEDDEPOSIT", "_RECURRINGDEPOSIT", "_OVERDRAFTLIMIT", "_EMIAMOUNT", "_PRINCIPALAMOUNT", "_INSURANCEPREMIUM", "_POLICYAMOUNT", "_DEDUCTIBLEAMOUNT", "_COPAYAMOUNT", "_TAXAMOUNT", "_TAXREFUND", "_TDSAMOUNT", "_GSTAMOUNT", "_RECEIVABLES", "_PAYABLES", "_PROFITMARGIN", "_REVENUEAMOUNT", "_EXPENSEAMOUNT", "_WAGEAMOUNT", "_HOURLYWAGE", "_COMMISSIONAMOUNT", "_ROYALTYAMOUNT", "_DIVIDENDAMOUNT", "_CAPITALGAIN", "_CAPITALLOSS", "_PORTFOLIOVALUE", "_KEY_PATH", "_CERT_PATH", "_VAULT_PATH", "_SESSION_PATH", "_COOKIE_PATH", "_AUTH_PATH", "_CREDENTIAL_PATH", "_WALLET_PATH", "_KEYSTORE_PATH", "_SEED_PATH", "_MNEMONIC_PATH", "_NATIONALINSURANCE", "_SOCIALINSURANCE", "_TAXIDNUMBER", "_PARTNERNAME", "_ARRESTHISTORY", "_CONVICTIONHISTORY", "_PROBATIONSTATUS", "_HBA1CLEVEL", "_INSULINDOSE", "_MENTALHEALTHSTATUS", "_DEPRESSIONSTATUS", "_ANXIETYSTATUS", "_BIPOLARSTATUS", "_PTSDSTATUS", "_ADDICTIONSTATUS", "_STDSTATUS", "_GENETICTESTRESULT", "_DNASEQUENCE", "_MORTGAGEAMOUNT", "_SWIFTCODE", "_IFSCCODE", "_UPIPIN", "_ATMPIN", "_MONTHLYSALARY", "_GRATUITYAMOUNT", "_VOTERIDNUMBER", "_EMPLOYEEIDNUMBER", "_STUDENTIDNUMBER", "_PATIENTIDNUMBER", "_MEMBERIDNUMBER", "_CUSTOMERIDNUMBER", "_PASSPORTEXPIRYDATE", "_VISANUMBER", "_GREENCARDNUMBER", "_WORKAUTHORIZATION", "_BLOODPRESSURELEVEL", "_THYROIDLEVEL", "_VITAMINDLEVEL", "_EPILEPSYSTATUS", "_HEARTHISTORY", "_SURGERYHISTORY", "_ALLERGYHISTORY", "_BANKACCOUNTNUMBER", "_DEBITLIMIT", "_FIXEDDEPOSITAMOUNT", "_RECURRINGDEPOSITAMOUNT", "_MUTUALFUNDVALUE", "_ANNUALSALARY", "_DAILYWAGE", "_LEASEAMOUNT", "_SECURITYDEPOSITAMOUNT", "_MAINTENANCECHARGE", "_FATHERBIRTHDATE", "_MOTHERBIRTHDATE", "_HOMEADDRESSLINE", "_PERMANENTADDRESS", "_CORRESPONDENCEADDRESS", "_PHONENUMBERVALUE", "_MOBILENUMBERVALUE", "_EMAILADDRESSVALUE", "_PERSONALEMAIL", "_OFFICIALEMAIL", "_FINGERPRINTDATA", "_FACEDATA", "_IRISDATA", "_RETINADATA", "_PALMDATA", "_GAITDATA", "_GENETICMARKER", "_CHROMOSOMECOUNT", "_KARYOTYPE", "_BLOODGROUPVALUE", "_MENTALHEALTHDIAGNOSIS", "_PSYCHIATRICDIAGNOSIS", "_THERAPYHISTORY", "_COUNSELLINGHISTORY", "_SUBSTANCEHISTORY", "_SMOKINGHISTORY", "_DRINKINGHISTORY", "_COURTRECORD", "_TAXRETURNINCOME", "_TAXABLEINCOME", "_DIVIDENDINCOME", "_RENTALINCOME", "_PROVIDENTFUNDAMOUNT", "_GRATUITYSTATUS", "_BIRTHREGISTRATIONNUMBER", "_DEATHREGISTRATIONNUMBER", "_MARRIAGEREGISTRATIONNUMBER", "_ADOPTIONRECORDNUMBER", "_CITIZENSHIPNUMBER", "_NATURALIZATIONNUMBER", "_IMMIGRATIONNUMBER", "_ALIENREGISTRATIONNUMBER", "_ASYLUMCASENUMBER", "_WORKPERMITNUMBER", "_RESIDENCEPERMITNUMBER", "_VEHICLEREGISTRATIONNUMBER", "_CHASSISNUMBER", "_ENGINENUMBER", "_SIMNUMBER", "_IMEINUMBER", "_ICCIDNUMBER", "_DEVICEFINGERPRINT", "_ADVERTISINGIDVALUE", "_BLOODOXYGENLEVEL", "_OXYGENSATURATION", "_BODYMASSINDEX", "_TRIGLYCERIDELEVEL", "_BLOODSUGARLEVEL", "_FASTINGGLUCOSELEVEL", "_CREATININELEVEL", "_HEMOGLOBINLEVEL", "_TESTOSTERONELEVEL", "_CORTISOLLEVEL", "_OVULATIONDATE", "_LASTPERIODDATE", "_PREGNANCYTESTRESULT", "_TUBERCULOSISSTATUS", "_COVIDTESTRESULT", "_VACCINEDOSEDATE", "_BLOODDONATIONDATE", "_EYESIGHTPOWER", "_SPECTACLEPOWER", "_DENTALRECORD", "_DIALYSISSTATUS", "_CHEMOTHERAPYSTATUS", "_INSULINPUMPSETTING", "_PACEMAKERSETTING", "_CPAPSETTING", "_CREDITCARDLIMIT", "_CARDOUTSTANDING", "_LOANOUTSTANDING", "_PRINCIPALOUTSTANDING", "_MATURITYAMOUNT", "_SURRENDERVALUE", "_NAVVALUE", "_UNITSHELD", "_SHARESHELD", "_RENTALDEPOSIT", "_ADVANCERENT", "_PROPERTYTAXAMOUNT", "_STAMPDUTYAMOUNT", "_BROKERAGEAMOUNT", "_GSTNUMBER", "_VATNUMBER", "_EINNUMBER", "_TINNUMBER", "_TANNUMBER", "_UDYAMNUMBER", "_FSSAINUMBER", "_TRADELICENCENUMBER", "_MICRCODE", "_LOANACCOUNTNUMBER", "_DEMATACCOUNTNUMBER", "_TRADINGACCOUNTNUMBER", "_MUTUALFUNDFOLIONUMBER", "_INSURANCEPOLICYNUMBER", "_HEALTHPOLICYNUMBER", "_PENSIONACCOUNTNUMBER", "_UANNUMBER", "_PRANNUMBER", "_DRIVINGLICENCENUMBER", "_NHSNUMBER", "_MEDICARENUMBER", "_MEDICAIDNUMBER", "_HEALTHINSURANCENUMBER", "_CLAIMNUMBERVALUE", "_POLICYHOLDERNAME", "_PASSPORTISSUEDATE", "_PASSPORTISSUEPLACE", "_VISACATEGORY", "_VISASPONSORNAME", "_RESIDENCEADDRESSVALUE", "_TEMPORARYADDRESS", "_NATIVEPLACE", "_ANCESTRALVILLAGE", "_FAMILYORIGIN", "_TRIBENAME", "_CLANNAME", "_SUBCASTENAME", "_RELIGIONNAME", "_DENOMINATIONNAME", "_PARISHNAME", "_MEMBERSHIPNUMBER", "_VOTERCARDNUMBER", "_ELECTIONIDNUMBER", "_RATIONCARDNUMBER", "_AYUSHMANCARDNUMBER", "_ABHANUMBER", "_HEALTHIDNUMBER", "_BLOODPRESSUREDIASTOLIC", "_BLOODPRESSURESYSTOLIC", "_PULSERATEVALUE", "_BODYWEIGHTVALUE", "_BODYHEIGHTVALUE", "_WAISTCIRCUMFERENCE", "_HIPCIRCUMFERENCE", "_LDLLEVEL", "_HDLLEVEL", "_URICACIDLEVEL", "_BILIRUBINLEVEL", "_ALBUMINLEVEL", "_CALCIUMLEVEL", "_SODIUMLEVEL", "_POTASSIUMLEVEL", "_MAGNESIUMLEVEL", "_IRONLEVEL", "_TSHLEVEL", "_HCGLEVEL", "_PROLACTINLEVEL", "_ESTROGENLEVEL", "_PROGESTERONELEVEL", "_SPERMCOUNTVALUE", "_PAPSMEARRESULT", "_MAMMOGRAMRESULT", "_COLONOSCOPYRESULT", "_ENDOSCOPYRESULT", "_ULTRASOUNDRESULT", "_XRAYRESULT", "_CTSCANRESULT", "_MRISCANRESULT", "_ECGRESULT", "_EEGRESULT", "_SPIROMETRYRESULT", "_AUDIOMETRYRESULT", "_ALLERGYTESTRESULT", "_BLOODCULTURERESULT", "_URINECULTURERESULT", "_DENGUETESTRESULT", "_MALARIATESTRESULT", "_HIVTESTRESULT", "_HPVTESTRESULT", "_VACCINEBATCHNUMBER", "_DOCTORREGISTRATIONNUMBER", "_HOSPITALREGISTRATIONNUMBER", "_INSURANCECLAIMAMOUNT", "_CLAIMSETTLEMENTAMOUNT", "_PREMIUMPAIDAMOUNT", "_POLICYRENEWALDATE", "_SUMINSUREDVALUE", "_LOANINTERESTRATE", "_EMIDUEDATE", "_CREDITCARDEXPIRYDATE", "_DEBITCARDEXPIRYDATE", "_CARDHOLDERNAMEVALUE", "_CVVNUMBERVALUE", "_PINNUMBERVALUE", "_OTPNUMBERVALUE", "_BANKBRANCHNAME", "_BANKBRANCHCODE", "_ACCOUNTOPENINGDATE", "_NOMINEERELATION", "_SALARYACCOUNTNUMBER", "_CURRENTACCOUNTNUMBER", "_SAVINGSACCOUNTNUMBER", "_NROACCOUNTNUMBER", "_NREACCOUNTNUMBER", "_LOANAGREEMENTNUMBER", "_MORTGAGEDEEDNUMBER", "_PROPERTYREGISTRATIONNUMBER", "_KHATANUMBERVALUE", "_PLOTNUMBERVALUE", "_FLATNUMBERVALUE", "_ELECTRICITYCONSUMERNUMBER", "_GASCONSUMERNUMBER", "_BROADBANDACCOUNTNUMBER", "_DTHACCOUNTNUMBER", "_VEHICLEINSURANCENUMBER", "_DRIVINGLICENCEEXPIRY", "_AADHAARVIDNUMBER", "_VIRTUALIDNUMBER", "_MASKEDAADHAARNUMBER", "_AADHAARADDRESSVALUE", "_AADHAARMOBILENUMBER", "_AADHAARPHOTOVALUE", "_AADHAARPHOTOFILE", "_PANPHOTOFILE", "_PASSPORTPHOTOFILE", "_VOTERPHOTOFILE", "_AADHAARSCANVALUE", "_PANSCANVALUE", "_PASSPORTSCANVALUE", "_AADHAARIMAGEVALUE", "_PANIMAGEVALUE", "_PASSPORTIMAGEVALUE", "_AADHAARPDFVALUE", "_PANPDFVALUE", "_FATHERSIGNATUREVALUE", "_MOTHERSIGNATUREVALUE", "_SPOUSESIGNATUREVALUE", "_CHILDSIGNATUREVALUE", "_GUARDIANSIGNATUREVALUE", "_NOMINEESIGNATUREVALUE", "_FATHERTHUMBPRINTVALUE", "_MOTHERTHUMBPRINTVALUE", "_SPOUSETHUMBPRINTVALUE", "_FATHERFINGERPRINTVALUE", "_MOTHERFINGERPRINTVALUE", "_GRANDFATHERAADHAARNUMBER", "_GRANDMOTHERAADHAARNUMBER", "_BROTHERAADHAARNUMBER", "_SISTERAADHAARNUMBER", "_UNCLEAADHAARNUMBER", "_AUNTAADHAARNUMBER", "_GRANDFATHERPANNUMBER", "_GRANDMOTHERPANNUMBER", "_BROTHERPANNUMBER", "_SISTERPANNUMBER", "_GRANDFATHERMOBILENUMBER", "_GRANDMOTHERMOBILENUMBER", "_BROTHERMOBILENUMBER", "_SISTERMOBILENUMBER", "_GRANDFATHERDATEOFBIRTH", "_GRANDMOTHERDATEOFBIRTH", "_BROTHERDATEOFBIRTH", "_SISTERDATEOFBIRTH", "_WIFEAADHAARNUMBER", "_HUSBANDAADHAARNUMBER", "_WIFEPANNUMBER", "_HUSBANDPANNUMBER", "_WIFEMOBILENUMBER", "_HUSBANDMOBILENUMBER", "_DAUGHTERAADHAARNUMBER", "_SONAADHAARNUMBER", "_DAUGHTERPANNUMBER", "_SONPANNUMBER", "_HOMEADDRESSVALUE", "_PERMANENTADDRESSVALUE", "_CURRENTADDRESSVALUE", "_CORRESPONDENCEADDRESSVALUE", "_OFFICEADDRESSVALUE", "_WORKADDRESSVALUE", "_NATIVEADDRESSVALUE", "_VILLAGEADDRESSVALUE", "_DISTRICTADDRESSVALUE", "_PINCODEVALUE", "_POSTALCODEVALUE", "_ZIPCODEVALUE", "_AREACODEVALUE", "_LATITUDEVALUEVALUE", "_LONGITUDEVALUEVALUE", "_GPSCOORDINATESVALUE", "_LOCATIONHISTORYVALUE", "_TRAVELHISTORYVALUE", "_BROWSINGHISTORYVALUE", "_SEARCHHISTORYVALUE", "_CALLHISTORYVALUE", "_CHATHISTORYVALUE", "_MESSAGEHISTORYVALUE", "_CONTACTLISTVALUE", "_PHOTOLIBRARYVALUE", "_VIDEOLIBRARYVALUE", "_FASTINGBLOODSUGARVALUE", "_RANDOMBLOODSUGARVALUE", "_HBA1CRESULTVALUE", "_CHOLESTEROLRESULTVALUE", "_TRIGLYCERIDERESULTVALUE", "_CREATININERESULTVALUE", "_UREARESULTVALUE", "_BILIRUBINRESULTVALUE", "_ALBUMINRESULTVALUE", "_PLATELETRESULTVALUE", "_HEMOGLOBINRESULTVALUE", "_WBCRESULTVALUE", "_POTASSIUMRESULTVALUE", "_MAGNESIUMRESULTVALUE", "_CHLORIDERESULTVALUE", "_FERRITINRESULTVALUE", "_VITAMINDRESULTVALUE", "_VITAMINB12RESULTVALUE", "_THYROIDRESULTVALUE", "_PROGESTERONERESULTVALUE", "_TESTOSTERONERESULTVALUE", "_PREGNANCYRESULTVALUE", "_BLOODGROUPVALUE", "_RHFACTORVALUE", "_ALLERGYHISTORYVALUE", "_MEDICALHISTORYVALUE", "_SURGICALHISTORYVALUE", "_FAMILYHISTORYVALUE", "_DIAGNOSISVALUEVALUE", "_PRESCRIPTIONVALUEVALUE", "_MEDICATIONVALUEVALUE", "_DOSAGEVALUEVALUE", "_VACCINATIONVALUEVALUE", "_COVIDVACCINEVALUE", "_POLIOVACCINEVALUE", "_HEPATITISVALUEVALUE", "_MENTALHEALTHVALUE", "_DEPRESSIONVALUEVALUE", "_ANXIETYVALUEVALUE", "_DISABILITYVALUEVALUE", "_BLOODPRESSUREVALUE", "_SYSTOLICVALUEVALUE", "_DIASTOLICVALUEVALUE", "_PULSERATEVALUE", "_HEARTRATEVALUEVALUE", "_OXYGENSATURATIONVALUE", "_SPO2VALUEVALUE", "_BODYMASSINDEXVALUE", "_HEIGHTVALUEVALUE", "_WEIGHTVALUEVALUE", "_WAISTVALUEVALUE", "_SAVINGSACCOUNTBALANCEVALUE", "_SALARYACCOUNTBALANCEVALUE", "_JOINTACCOUNTBALANCEVALUE", "_NRIACCOUNTBALANCEVALUE", "_FCNRBALANCEVALUE", "_RECURRINGDEPOSITVALUE", "_FIXEDDEPOSITVALUE", "_DEMATBALANCEVALUE", "_TRADINGBALANCEVALUE", "_CRYPTOBALANCEVALUE", "_WALLETBALANCEVALUE", "_PAYTMBALANCEVALUE", "_PHONEPEBALANCEVALUE", "_GPAYBALANCEVALUE", "_CREDITCARDOUTSTANDINGVALUE", "_CREDITCARDDUEVALUE", "_MINIMUMDUEVALUE", "_TOTALDUEVALUE", "_OVERDRAFTLIMITVALUE", "_CASHCREDITLIMITVALUE", "_PERSONALLOANBALANCEVALUE", "_HOMELOANBALANCEVALUE", "_CARLOANBALANCEVALUE", "_EDUCATIONLOANBALANCEVALUE", "_GOLDLOANBALANCEVALUE", "_BUSINESSLOANBALANCEVALUE", "_AGRICULTURELOANVALUE", "_KISANLOANVALUE", "_MUDRALOANVALUE", "_STARTUPLOANVALUE", "_MONTHLYINCOMEVALUE", "_ANNUALINCOMEVALUE", "_FAMILYINCOMEVALUE", "_HOUSEHOLDINCOMEVALUE", "_RENTALINCOMEVALUE", "_BUSINESSINCOMEVALUE", "_AGRICULTUREINCOMEVALUE", "_PENSIONINCOMEVALUE", "_INTERESTINCOMEVALUE", "_DIVIDENDINCOMEVALUE", "_CAPITALGAINVALUE", "_TAXABLEINCOMEVALUE", "_NETWORTHVALUEVALUE", "_ASSETVALUEVALUE", "_LIABILITYVALUEVALUE", "_PROPERTYVALUEVALUE", "_LANDVALUEVALUE", "_HOUSEVALUEVALUE", "_VEHICLEVALUEVALUE", "_JEWELLERYVALUEVALUE", "_GOLDVALUEVALUE", "_SILVERVALUEVALUE", "_INSURANCECOVERVALUE", "_SUMASSUREDVALUE", "_MATURITYVALUEVALUE", "_SURRENDERVALUEVALUE", "_CLAIMAMOUNTVALUE", "_CLAIMSTATUSVALUE", "_STUDENTPERCENTAGEVALUE", "_STUDENTPERCENTILEVALUE", "_STUDENTRANKVALUE", "_STUDENTDIVISIONVALUE", "_STUDENTRESULTVALUE", "_EXAMRESULTVALUE", "_BOARDRESULTVALUE", "_SEMESTERRESULTVALUE", "_INTERNALMARKSVALUE", "_PRACTICALMARKSVALUE", "_THEORYMARKSVALUE", "_VIVAMARKSVALUE", "_ASSIGNMENTMARKSVALUE", "_PROJECTMARKSVALUE", "_ATTENDANCEPERCENTAGEVALUE", "_SCHOLARSHIPAMOUNTVALUE", "_FELLOWSHIPAMOUNTVALUE", "_STIPENDAMOUNTVALUE", "_HOSTELFEESVALUE", "_TRANSPORTFEESVALUE", "_LIBRARYFEESVALUE", "_LABFEESVALUE", "_ADMISSIONFEESVALUE", "_DEVELOPMENTFEESVALUE", "_EMPLOYEESALARYVALUE", "_EMPLOYEECTCVALUE", "_EMPLOYEEPFVALUE", "_EMPLOYEEESIVALUE", "_EMPLOYEETDSVALUE", "_EMPLOYEEBONUSAMOUNTVALUE", "_EMPLOYEEINCENTIVEVALUE", "_EMPLOYEEALLOWANCEVALUE", "_EMPLOYEEDEDUCTIONVALUE", "_EMPLOYEENETPAYVALUE", "_EMPLOYEEGROSSPAYVALUE", "_EMPLOYEEBASICPAYVALUE", "_EMPLOYEEHRAVALUE", "_EMPLOYEEDAVALUE", "_EMPLOYEETAVALUE", "_COURTCASEVALUEVALUE", "_FIRNUMBERVALUE", "_POLICECASEVALUE", "_LEGALNOTICEVALUE", "_COURTORDERVALUE", "_BAILAMOUNTVALUE", "_FINEAMOUNTVALUE", "_PENALTYAMOUNTVALUE", "_CHALLANAMOUNTVALUE", "_TRAFFICCHALLANVALUE", "_VEHICLECHALLANVALUE", "_AADHAARQRVALUE", "_PANPHOTOVALUE", "_PANQRVALUE", "_PASSPORTPHOTOVALUE", "_PASSPORTQRVALUE", "_VOTERPHOTOVALUE", "_DRIVINGLICENCEPHOTO", "_BIRTHCERTIFICATEPHOTO", "_MARRIAGECERTIFICATEPHOTO", "_DEATHCERTIFICATEPHOTO", "_CASTECERTIFICATEPHOTO", "_INCOMECERTIFICATEPHOTO", "_DOMICILECERTIFICATEPHOTO", "_RESIDENCECERTIFICATEPHOTO", "_MIGRATIONCERTIFICATEPHOTO", "_TRANSFERCERTIFICATEPHOTO", "_CHARACTERCERTIFICATEPHOTO", "_ADOPTIONCERTIFICATEPHOTO", "_DIVORCEDECREEPHOTO", "_FATHERPHOTOVALUE", "_MOTHERPHOTOVALUE", "_SPOUSEPHOTOVALUE", "_CHILDPHOTOVALUE", "_GUARDIANPHOTOVALUE", "_NOMINEEPHOTOVALUE", "_BENEFICIARYPHOTOVALUE", "_EMERGENCYCONTACTPHOTO", "_NEXTOFKINPHOTO", "_SIBLINGPHOTOVALUE", "_FATHERAADHAARNUMBER", "_MOTHERAADHAARNUMBER", "_SPOUSEAADHAARNUMBER", "_CHILDAADHAARNUMBER", "_GUARDIANAADHAARNUMBER", "_NOMINEEAADHAARNUMBER", "_FATHERPANNUMBER", "_MOTHERPANNUMBER", "_SPOUSEPANNUMBER", "_CHILDPANNUMBER", "_GUARDIANPANNUMBER", "_NOMINEEPANNUMBER", "_FATHERPASSPORTNUMBER", "_MOTHERPASSPORTNUMBER", "_SPOUSEPASSPORTNUMBER", "_CHILDPASSPORTNUMBER", "_FATHERMOBILENUMBER", "_MOTHERMOBILENUMBER", "_SPOUSEMOBILENUMBER", "_CHILDMOBILENUMBER", "_GUARDIANMOBILENUMBER", "_NOMINEEMOBILENUMBER", "_FATHEREMAILADDRESS", "_MOTHEREMAILADDRESS", "_SPOUSEEMAILADDRESS", "_CHILDEMAILADDRESS", "_GUARDIANEMAILADDRESS", "_NOMINEEEMAILADDRESS", "_FATHERDATEOFBIRTH", "_MOTHERDATEOFBIRTH", "_SPOUSEDATEOFBIRTH", "_CHILDDATEOFBIRTH", "_GUARDIANDATEOFBIRTH", "_NOMINEEDATEOFBIRTH", "_FATHERAGEVALUE", "_MOTHERAGEVALUE", "_SPOUSEAGEVALUE", "_CHILDAGEVALUE", "_HBA1CVALUEVALUE", "_FASTINGINSULINVALUE", "_POSTPRANDIALGLUCOSEVALUE", "_BLOODSUGARVALUEVALUE", "_BLOODUREAVALUE", "_SODIUMVALUEVALUE", "_CALCIUMVALUEVALUE", "_PHOSPHORUSVALUE", "_BICARBONATEVALUE", "_GLOBULINVALUE", "_SGPTVALUE", "_BNPVALUE", "_DDIMERVALUE", "_LIPASEVALUE", "_TSHVALUEVALUE", "_FREET4VALUE", "_PROLACTINVALUEVALUE", "_ESTRADIOLVALUE", "_AMHVALUE", "_CORTISOLVALUEVALUE", "_ALDOSTERONEVALUE", "_INSULINVALUEVALUE", "_GLUCAGONVALUE", "_VITAMINB12VALUEVALUE", "_IRONVALUEVALUE", "_TRANSFERRINVALUE", "_HOMOCYSTEINEVALUE", "_HDLVALUEVALUE", "_NONHDLVALUE", "_LIPOPROTEINVALUE", "_RBCVALUEVALUE", "_HEMATOCRITVALUE", "_LYMPHOCYTEVALUE", "_EOSINOPHILVALUE", "_RETICULOCYTEVALUE", "_URINEGLUCOSEVALUE", "_URINEPHVALUE", "_URINERBCVALUE", "_STOOLOCCULTVALUE", "_SPUTUMCULTUREVALUE", "_URINECULTUREVALUE", "_HIVVALUEVALUE", "_HCVVALUE", "_DENGUENS1VALUE", "_WIDALVALUE", "_COVIDANTIGENVALUE", "_INFLUENZAVALUE", "_ANAVALUE", "_RHEUMATOIDFACTORVALUE", "_IGEVALUE", "_IGAVALUE", "_PSAVALUE", "_CA125VALUE", "_CA153VALUE", "_BANKACCOUNTBALANCEVALUE", "_CURRENTACCOUNTBALANCEVALUE", "_LOANACCOUNTBALANCEVALUE", "_DEBITCARDBALANCEVALUE", "_UPIBALANCEVALUE", "_MUTUALFUNDBALANCEVALUE", "_NPSBALANCEVALUE", "_EPFBALANCEVALUE", "_CARLOANEMIVALUE", "_EDUCATIONLOANEMIVALUE", "_BUSINESSLOANEMIVALUE", "_HOMELOANINTERESTVALUE", "_PERSONALLOANINTERESTVALUE", "_GOLDLOANINTERESTVALUE", "_DEBITCARDLIMITVALUE", "_NEFTLIMITVALUE", "_IMPSLIMITVALUE", "_POSLIMITVALUE", "_ANNUALSALARYVALUE", "_GROSSSALARYVALUE", "_TAKEHOMESALARYVALUE", "_BONUSVALUEVALUE", "_COMMISSIONVALUEVALUE", "_ALLOWANCEVALUEVALUE", "_PFDEDUCTIONVALUE", "_PROFESSIONALTAXVALUE", "_MAINTENANCEVALUEVALUE", "_WATERBILLVALUE", "_BROADBANDBILLVALUE", "_DTHBILLVALUE", "_HEALTHPREMIUMVALUE", "_MOTORPREMIUMVALUE", "_HOMEPREMIUMVALUE", "_TDSVALUEVALUE", "_ADVANCETAXVALUE", "_INCOMETAXVALUEVALUE", "_STAMPDUTYVALUE", "_SHAREQUANTITYVALUE", "_MUTUALFUNDNAVVALUE", "_BONDYIELDVALUE", "_GOLDWEIGHTVALUE", "_PROPERTYPRICEVALUE", "_VEHICLELOANVALUE", "_STUDENTMARKSVALUE", "_STUDENTCGPAVALUE", "_STUDENTGRADEVALUE", "_STUDENTATTENDANCEVALUE", "_TUITIONFEESVALUE", "_EXAMFEESVALUE", "_EMPLOYEEBONUSVALUE", "_EMPLOYEELEAVEVALUE", "_EMPLOYEEGRATUITYVALUE", "_ADMITCARDNUMBER", "_ADOPTIONCERTIFICATENUMBER", "_AVAILABLECREDITVALUE", "_B12LEVEL", "_BANKSTATEMENTNUMBER", "_BILLINGCYCLEVALUE", "_BIOPSYREPORTNUMBER", "_BIRTHCERTIFICATENUMBER", "_BLOODDONORIDNUMBER", "_BLOODRELATIONVALUE", "_BLOODREPORTNUMBER", "_CASTECERTIFICATENUMBER", "_CHARACTERCERTIFICATENUMBER", "_CHILDNAMEVALUE", "_CLIENTIDNUMBERVALUE", "_COLLEGEIDNUMBER", "_CREATININEVALUEVALUE", "_CREDITCARDSTATEMENTNUMBER", "_CREDITLIMITAMOUNT", "_CRPVALUE", "_CTREPORTNUMBER", "_CUSTOMERIDVALUE", "_CUSTOMSBILLNUMBER", "_DEATHCERTIFICATENUMBER", "_DELIVERYCHALLANNUMBER", "_DIAGNOSISNAMEVALUE", "_DISABILITYPENSIONNUMBER", "_DIVORCEDECREENUMBER", "_DOMICILECERTIFICATENUMBER", "_DOSAGEAMOUNTVALUE", "_DRIVINGLICENCEADDRESS", "_ECGREPORTNUMBER", "_EEGREPORTNUMBER", "_EMERGENCYCONTACTNAMEVALUE", "_EMERGENCYCONTACTNUMBERVALUE", "_EMPLOYEECODEVALUE", "_EPICNUMBERVALUE", "_ESICNUMBERVALUE", "_ESRVALUE", "_EWAYBILLNUMBER", "_EXAMROLLNUMBER", "_FACULTYIDNUMBER", "_FASTINGGLUCOSEVALUE", "_FERRITINVALUE", "_FITNESSCERTIFICATENUMBER", "_FOLATELEVEL", "_FOREXCARDNUMBER", "_FORM16NUMBER", "_FORM26ASNUMBER", "_GIFTDEEDNUMBER", "_GRATUITYACCOUNTNUMBER", "_GSTRETURNFILINGNUMBER", "_GUARDIANNAMEVALUE", "_HALLTICKETNUMBERVALUE", "_HEMOGLOBINVALUE", "_HOSPITALADMISSIONDATE", "_HOSPITALDISCHARGEDATE", "_HOSPITALUHIDNUMBER", "_ICDCODEVALUE", "_INCOMECERTIFICATENUMBER", "_INSURANCECERTIFICATENUMBER", "_INSURANCEPOLICYHOLDERNAME", "_INTERESTCHARGEDVALUE", "_INVOICENUMBERVALUE", "_ITRACKNOWLEDGEMENTNUMBER", "_KISANCREDITCARDNUMBER", "_LABREPORTNUMBERVALUE", "_LATEFEEVALUE", "_LEASEAGREEMENTNUMBER", "_LOANSTATEMENTNUMBER", "_MARRIAGECERTIFICATENUMBER", "_MEDICINENAMEVALUE", "_MIGRATIONCERTIFICATENUMBER", "_MINIMUMDUEVALUE", "_MRIREPORTNUMBER", "_NEXTOFKINNAMEVALUE", "_OLDAGEPENSIONNUMBER", "_OPERATIONNAMEVALUE", "_ORGANDONORIDNUMBER", "_OUTSTANDINGAMOUNTVALUE", "_PANDATEOFBIRTH", "_PANFATHERSNAME", "_PASSPORTFATHERSNAME", "_PASSPORTMOTHERSNAME", "_PASSPORTSPOUSENAME", "_PATIENTUHIDNUMBER", "_PAYSLIPNUMBER", "_PENSIONACCOUNTVALUE", "_PFUANVALUE", "_PLATELETCOUNTVALUE", "_PMJAYCARDNUMBER", "_POLLUTIONCERTIFICATENUMBER", "_POSTPRANDIALVALUE", "_POWEROFATTORNEYNUMBER", "_PRESCRIPTIONIDNUMBER", "_PROPERTYDOCUMENTNUMBER", "_PURCHASEORDERNUMBER", "_RATIONCARDHOLDERNAME", "_RBCCOUNTVALUE", "_REGISTRATIONCERTIFICATENUMBER", "_RENTAGREEMENTNUMBER", "_RESIDENCECERTIFICATENUMBER", "_RESPIRATORYRATEVALUE", "_ROUTEPERMITNUMBER", "_SALARYSLIPNUMBER", "_SALESDEEDNUMBER", "_SALESORDERNUMBER", "_SCANREPORTNUMBERVALUE", "_SCHOLARSHIPIDNUMBER", "_SHIPPINGBILLNUMBER", "_SIBLINGNAMEVALUE", "_SPO2VALUE", "_SPOUSENAMEVALUE", "_STAFFIDNUMBER", "_STATEMENTDATEVALUE", "_STUDENTROLLNUMBER", "_SURGERYNAMEVALUE", "_TDSRETURNFILINGNUMBER", "_TOTALCHOLESTEROLVALUE", "_TRANSFERCERTIFICATENUMBER", "_TRAVELCARDNUMBER", "_TRIGLYCERIDEVALUE", "_ULTRASOUNDREPORTNUMBER", "_UNIVERSITYROLLNUMBER", "_UREAVALUE", "_URINEREPORTNUMBER", "_VEHICLEOWNERADDRESS", "_VEHICLEOWNERNAME", "_VEHICLEPERMITNUMBER", "_VITAMINB12LEVEL", "_VOTERADDRESSVALUE", "_VOTERAGEVALUE", "_WBCCOUNTVALUE", "_WIDOWPENSIONNUMBER", "_WILLDOCUMENTNUMBER", "_XRAYREPORTNUMBER", "_WALLET_FILE", "_SEED_FILE", "_MNEMONIC_FILE", "_COOKIE_FILE", "_AUTH_FILE", "_KEYSTORE_FILE", "_VAULT_FILE", "_WALLET_DIR", "_SEED_DIR", "_MNEMONIC_DIR", "_COOKIE_DIR", "_AUTH_DIR", "_KEYSTORE_DIR", "_VAULT_DIR",
         "_INSTALL_DIR", "_BASE_DIR", "_PROJECT_DIR",
         "_REPO_DIR", "_BUILD_DIR", "_OUTPUT_DIR",
         "_ARTIFACT_DIR", "_DOWNLOAD_DIR",
         "_UPLOAD_DIR", "_BACKUP_DIR", "_ARCHIVE_DIR",
         "_MEDIA_DIR", "_DOCUMENT_DIR",
         "_DESKTOP_DIR", "_PREFIX", "_ROOT",
         # prod22-d temp/work/source/toolchain dir
         # locators exactly like the install/project
         # families above; toolchain homes (CARGO_HOME
         # and kin) and GUI XDG locators stay keepable.
         "_TEMP_DIR", "_WORK_DIR", "_SRC_DIR",
         "_LIB_DIR", "_BIN_DIR", "_INCLUDE_DIR",
         "_SHARE_DIR", "_DOC_DIR", "_MAN_DIR",
         "_INFO_DIR", "_LOCALE_DIR", "_FONT_DIR",
         "_ICON_DIR", "_THEME_DIR", "_PLUGIN_DIR",
         "_EXTENSION_DIR", "_MODULE_DIR",
         "_PACKAGE_DIR", "_VENDOR_DIR", "_DEPS_DIR",
         "_TARGET_DIR", "_DIST_DIR", "_RELEASE_DIR",
         "_DEBUG_DIR"))


# Only real executable extensions may ride PATHEXT into a
# child or the resolver (prod4-d): .PY/.JS/.VBS/.PS1 entries
# turn a bare name into script execution via association.
_PATHEXT_ALLOWED = (".COM", ".EXE", ".BAT", ".CMD")


def _sanitised_path(value: str) -> str:
    """PATH with only absolute entries, order preserved.

    The resolver already searches absolute entries only, but
    the child inherited the raw PATH (prod4-d): a relative
    or empty entry (cwd on Windows) let anything the child
    itself spawned by bare name resolve to a planted binary
    in the daemon's cwd."""
    seen = set()
    entries = []
    for entry in value.split(os.pathsep):
        if any(c != " " and (ord(c) < 32 or c.isspace())
               for c in entry):
            continue
        cleaned = entry.strip(" ").strip('"').strip(" ")
        # UNC entries search a network share by bare name
        # (prod7-d): a planted binary there is the cwd
        # problem at network distance.
        if not cleaned or not _is_absolute_path(cleaned) \
                or cleaned.startswith(("\\\\", "//")) \
                or any(ord(c) < 32 for c in cleaned):
            continue
        if _is_windows_spelling(cleaned):
            # One canonical spelling in the child PATH
            # too (prod13-d); an ADS/reserved-device
            # entry names no plain directory to search.
            canon = _windows_canonical(
                cleaned, allow_trailing_sep=True)
            if canon is None:
                continue
            cleaned = canon
        marker = _path_key(cleaned)
        if marker in seen:
            continue
        seen.add(marker)
        entries.append(cleaned)
    return os.pathsep.join(entries) if entries else os.defpath


_LOCATOR_VARS = frozenset({
    "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC",
    "SHELL", "TEMP", "TMP", "TMPDIR", "HOME", "USERPROFILE",
    "APPDATA", "LOCALAPPDATA", "PROGRAMFILES",
    "PROGRAMFILES(X86)", "PROGRAMDATA", "XAUTHORITY",
    "XDG_RUNTIME_DIR", "XDG_CONFIG_HOME", "XDG_DATA_HOME",
})


def scrubbed_env(source=None, extra_keep: Iterable[str] = (),
                 overrides: Optional[Dict[str, str]] = None
                 ) -> Dict[str, str]:
    """Allowlisted child environment from ``source`` (os.environ).

    Key matching is case-insensitive (Windows env names are),
    original spelling is preserved, LC_* locale vars pass, and
    ``extra_keep`` names specific additional variables a lane
    genuinely needs (build tools, fontconfig) -- except
    code-loading variables, which extra_keep cannot
    resurrect. PATH is reduced to absolute entries and
    PATHEXT to executable extensions. Overrides win.
    """
    src = os.environ if source is None else source
    keep = _ENV_KEEP | {str(k).upper() for k in extra_keep or ()}
    env: Dict[str, str] = {}
    seen_upper = set()
    for key, value in dict(src).items():
        if not isinstance(key, str) or not isinstance(value, str):
            continue
        # A NUL in a name/value makes Popen raise instead
        # of spawning; an "=" in a name corrupts the env
        # block.  Duplicate-case names (Path + PATH) are
        # one variable on Windows with an undefined winner
        # in the child, so first spelling wins here and
        # the duplicate never rides along (prod7-d).
        if not key or "=" in key or "\x00" in key \
                or "\x00" in value \
                or any(ord(c) < 32 and c != "\t"
                       for c in value):
            # Control characters (prod8-d): a newline in a
            # kept value forges log/config lines in any
            # child that records its environment, and a
            # PATH/locator spelling carrying one is never
            # the plain path it claims to be.
            continue
        upper = key.upper()
        if upper in seen_upper:
            continue
        seen_upper.add(upper)
        if _code_loading_var(upper):
            continue
        if upper in keep or upper.startswith("LC_"):
            env[key] = value
    for key in list(env):
        if key.upper() == "PATH":
            env[key] = _sanitised_path(env[key])
        elif key.upper() == "PATHEXT":
            exts = []
            for entry in env[key].split(";"):
                ext = entry.strip().upper()
                if ext and not ext.startswith("."):
                    ext = "." + ext
                if ext in _PATHEXT_ALLOWED:
                    exts.append(ext)
            env[key] = ";".join(
                dict.fromkeys(exts)) or ";".join(_PATHEXT_ALLOWED)
    # Locator variables the allowlist keeps (prod6-d): a
    # relative TEMP/TMPDIR puts child temp files in the
    # daemon's cwd, a relative SHELL/COMSPEC resolves a
    # planted shell there, and a spoofed SYSTEMROOT/WINDIR
    # redirects the system-tool resolution above.  PATH
    # entries were already reduced to absolute spellings;
    # these single-path locators get the same rule, and
    # COMSPEC must at least name cmd.exe.  Dropping the
    # variable lets the child fall back to its own default
    # instead of the planted one.
    for key in list(env):
        upper = key.upper()
        if upper not in _LOCATOR_VARS:
            continue
        value = env[key].strip(" ").strip('"').strip(" ")
        if any(c != " " and (ord(c) < 32 or c.isspace())
               for c in value):
            del env[key]
            continue
        # A UNC SYSTEMROOT/WINDIR/COMSPEC/SHELL resolves
        # the system tool / shell off a network share
        # (prod7-d), the spoofed-locator problem at
        # network distance; a SHELL carrying arguments
        # ("/bin/bash -c ...") is a command, not a path.
        unc = value.startswith(("\\\\", "//"))
        if upper == "SYSTEMDRIVE":
            ok = bool(len(value) == 2 and value[1] == ":"
                      and value[0].isascii()
                      and value[0].isalpha()) \
                or (_is_absolute_path(value) and not unc)
        elif upper == "COMSPEC":
            ok = _is_absolute_path(value) and not unc \
                and value.replace(
                    "\\", "/").rsplit("/", 1)[-1].lower() \
                == "cmd.exe"
        elif upper in ("SYSTEMROOT", "WINDIR", "SHELL"):
            ok = _is_absolute_path(value) and not unc \
                and not re.search(r"\s[-/]", value)
        else:
            # Every locator, not just the system ones
            # (prod8-d): a UNC HOME/APPDATA points vendor
            # CLIs at a network-share config/credential
            # store, a UNC TEMP puts child temp files (and
            # anything that later executes from them) on
            # the share.  Same network-distance spoof.
            ok = _is_absolute_path(value) and not unc
        if not ok:
            del env[key]
        else:
            # The judged spelling is the kept spelling: a
            # quoted/space-padded locator kept verbatim is
            # a different path to the child than the one
            # validated here (prod10-d).
            env[key] = value
    if not any(k.upper() == "PATH" for k in env):
        env["PATH"] = os.defpath
    if overrides:
        # Overrides are the lane's chosen values and win,
        # code-loading names included -- but the env
        # block itself must stay well-formed (prod10-d):
        # a duplicate-case name (Path beside PATH) has an
        # undefined winner on Windows, and a NUL/control
        # name or value makes Popen raise or forges
        # log/config lines in the child.  Replace the
        # existing spelling case-insensitively; drop the
        # malformed entry, never the whole environment.
        for key, value in overrides.items():
            key, value = str(key), str(value)
            if not key or "=" in key or "\x00" in key \
                    or "\x00" in value or any(
                        ord(c) < 32 and c != "\t"
                        for c in value):
                continue
            for existing in list(env):
                if existing.upper() == key.upper() \
                        and existing != key:
                    del env[existing]
            env[key] = value
    return env


def _is_absolute_path(path: str) -> bool:
    if os.path.isabs(path):
        return True
    # Windows drive/UNC spellings are absolute even when this
    # code is judged on POSIX (build-tool resolution tests).
    # An ASCII drive letter only (prod14-d): a fullwidth
    # letter before the colon is a filename character,
    # not a drive, and canonicalising it trusted a
    # different file than the one spelled.
    return bool(len(path) >= 3 and path[1] == ":"
                and path[0].isascii() and path[0].isalpha()
                and path[2] in "\\/") or path.startswith("\\\\")


# GUI session locators a launched browser/app needs to reach
# the user's desktop (same set SystemActions._spawn keeps).
# Paths/addresses, not credentials; everything else stays
# allowlisted out. Long-lived GUI launches pass these as
# extra_keep so scrubbing keys does not strand the app
# without a display.
GUI_ENV_KEEP = ("DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY",
                "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS",
                "XDG_CONFIG_HOME", "XDG_DATA_HOME")


def is_absolute_executable_path(path) -> bool:
    """True for an absolute program path spelling.

    Long-lived launches (Chrome) build argv elsewhere; a bare
    or relative argv[0] would resolve through cwd first on
    Windows, so callers refuse it instead of spawning it.
    """
    return isinstance(path, str) and bool(path.strip(" ")) \
        and "\x00" not in path \
        and not any(c != " " and (ord(c) < 32 or c.isspace())
                    for c in path) \
        and _is_absolute_path(path.strip(" "))


def _is_windows_spelling(path: str) -> bool:
    # An ASCII drive letter only (prod14-d): a fullwidth
    # letter before the colon is a filename character,
    # not a drive, and canonicalising it trusted a
    # different file than the one spelled.
    return bool(len(path) >= 3 and path[1] == ":"
                and path[0].isascii() and path[0].isalpha()
                and path[2] in "\\/") or path.startswith("\\\\")


def _lexical_norm_path(path: str) -> str:
    """``path`` with ``.``/``..`` components resolved lexically.

    Windows directory identity is lexical before it is
    physical: ``C:\\Tools\\..\\Repo`` and ``C:\\Repo\\.`` are
    the cwd however they are spelled, and a Windows spelling
    judged on POSIX cannot be realpath'ed there to learn
    that (run50: a ``..`` spelling walked a cwd shadow past
    the which-hit fence). ``..`` never climbs above the
    drive/UNC root, matching Windows resolution.
    """
    drive, rest = os.path.splitdrive(path)
    rooted = rest.startswith(("/", "\\"))
    parts = []
    for part in re.split(r"[\\/]+", rest):
        if not part or part == ".":
            continue
        if part == "..":
            if parts:
                parts.pop()
            elif not drive and not rooted:
                parts.append(part)
            continue
        parts.append(part)
    sep = "\\" if os.name == "nt" \
        or _is_windows_spelling(path) else "/"
    if drive and rooted:
        prefix = drive + sep
    elif drive:
        prefix = drive
    elif rooted:
        prefix = sep
    else:
        prefix = ""
    return prefix + sep.join(parts) if parts else (
        prefix or ".")


# An 8.3 alias component (``RUNNER~1``, ``PYTHON~1.EXE``):
# stored uppercase, and not a case variant of the long name
# it aliases (``runneradmin``), so a listing walk matching
# case-folded names alone can never respell it (run51: a
# which hit under ``C:\\Users\\runner~1\\...`` fell through
# the walk and returned the raw short/upper spelling).
_SHORT_COMPONENT = re.compile(
    r"[^.\\/]{1,8}~\d+(?:\.[^.\\/]{1,3})?\Z")


def _long_path_name(path: str) -> Optional[str]:
    """Long form of an 8.3 short path, or None (seam).

    ``GetLongPathNameW`` via ctypes on real Windows only:
    ``sys.platform`` gates the call, not ``os.name``, which
    tests fake to simulate Windows semantics on POSIX --
    those tests monkeypatch this seam with a short->long
    mapping instead. Any failure (missing path, no kernel32,
    UNC, which could block on a network share) is None and
    callers fall back to the spelling they were given. A
    missing final component still expands its parent, so
    directory identity is decidable for a not-yet-existing
    leaf under a short directory.
    """
    if sys.platform != "win32" or not isinstance(path, str) \
            or not path or "\x00" in path \
            or path.startswith(("\\\\", "//")):
        return None
    try:
        import ctypes
        get_long = ctypes.windll.kernel32.GetLongPathNameW
        get_long.argtypes = [ctypes.c_wchar_p,
                             ctypes.c_wchar_p, ctypes.c_uint]
        get_long.restype = ctypes.c_uint

        def _call(candidate: str) -> Optional[str]:
            size = get_long(candidate, None, 0)
            for _ in range(2):
                if not size:
                    return None
                buffer = ctypes.create_unicode_buffer(size)
                written = get_long(candidate, buffer, size)
                if not written:
                    return None
                if written < size:
                    return buffer.value
                size = written + 1
            return None

        spelled = path.replace("/", "\\") \
            if _is_windows_spelling(path) else path
        result = _call(spelled)
        if result is None:
            parent, _, leaf = spelled.rpartition("\\")
            if parent and leaf:
                expanded_parent = _call(parent)
                if expanded_parent:
                    result = expanded_parent.rstrip("\\") \
                        + "\\" + leaf
        if result and result.startswith("\\\\?\\UNC\\"):
            result = "\\\\" + result[8:]
        elif result and result.startswith("\\\\?\\"):
            result = result[4:]
        return result or None
    except (OSError, AttributeError, TypeError,
            ValueError):  # seam must never break resolution
        return None


def _expanded_path(path: str) -> str:
    """``path`` with 8.3 components expanded, else as given.

    Only under Windows semantics (real or simulated): a
    POSIX path on a POSIX host is never rewritten. The seam
    is consulted defensively -- a failing expansion is the
    identity, never an exception into resolution.
    """
    if os.name != "nt" and not _is_windows_spelling(path):
        return path
    if path.startswith(("\\\\", "//")):
        return path
    try:
        expanded = _long_path_name(_lexical_norm_path(path))
    except (OSError, AttributeError, TypeError,
            ValueError):  # see _long_path_name
        expanded = None
    if isinstance(expanded, str) and expanded.strip() \
            and "\x00" not in expanded:
        # An expansion that loses the root is not an
        # expansion: GetLongPathNameW on a drive root, or a
        # seam returning a drive-relative/relative spelling
        # ("C:" for "C:\\"), names the drive's cwd, not
        # the path judged -- listing there returned None
        # for every real file under a short directory on
        # Windows (run52). Root/drive must survive.
        # Lexical drive parse: a Windows spelling judged
        # on POSIX has no splitdrive drive there.
        def _split_drive(_p):
            if len(_p) >= 2 and _p[1] == ":" \
                    and _p[0].isascii() and _p[0].isalpha():
                return _p[:2], _p[2:]
            return os.path.splitdrive(_p)
        _drive, _rest = _split_drive(path)
        _edrive, _erest = _split_drive(expanded)
        if _drive and _edrive.casefold() != _drive.casefold():
            return path
        if _rest.startswith(("/", "\\")) and not \
                _erest.startswith(("/", "\\")):
            return path
        return expanded
    return path


def _canonical_short_case(path: str) -> str:
    """8.3 components uppercased, the rest as spelled.

    The short alias is a real on-disk spelling and the form
    PATH/TEMP supplied, so resolution preserves it (callers
    comparing against the directory they named keep
    matching); only its case canonicalises, exactly as a
    long component respells to its on-disk case.
    """
    if os.name != "nt" and not _is_windows_spelling(path):
        return path
    drive, rest = os.path.splitdrive(path)
    if drive:
        drive = drive.upper()
    parts = re.split(r"([\\/]+)", rest)
    parts = [part.upper() if _SHORT_COMPONENT.match(part)
             else part for part in parts]
    return drive + "".join(parts)


def _strip_device_prefix(path: str) -> str:
    r"""Windows device-namespace spelling as its plain path.

    \\?\C:\Repo and \\.\C:\Repo name the same
    directory as C:\Repo (and \\?\UNC\srv\share is
    \\srv\share), but compare unequal to it as strings
    and realpath preserves the prefix, so a cwd shadow
    spelled through the device namespace walked past the
    which-hit fence (prod9-d).  Identity and canonical
    return both judge the plain spelling.
    """
    if not isinstance(path, str):
        return path
    # Forward-slash and NT-namespace spellings name the
    # same device namespace (prod10-d): //?/C:/Repo and
    # \??\C:\Repo are \\?\C:\Repo however they are
    # spelled, so identity judges the plain path.
    normalised = path.replace("/", "\\") \
        if path.startswith(("//?/", "//./")) else path
    if normalised.startswith("\\??\\"):
        normalised = "\\\\?\\" + normalised[4:]
    lowered = normalised.lower()
    for prefix in ("\\\\?\\unc\\", "\\\\.\\unc\\"):
        if lowered.startswith(prefix):
            return "\\\\" + normalised[len(prefix):]
    for prefix in ("\\\\?\\", "\\\\.\\"):
        if normalised.startswith(prefix):
            return normalised[len(prefix):]
    return path


_RESERVED_DEVICE_COMPONENTS = frozenset(
    # CONIN$/CONOUT$/COM0/LPT0 are reserved exactly
    # like CON/NUL/COM1 (prod15-d; the file tool already
    # refused them), and the superscript spellings
    # COM\u00b9/COM\u00b2/COM\u00b3/LPT\u00b9/LPT\u00b2/
    # LPT\u00b3 name the same devices on Windows.
    {"CON", "PRN", "AUX", "NUL", "CLOCK$",
     "CONIN$", "CONOUT$"}
    | {f"COM{i}" for i in range(0, 10)}
    | {f"LPT{i}" for i in range(0, 10)}
    | {"COM\u00b9", "COM\u00b2", "COM\u00b3",
       "LPT\u00b9", "LPT\u00b2", "LPT\u00b3"})


def _windows_canonical(path: str, *,
                       allow_trailing_sep: bool = False):
    """One canonical spelling for a Windows path, or None.

    Windows strips trailing dots/spaces from EVERY
    component and resolves ./../duplicate separators
    lexically, so ``C:\\Tools.\\.\\npm.cmd``,
    ``C:/Tools//npm.cmd`` and ``C:\\Tools\\npm.cmd``
    are one file however spelled (prod13-d: only the
    final component was canonicalised, the rest rode
    verbatim).  A colon in any component past the drive
    is an NTFS alternate-data-stream spelling, and a
    reserved device component (CON/NUL/COM1/...) names
    a device, not a directory or program: both refuse
    rather than canonicalise into a trusted hit."""
    if not isinstance(path, str) or not path:
        return None
    if path[-1:] in ("\\", "/") \
            and not allow_trailing_sep:
        return None
    rest = path[2:] if len(path) >= 2 \
        and path[1] == ":" and path[0].isascii() \
        and path[0].isalpha() else path
    if ":" in rest:
        return None  # ADS spelling, any component
    normed = _lexical_norm_path(path)
    drive, tail = "", normed
    if len(normed) >= 2 and normed[1] == ":" \
            and normed[0].isascii() and normed[0].isalpha():
        drive, tail = normed[:2], normed[2:]
        if not tail.startswith(("\\", "/")):
            # Drive-relative (``C:Tools\npm.cmd``)
            # names whatever that drive's cwd is, not
            # the rooted path canonicalising it to
            # ``C:\Tools\npm.cmd`` would invent.
            return None
    parts = []
    for part in re.split(r"[\\/]+", tail):
        if not part:
            continue
        stripped = part.rstrip(". ")
        if not stripped:
            return None
        # NFKC folds fullwidth/circled/superscript
        # spellings to the device name they impersonate
        # (prod16-d: com\u2460 and fullwidth com1), and
        # a space before the extension ("con .exe") is
        # stripped by Windows exactly like a trailing
        # one.
        import unicodedata as _ud
        _stem = _ud.normalize(
            "NFKC", stripped.split(".", 1)[0])
        if _stem.rstrip(". ").upper() \
                in _RESERVED_DEVICE_COMPONENTS:
            return None
        parts.append(stripped)
    if not parts:
        return None
    # Separator style follows the root spelling, not a
    # forced backslash: a drive path canonicalises to
    # backslashes (``C:/Tools//npm.cmd`` is
    # ``C:\Tools\npm.cmd``), a UNC spelling keeps its
    # double-separator root so callers still refuse it
    # as a network share instead of a rooted local
    # path, and a forward-slash rooted path judged
    # under simulated Windows semantics on a POSIX
    # host stays the statable path it names --
    # rewriting ``/tmp/.../npm.cmd`` to
    # ``\tmp\...\npm.cmd`` made realpath() resolve it
    # under cwd and refuse every real hit as a cwd
    # shadow (run49-52 neighbours).
    if drive:
        return drive + "\\" + "\\".join(parts)
    if path.startswith(("\\\\", "//")):
        sep = path[0]
        return sep * 2 + sep.join(parts)
    # Root style from the original spelling: the
    # lexical norm above already rewrote separators
    # to backslashes under simulated Windows.
    if path.startswith("/"):
        return "/" + "/".join(parts)
    if path.startswith("\\"):
        return "\\" + "\\".join(parts)
    sep = "\\" if "\\" in path else "/"
    return sep.join(parts)


def _path_key(path: str) -> str:
    """Comparison key for directory identity.

    Windows paths compare case-insensitively however they are
    spelled (``C:\\Tools`` is ``c:\\tools``, ``System32`` is
    ``SYSTEM32``, ``C:\\Tools\\..\\Repo`` is ``C:\\Repo``),
    and that holds for a Windows spelling judged on POSIX
    too. An 8.3 spelling is the same directory as its long
    form (``C:\\Users\\RUNNER~1`` is
    ``C:\\Users\\runneradmin``), so the key expands short
    components before folding: a cwd shadow spelled short
    must not slip past the fence by looking like another
    directory. POSIX paths stay case-sensitive.
    """
    if os.name == "nt" or _is_windows_spelling(path):
        plain = _strip_device_prefix(path)
        key = _lexical_norm_path(
            _expanded_path(plain)).replace(
            "\\", "/").rstrip("/").casefold() or "/"
        # Windows strips trailing dots/spaces from each
        # component: "Repo." and "Repo " are Repo, however
        # the identity is spelled (prod9-d).
        return "/".join(
            part.rstrip(". ") or part
            for part in key.split("/"))
    return os.path.normcase(path)


def _ondisk_variants(directory: str, wanted: str, _cache=None):
    """On-disk names in ``directory`` matching ``wanted``.

    Exact spelling first, then case-folded variants in sorted
    order: the Windows filesystem is case-insensitive but
    case-preserving, so ``npm.CMD`` (the PATHEXT spelling)
    is the file ``npm.cmd`` and the resolved path should say
    so. A case-sensitive host simulating Windows semantics
    needs the same lookup explicitly, since ``isfile`` there
    would miss the variant entirely.
    """
    if _cache is not None and directory in _cache:
        names = _cache[directory]
    else:
        try:
            names = os.listdir(directory)
        except OSError:
            names = []
        if _cache is not None:
            _cache[directory] = names
    folded = wanted.casefold()
    variants = [name for name in names
                if name.casefold() == folded]
    variants.sort(key=lambda name: (name != wanted, name))
    return variants


def _casefold_join(base: str, parts, _cache=None) -> Optional[str]:
    """``base`` + ``parts`` with on-disk case per component.

    Display and filesystem spellings walk separately: an
    8.3 component (``runner~1``) names the long directory
    (``runneradmin``) for listing purposes, but the returned
    path keeps the short alias in its canonical uppercase
    (``RUNNER~1``), the spelling PATH/TEMP supplied. A
    component with no case variant and no short expansion
    into a listed name is missing, however it is spelled.
    """
    display = _canonical_short_case(base)
    current = _expanded_path(base)
    if current != base:
        try:
            os.listdir(current)
        except OSError:
            # Expanded spelling unlistable (seam/alias
            # failure): the raw spelling is a real path
            # Windows opens, so walk that instead of
            # declaring every component missing.
            current = base
    for part in parts:
        variants = _ondisk_variants(current, part, _cache)
        if variants:
            display = os.path.join(display, variants[0])
            current = os.path.join(current, variants[0])
            continue
        # No case variant listed: an 8.3 alias expands to a
        # listed long name, or the component is missing.
        expanded = _expanded_path(os.path.join(current, part))
        long_part = re.split(r"[\\/]+", expanded)[-1]
        if long_part.casefold() == part.casefold():
            return None
        variants = _ondisk_variants(current, long_part, _cache)
        if not variants:
            return None
        display = os.path.join(
            display,
            part.upper() if _SHORT_COMPONENT.match(part)
            else variants[0])
        current = os.path.join(current, variants[0])
    return display


def _casefold_path(candidate: str, _cache=None) -> Optional[str]:
    """Whole path respelled with on-disk case per component."""
    if os.name == "nt" or _is_windows_spelling(candidate):
        candidate = _lexical_norm_path(candidate)
    drive, rest = os.path.splitdrive(candidate)
    parts = [part for part in re.split(r"[\\/]+", rest)
             if part and part != "."]
    if ".." in parts:
        return None
    if rest.startswith(("/", "\\")):
        base = drive + os.sep if drive else os.sep
    elif drive:
        base = drive + os.sep
    else:
        base = os.getcwd()
    return _casefold_join(base, parts, _cache)


def _has_forbidden_space(text: str) -> bool:
    """Control, format or non-ASCII-space whitespace in
    a path spelling (prod14-d, widened prod15-d):
    strip() canonicalised a trailing NBSP/tab/newline
    away and trusted the plain file, but that spelling
    names a different file (or no file) on either host,
    and an invisible format/control character (BOM,
    zero-width, bidi override, DEL/C1) inside a
    component spoofs the plain spelling the same way.
    A regular space stays: Windows strips it per
    component and POSIX names may carry it inside a
    component."""
    import unicodedata
    return any(c != " " and (ord(c) < 32 or c.isspace()
                             or unicodedata.category(c) in (
                                 "Cc", "Cf", "Zl", "Zp")
                             # Invisible combining marks
                             # (prod16-d): grapheme joiner,
                             # variation selectors and
                             # enclosing marks spoof the
                             # plain spelling exactly like
                             # zero-width format chars.
                             or ord(c) in (
                                 0x034F, 0x17B4, 0x17B5,
                                 0x180E)
                             or 0xFE00 <= ord(c) <= 0xFE0F
                             or 0xE0100 <= ord(c) <= 0xE01EF
                             or 0x20D0 <= ord(c) <= 0x20F0)
               for c in text)


def _in_cwd_tree(dir_key, cwd_key) -> bool:
    """True when ``dir_key`` is cwd or a descendant.

    A hit in a cwd subdirectory is the cwd shadow one
    level down (prod16-d): the planted binary need not
    sit at the top level for a PATH entry, symlink or
    which hit spelled into the tree to name it.
    Comparison is on path keys, so case/8.3/device
    spellings judge the same tree."""
    if not dir_key or not cwd_key:
        return False
    dir_key = dir_key.rstrip("/") or "/"
    cwd_key = cwd_key.rstrip("/") or "/"
    return dir_key == cwd_key or dir_key.startswith(
        cwd_key.rstrip("/") + "/")


def _file_realpath_in_cwd(candidate, cwd_key,
                          cwd_path=None) -> bool:
    """True when ``candidate`` is a reparse/symlink whose
    real file lives in cwd (prod12-d): a PATH/which hit
    spelled in a trusted directory but linking to the
    planted cwd binary is the cwd shadow by reference,
    exactly like a junction-spelled directory."""
    if not cwd_key:
        return False
    # cwd_key is a comparison key (casefolded under Windows
    # semantics), never a filesystem path: on a case-sensitive
    # host it names a directory that does not exist, the cwd
    # scan then read as truncated/unprovable and every clean
    # candidate refused (suite57).  Filesystem probes use the
    # real cwd spelling; identity comparisons keep the key.
    cwd_fs = cwd_path or cwd_key
    # An explicitly spelled candidate inside the cwd
    # tree is intentional PATH config (prod3 pin: a
    # realbin/tools descendant wins over the cwd
    # shadow); only a trusted spelling resolving or
    # hardlinking into the tree is the shadow.
    _spelled_dir = os.path.dirname(str(candidate))
    if _spelled_dir and _in_cwd_tree(
            _path_key(_spelled_dir), cwd_key):
        return False
    try:
        real_dir = os.path.dirname(
            os.path.realpath(candidate))
    except OSError:
        return False
    if bool(real_dir) and _in_cwd_tree(
            _path_key(real_dir), cwd_key):
        return True
    # A hardlink in a trusted directory to the planted
    # cwd binary (prod14-d): realpath spells the trusted
    # directory, but the file identity is the cwd
    # shadow's, exactly like the symlink spelling.  The
    # cwd name need not match (prod15-d): a trusted
    # ``real`` hardlinked to a planted ``planted`` in
    # cwd is the same shadow under another name, so a
    # multiply-linked candidate is judged by inode
    # against every regular file in cwd, not only its
    # same-named twin.  The cwd inode set is cached on
    # the directory mtime (entry create/delete/rename
    # moves it), so repeated resolution does not
    # re-list cwd per candidate.
    base = re.split(r"[\\/]+", str(candidate))[-1]
    same_name = False
    if base:
        try:
            same_name = os.path.samefile(
                candidate, os.path.join(cwd_fs, base))
        except OSError:
            # No same-named cwd twin (or it vanished):
            # the inode judgement below still applies.
            same_name = False
    if same_name:
        return True
    try:
        stat = os.stat(candidate)
    except OSError:
        return False
    # No st_nlink gate (run59): a host that does not
    # report the hardlink count reads a trusted name
    # hardlinked to the planted cwd file as
    # singly-linked, and it walked past.  Inode identity
    # against the bounded, cached cwd set decides on
    # every host; where identity is unreportable on
    # either side, bounded content identity against the
    # same cwd file set decides, never trust.
    inodes, paths, truncated, unidentified = \
        _cwd_files(cwd_fs)
    if stat.st_ino:
        if (stat.st_dev, stat.st_ino) in inodes:
            return True
        # Truncated scan (prod18-d): the planted file
        # may sit past the entry bound, so a
        # multiply-linked candidate the partial set
        # cannot clear is the shadow until proven
        # otherwise; a singly-linked candidate has
        # no second name in cwd on a host that
        # reports link counts, and clean tools in a
        # huge cwd still resolve.
        if truncated:
            # st_nlink is not proof (prod19-d): a host
            # that reports every file singly-linked
            # (the Windows scandir/stat reliability
            # residual) read a trusted hardlink to a
            # plant past the scan bound as clean.
            # Finish the identity search for this
            # candidate alone under a larger bound;
            # past that bound it refuses, never trusts
            # the partial set or the link count.
            return _cwd_identity_search(
                cwd_fs, (stat.st_dev, stat.st_ino),
                stat.st_size, stat.st_mtime_ns,
                candidate)
        # Identified cwd files are proven distinct by
        # inode; only files whose identity no stat could
        # report still need the content judgement below.
        paths = unidentified
    if not stat.st_ino and truncated:
        # No candidate identity and a truncated scan
        # (prod19-d): the content-identity search
        # below over the partial path set cannot clear
        # a plant past the bound, so finish it under
        # the larger bound exactly like the identified
        # case above.
        return _cwd_identity_search(
            cwd_fs, None, stat.st_size,
            stat.st_mtime_ns, candidate)
    # No inode to compare (and samefile compares
    # inodes, so it cannot help): a cwd file with the
    # candidate's exact size, mtime and bounded
    # head/tail content is the planted shadow's other
    # name until proven otherwise -- refusing is the
    # safe side, a distinct clean tool differs.
    for path in paths:
        try:
            other = os.stat(path)
            if other.st_size != stat.st_size or \
                    other.st_mtime_ns != stat.st_mtime_ns:
                continue
            if _same_bounded_content(candidate, path,
                                     stat.st_size):
                return True
        except OSError:
            continue
    return False


def _same_bounded_content(left, right, size) -> bool:
    try:
        with open(left, "rb") as lf, \
                open(right, "rb") as rf:
            if lf.read(65536) != rf.read(65536):
                return False
            if size > 65536:
                lf.seek(max(0, size - 65536))
                rf.seek(max(0, size - 65536))
                return lf.read(65536) == rf.read(65536)
            return True
    except OSError:
        return False


def _is_broken_link_like(path) -> bool:
    """True for a broken symlink/junction/reparse leaf.

    A broken link names no plant, so the cwd scans
    below exempt it instead of reading the tree as
    unprovable.  ``entry.is_symlink()`` alone misses
    a Windows junction (it lstats as a directory, and
    a broken one queues as a directory whose stat
    then fails), so judge link-likeness through
    friday.atomic_io.is_link_like, which also reads
    the reparse tag and keeps non-redirect reparse
    leaves (cloud placeholder, dedup) unexempted.
    No import cycle: atomic_io imports only stdlib
    at module level and never this module; the
    import stays lazy so this module still loads
    standalone.  Absent/unstatable paths are not
    link-like and stay unexempted (fail closed)."""
    from friday.atomic_io import is_link_like
    return is_link_like(path) and not os.path.exists(path)


_CWD_INODE_CACHE: Dict[str, tuple] = {}
_CWD_IDENTITY_CACHE: Dict[tuple, tuple] = {}


def _cwd_identity_search(cwd_fs, identity, size,
                         mtime_ns, candidate) -> bool:
    """True when the candidate's other name is in cwd,
    or the search itself truncates (prod19-d).

    The bounded inode scan truncates at 20000 entries;
    a candidate it cannot clear used to be judged by
    st_nlink, which a host may report as 1 for a real
    hardlink.  This targeted completion walks the
    tree for this candidate's identity alone (inode,
    or size+mtime+bounded content where identity is
    unreportable) under a larger entry/depth bound:
    a clean tool in a huge cwd completes and
    resolves, a plant past the first bound is found,
    and a tree past the larger bound refuses rather
    than trusting a partial set.  The verdict is
    cached on every scanned directory's mtime, like
    the inode set, so repeated resolution in the
    same huge cwd does not re-walk it."""
    cache_key = (cwd_fs, identity, size, mtime_ns)
    cached = _CWD_IDENTITY_CACHE.get(cache_key)
    if cached is not None:
        try:
            if all(os.stat(directory).st_mtime_ns
                   == mtime
                   for directory, mtime in cached[0]):
                return cached[1]
        except OSError:
            cached = None  # stale: re-walk below
    dir_mtimes = []
    seen_entries = 0
    verdict = False
    # Symlinked directories/files inside cwd are
    # followed (prod20-d): a plant named only
    # through cwd/linkdir or cwd/linkfile, its
    # hardlink twin outside the tree, was invisible
    # to a scan that judged link entries as neither
    # dir nor file.  Visited directory identities
    # make cycles/aliases terminate with no new
    # files; the entry/depth bounds still refuse
    # past proof.
    visited_dirs = set()
    stack = [(cwd_fs, 0)]
    while stack:
        directory, depth = stack.pop()
        try:
            dir_stat = os.stat(directory)
            dir_mtimes.append(
                (directory, dir_stat.st_mtime_ns))
        except OSError:
            # A broken junction queues as a directory
            # (is_dir, not is_symlink) and its stat
            # fails here: it names no plant, exactly
            # like a broken symlink entry below.  The
            # root itself is never exempted.  The
            # (path, 0) sentinel keeps the cache
            # honest: validation stats it, fails while
            # broken and mismatches once the target
            # stands again, so a repaired link is
            # re-walked instead of serving this verdict.
            if depth > 0 and _is_broken_link_like(
                    directory):
                dir_mtimes.append((directory, 0))
                continue
            return True  # unprovable tree: refuse
        if dir_stat.st_ino:
            dir_identity = (dir_stat.st_dev,
                            dir_stat.st_ino)
            if dir_identity in visited_dirs:
                continue
            visited_dirs.add(dir_identity)
        try:
            entries = os.scandir(directory)
        except OSError:
            return True  # unreadable dir may hide it
        with entries:
            for entry in entries:
                seen_entries += 1
                if seen_entries > 250000:
                    verdict = True  # past proof: refuse
                    stack = []
                    break
                try:
                    _is_link = entry.is_symlink()
                    if entry.is_dir(
                            follow_symlinks=True):
                        if depth < 256:
                            stack.append(
                                (entry.path, depth + 1))
                        else:
                            verdict = True
                            stack = []
                            break
                        continue
                    if not entry.is_file(
                            follow_symlinks=True):
                        # Neither dir nor file: a broken
                        # link-like leaf is exempt, with
                        # the cache sentinel so a later
                        # repair re-walks.
                        if _is_broken_link_like(
                                entry.path):
                            dir_mtimes.append(
                                (entry.path, 0))
                        continue
                    if identity is not None:
                        inode = 0
                        if not _is_link:
                            try:
                                inode = entry.inode()
                            except (OSError,
                                    AttributeError):
                                inode = 0
                        if inode and inode != identity[1]:
                            continue
                        other = os.stat(entry.path)
                        if other.st_ino and (
                                other.st_dev,
                                other.st_ino) == identity:
                            verdict = True
                            stack = []
                            break
                        if other.st_ino:
                            continue
                    else:
                        other = os.stat(entry.path)
                    if other.st_size == size and \
                            other.st_mtime_ns == mtime_ns \
                            and _same_bounded_content(
                                candidate, entry.path,
                                size):
                        verdict = True
                        stack = []
                        break
                except OSError:
                    # A broken link names no plant; any
                    # other unreadable entry may hide
                    # the identity, exactly like an
                    # unreadable directory above.
                    # Link-like, not is_symlink: a
                    # broken junction is not a symlink
                    # to the entry.  Sentinel as above.
                    if _is_broken_link_like(entry.path):
                        dir_mtimes.append(
                            (entry.path, 0))
                        continue
                    verdict = True
                    stack = []
                    break
    if len(_CWD_IDENTITY_CACHE) > 64:
        _CWD_IDENTITY_CACHE.clear()
    _CWD_IDENTITY_CACHE[cache_key] = (
        tuple(dir_mtimes), verdict)
    return verdict


def _cwd_files(cwd_fs: str):
    # Cache keyed on every scanned directory's mtime
    # (prod17-d): keying on the cwd root alone served a
    # stale inode set after a file was planted in a
    # subdirectory (the root mtime does not move), so a
    # trusted hardlink to the new plant resolved clean.
    # A new subdirectory moves its parent's mtime, a
    # new file moves its own directory's, so the
    # directory-mtime tuple is exact for the scanned
    # tree; validation stats directories only, never
    # re-lists files.
    cached = _CWD_INODE_CACHE.get(cwd_fs)
    if cached is not None:
        try:
            cache_fresh = all(
                os.stat(directory).st_mtime_ns == mtime
                for directory, mtime in cached[0])
        except OSError:
            # A scanned directory vanished or became
            # unreadable: the cache is stale, rescan
            # below rather than trusting it.
            cache_fresh = False
        if cache_fresh:
            return cached[1]
    inodes = set()
    paths = []
    unidentified = []
    dir_mtimes = []
    truncated = False
    # Recursive, bounded (prod16-d, depth prod17-d): a
    # trusted name hardlinked to a planted file in a
    # cwd subdirectory is the same shadow as the
    # top-level spelling, eight levels down exactly
    # like one.  Depth/entry bounds keep a huge cwd
    # from turning resolution into a tree walk.
    # Depth 64 (prod18-d): a single chain thirteen
    # levels down cost thirteen directory stats and
    # resolved trusted under the old depth-12 bound;
    # the entry bound, not depth, is the work bound.
    # A scan the entry/depth bound truncates is
    # reported as such, so a multiply-linked
    # candidate the scan could not clear refuses
    # instead of trusting the partial inode set.
    seen_entries = 0
    visited_dirs = set()
    stack = [(cwd_fs, 0)]
    while stack and seen_entries < 20000:
        directory, depth = stack.pop()
        try:
            dir_stat = os.stat(directory)
            dir_mtimes.append(
                (directory, dir_stat.st_mtime_ns))
        except OSError:
            # Broken junction queued as a directory:
            # no plant, not truncated (see identity
            # search); root never exempted, and the
            # (path, 0) sentinel forces a rescan once
            # the target stands again.
            if depth > 0 and _is_broken_link_like(
                    directory):
                dir_mtimes.append((directory, 0))
            else:
                truncated = True
            continue
        if dir_stat.st_ino:
            dir_identity = (dir_stat.st_dev,
                            dir_stat.st_ino)
            if dir_identity in visited_dirs:
                continue
            visited_dirs.add(dir_identity)
        try:
            with os.scandir(directory) as entries:
                for entry in entries:
                    seen_entries += 1
                    if seen_entries >= 20000:
                        truncated = True
                        break
                    try:
                        # Follow symlinked dirs/files
                        # (prod20-d, see identity
                        # search): the plant may be
                        # named only through a link
                        # inside cwd.
                        if entry.is_dir(
                                follow_symlinks=True):
                            if depth < 64:
                                stack.append(
                                    (entry.path,
                                     depth + 1))
                            else:
                                truncated = True
                        elif entry.is_file(
                                follow_symlinks=True):
                            stat = entry.stat(
                                follow_symlinks=True)
                            if not stat.st_ino:
                                # Windows scandir entries
                                # always report st_ino/
                                # st_dev/st_nlink as zero
                                # (documented DirEntry
                                # semantics, run61: the
                                # cwd inode set was empty
                                # there and every trusted
                                # hardlink to the plant
                                # resolved); only os.stat
                                # reports identity there.
                                try:
                                    stat = os.stat(
                                        entry.path)
                                except OSError:
                                    pass
                            paths.append(entry.path)
                            if stat.st_ino:
                                inodes.add(
                                    (stat.st_dev,
                                     stat.st_ino))
                            else:
                                unidentified.append(
                                    entry.path)
                        elif _is_broken_link_like(
                                entry.path):
                            # Neither dir nor file and
                            # link-like: broken, exempt,
                            # cache sentinel as above.
                            dir_mtimes.append(
                                (entry.path, 0))
                    except OSError:
                        # Broken link: no plant.
                        # Anything else unreadable may
                        # hide one: report truncated
                        # so the identity search
                        # completes or refuses.
                        # Link-like, not is_symlink: a
                        # broken junction is not a
                        # symlink to the entry.
                        if _is_broken_link_like(
                                entry.path):
                            dir_mtimes.append(
                                (entry.path, 0))
                        else:
                            truncated = True
                        continue
        except OSError:
            truncated = True
            continue
    result = (frozenset(inodes), tuple(paths),
              truncated, tuple(unidentified))
    if len(_CWD_INODE_CACHE) > 64:
        _CWD_INODE_CACHE.clear()
    _CWD_INODE_CACHE[cwd_fs] = (
        tuple(dir_mtimes), result)
    return result


def resolve_executable(name, env=None) -> Optional[str]:
    """Absolute path for a bare program name, or None.

    Searches absolute PATH entries only: the current directory
    and relative PATH entries resolve against whatever cwd the
    daemon happens to have, which is exactly where a planted
    ``powershell.exe``/``claude.exe`` would sit. On Windows the
    system-tool locations win over PATH, and PATHEXT spellings
    are tried in order. A name carrying a directory separator
    is explicit configuration: made absolute as named when it
    is a file, never searched.

    Windows resolution is case-insensitive but the returned
    path carries the on-disk spelling: PATHEXT is conventionally
    uppercase (``.EXE;.CMD``), so constructing ``npm.CMD`` /
    ``notepad.EXE`` from it and returning that spelling names
    a file that, spelled that way, is not what is on disk
    (``npm.cmd`` / ``notepad.exe``). Each spelling is therefore
    matched against the directory listing case-insensitively
    under Windows semantics, in PATHEXT order, so a bare name
    still prefers ``npm.cmd`` over an extensionless ``npm``.
    """
    if not isinstance(name, str) or not name.strip(" ") \
            or "\x00" in name or _has_forbidden_space(name):
        return None
    # Only a regular-space pad is the same name; a
    # trailing NBSP/tab/newline names a different file
    # (prod14-d) and is refused above, never stripped.
    name = name.strip(" ")
    if os.name == "nt":
        # Windows strips trailing dots/spaces from the
        # bare name too: "npm.cmd." is npm.cmd, judged
        # and returned under that one spelling
        # (prod13-d).  A reserved device stem is not a
        # program however it is spelled.
        name = name.rstrip(". ")
        import unicodedata as _ud
        if _ud.normalize(
                "NFKC", name.split(".", 1)[0]
                ).rstrip(". ").upper() \
                in _RESERVED_DEVICE_COMPONENTS:
            return None
    if ":" in name and "/" not in name and "\\" not in name:
        # A bare name carrying a colon is an NTFS
        # alternate-data-stream / drive-relative spelling
        # ("npm.cmd:stream", prod11-d), never the plain
        # program a bare name means.
        return None
    _listing_cache: Dict[str, list] = {}
    if "/" in name or "\\" in name:
        name = _strip_device_prefix(name)
        if _is_windows_spelling(name) or os.name == "nt":
            # An explicit ADS/reserved-device spelling
            # is never the plain program (prod13-d);
            # on Windows isfile() would happily open
            # the stream/device.  Canonicalise the
            # rest to one spelling.
            canon = _windows_canonical(name)
            if canon is None:
                return None
            name = canon
        candidate = name if _is_absolute_path(name) \
            else os.path.abspath(name)
        if os.name == "nt":
            # Explicit path whose case differs from disk
            # (``...\\SYSTEM32\\NOTEPAD.EXE``): Windows opens
            # it, so resolution must too, with on-disk case.
            spelled = _casefold_path(candidate, _listing_cache)
            if spelled and (os.path.isfile(spelled)
                            or os.path.isfile(
                                _expanded_path(spelled))):
                return spelled
        if os.path.isfile(candidate) or (
                os.name == "nt" and os.path.isfile(
                    _expanded_path(candidate))):
            return _canonical_short_case(candidate)
        return None
    src = os.environ if env is None else env
    if os.name == "nt":
        roots = {}
        for key, value in dict(src).items():
            if isinstance(key, str) and key.upper() in (
                    "SYSTEMROOT", "WINDIR") \
                    and isinstance(value, str) \
                    and value.strip(" ") \
                    and not _has_forbidden_space(value):
                roots.setdefault(
                    key.upper(),
                    value.strip(" ").strip('"').strip(" "))
        # A bare ``powershell``/``tasklist`` means the same
        # system tool as the ``.exe`` spelling; an explicit
        # other extension (``taskkill.cmd``) does not.
        lowered = name.lower()
        rel = _WINDOWS_SYSTEM_TOOLS.get(lowered)
        if rel is None and "." not in lowered:
            rel = _WINDOWS_SYSTEM_TOOLS.get(lowered + ".exe")
        if rel:
            # System32 first; SysWOW64 is the same trusted
            # system location for the 32-bit tool set.
            variants = [rel, ("SysWOW64",) + rel[1:]]
            for root_key in ("SYSTEMROOT", "WINDIR"):
                system_root = roots.get(root_key, "")
                if not system_root or not _is_absolute_path(
                        system_root) or system_root.startswith(
                        ("\\\\", "//")):
                    continue
                for variant in variants:
                    candidate = os.path.join(system_root, *variant)
                    spelled = _casefold_join(
                        system_root, variant, _listing_cache)
                    if spelled and (os.path.isfile(spelled)
                                    or os.path.isfile(
                                        _expanded_path(
                                            spelled))):
                        return spelled
                    if os.path.isfile(candidate) or os.path.isfile(
                            _expanded_path(candidate)):
                        return _canonical_short_case(candidate)
    path_value = ""
    pathext_value = ""
    for key, value in dict(src).items():
        if not isinstance(key, str) or not isinstance(value, str):
            continue
        if key.upper() == "PATH":
            path_value = value
        elif key.upper() == "PATHEXT":
            pathext_value = value
    if not path_value:
        path_value = os.defpath
    if os.name == "nt":
        exts = []
        for entry in (pathext_value
                      or ".COM;.EXE;.BAT;.CMD").split(";"):
            ext = entry.strip().upper()
            if ext and not ext.startswith("."):
                ext = "." + ext
            if ext in _PATHEXT_ALLOWED and ext not in exts:
                exts.append(ext)
        if not exts:
            exts = list(_PATHEXT_ALLOWED)
        # Direct spelling first only when it already carries
        # a PATHEXT extension (shutil.which semantics).
        suffix = os.path.splitext(name)[1].upper()
        spellings = [name] + [name + e for e in exts]
        if suffix not in exts:
            spellings.append(spellings.pop(0))
    else:
        spellings = [name]
    try:
        cwd_path = os.path.realpath(os.getcwd())
        cwd = _path_key(cwd_path)
    except OSError:
        cwd_path = ""
        cwd = ""
    for entry in path_value.split(os.pathsep):
        if _has_forbidden_space(entry):
            continue
        entry = entry.strip(" ").strip('"').strip(" ")
        if not entry or not _is_absolute_path(entry) \
                or entry.startswith(("\\\\", "//")):
            continue
        if _is_windows_spelling(entry):
            canon = _windows_canonical(
                entry, allow_trailing_sep=True)
            if canon is None:
                continue  # ADS/reserved-device entry
            entry = canon
        # An absolute PATH entry that IS the cwd (or a symlink
        # to it) is still the cwd: a planted binary there must
        # not win just because PATH spells the directory out,
        # in whatever case Windows would spell it -- or in
        # its 8.3 short form, which _path_key expands.
        if cwd and _path_key(os.path.realpath(entry)) == cwd:
            continue
        # Search the expanded entry (a short PATH entry names
        # the long directory) but return the entry spelling
        # supplied, short components canonicalised, with the
        # on-disk filename case.
        fs_entry = _expanded_path(entry) \
            if os.name == "nt" else entry
        display_entry = _canonical_short_case(entry)
        # Expansion failure must not hide a real file: the
        # raw short entry is itself a path Windows opens,
        # so search it as a fallback spelling too.
        _fs_entries = [fs_entry] if fs_entry == entry \
            else [fs_entry, entry]
        for fs_entry in _fs_entries:
            for spelling in spellings:
                candidate = os.path.join(fs_entry, spelling)
                if os.path.isfile(candidate) and not \
                        _file_realpath_in_cwd(candidate, cwd, cwd_path) and (
                        os.name == "nt"
                        or os.access(candidate, os.X_OK)):
                    if os.name != "nt":
                        return os.path.join(entry, spelling)
                    for variant in _ondisk_variants(
                            fs_entry, spelling, _listing_cache):
                        spelled = os.path.join(fs_entry, variant)
                        if os.path.isfile(spelled) and not \
                                _file_realpath_in_cwd(
                                    spelled, cwd, cwd_path):
                            return os.path.join(
                                display_entry, variant)
                    return os.path.join(display_entry, spelling)
                if os.name == "nt":
                    # Case-variant on disk (``Tool.Exe`` for the
                    # ``tool.EXE`` spelling) in PATHEXT order,
                    # before any later spelling is tried. An 8.3
                    # filename alias expands to the wanted name
                    # the same way.
                    variants = _ondisk_variants(
                        fs_entry, spelling, _listing_cache)
                    if not variants:
                        expanded = _expanded_path(candidate)
                        long_part = re.split(
                            r"[\\/]+", expanded)[-1]
                        if long_part.casefold() \
                                != spelling.casefold():
                            variants = _ondisk_variants(
                                fs_entry, long_part, _listing_cache)
                    for variant in variants:
                        if variant == spelling:
                            continue
                        spelled = os.path.join(fs_entry, variant)
                        if os.path.isfile(spelled) and not \
                                _file_realpath_in_cwd(
                                    spelled, cwd, cwd_path):
                            return os.path.join(
                                display_entry, variant)
    return None


def acceptable_which_hit(found, wanted) -> Optional[str]:
    """Validate a ``shutil.which`` fallback hit, or None.

    ``which`` searches cwd first on Windows, so its hit is
    only the named program when it is absolute, outside cwd
    (compared case-insensitively for Windows spellings: a
    planted ``c:\\repo\\NPM.CMD`` is in ``C:\\Repo``), and
    actually named for the wanted program (bare, or with a
    PATHEXT executable extension, in any case). A hit that
    is not a real file is not a program either: on Windows
    that verdict is final, while a Windows drive/UNC
    spelling judged on POSIX cannot be stat'ed there and
    absolute + not-cwd + right name is the verdict available.
    Where the file can be listed, the returned path carries
    the on-disk case (``...\\tOOLS\\NPM.CMD`` naming
    ``...\\Tools\\npm.cmd`` returns the latter), exactly as
    the resolver does; a case-variant spelling of a missing
    file is still missing, on either host (run50).
    """
    if isinstance(found, os.PathLike):
        found = os.fspath(found)
    if not isinstance(found, str) or not found.strip(" ") \
            or "\x00" in found or not isinstance(wanted, str) \
            or not wanted.strip(" ") \
            or _has_forbidden_space(found) \
            or _has_forbidden_space(wanted):
        return None
    found = _strip_device_prefix(found.strip(" "))
    if _is_windows_spelling(found) or os.name == "nt":
        # Windows strips trailing dots/spaces from
        # every component and resolves ./../duplicate
        # separators lexically (prod12-d final
        # component, prod13-d whole path): judged and
        # returned under one canonical spelling.  An
        # ADS colon in any component or a reserved
        # device component refuses outright.
        canon = _windows_canonical(found)
        if canon is None:
            return None
        found = canon
    if not _is_absolute_path(found):
        return None
    if found.startswith(("\\\\", "//")):
        # A UNC which hit is a binary on a network share
        # (prod10-d): the resolver already refuses UNC
        # PATH entries, and the which fallback must not
        # resurrect the same share as a trusted hit.  A
        # device-namespace spelling that still names a
        # volume/GLOBALROOT target after stripping has
        # no plain identity to judge, so it refuses too.
        return None
    wanted_base = re.split(
        r"[\\/]+", wanted.strip(" "))[-1].rstrip(". ")
    found_base = re.split(r"[\\/]+", found)[-1]
    if not wanted_base or not found_base:
        return None
    wanted_fold = wanted_base.casefold()
    # An 8.3 filename alias (``PYTHON~1.EXE``) is named for
    # the long program it expands to; the extension policy
    # judges the expanded name, so a short alias cannot
    # smuggle a disallowed extension past PATHEXT either.
    expanded_base = re.split(
        r"[\\/]+", _expanded_path(found))[-1]
    found_folds = {found_base.casefold(),
                   expanded_base.casefold()}
    suffix = os.path.splitext(wanted_fold)[1].upper()
    if suffix in _PATHEXT_ALLOWED:
        named = wanted_fold in found_folds
    else:
        named = any(
            fold == wanted_fold or any(
                fold == wanted_fold + ext.lower()
                for ext in _PATHEXT_ALLOWED)
            for fold in found_folds)
    if not named:
        return None
    found_dir = found[:len(found) - len(found_base)].rstrip("\\/")
    if re.fullmatch(r"[A-Za-z]:", found_dir):
        found_dir += "\\"
    elif not found_dir and found[:1] in ("\\", "/"):
        found_dir = found[0]
    try:
        cwd = os.getcwd()
    except OSError:
        return None
    if _path_key(found_dir) == _path_key(cwd):
        return None
    if _is_windows_spelling(found) and os.name != "nt":
        # Unstatable here; cwd identity is still decidable
        # when cwd itself is spelled as a Windows path.
        if _is_windows_spelling(cwd) and \
                _path_key(found_dir) == _path_key(cwd):
            return None
        return found
    try:
        if _path_key(os.path.realpath(found_dir or os.sep)) == \
                _path_key(os.path.realpath(cwd)):
            return None
    except OSError:
        return None
    _cwd_real = os.path.realpath(cwd)
    if _file_realpath_in_cwd(
            found, _path_key(_cwd_real), _cwd_real):
        return None  # symlink/reparse to the cwd shadow
    # On-disk case where listable: on Windows ``isfile``
    # already accepts the case variant, on a case-sensitive
    # host simulating Windows only the listing can prove
    # the variant names a real file. Exact spelling wins
    # per component, so coexisting case twins are never
    # swapped. A spelled directory that realpaths into cwd
    # (junction/symlink spelling) is the cwd shadow too.
    spelled = _casefold_path(found)
    if spelled and (os.path.isfile(spelled)
                    or os.path.isfile(_expanded_path(spelled))):
        spelled_dir = os.path.dirname(spelled)
        try:
            if spelled_dir and (
                    _path_key(spelled_dir) == _path_key(cwd)
                    or _path_key(
                        os.path.realpath(spelled_dir))
                    == _path_key(os.path.realpath(cwd))):
                return None
        except OSError:
            return None
        return spelled
    # Whole-path walk failed: respell at least the leaf
    # from its parent listing (expanded parent first, raw
    # short parent as fallback). The listing itself is
    # the existence proof -- on a case-sensitive host
    # simulating Windows, isfile(raw upper spelling) is
    # False for the real npm.cmd, and gating on it
    # returned None for a real program (run52).
    _parent = os.path.dirname(found)
    for _dir in (_expanded_path(_parent), _parent):
        for _variant in _ondisk_variants(_dir, found_base):
            if os.path.isfile(os.path.join(_dir, _variant)):
                return os.path.join(
                    _canonical_short_case(_parent), _variant)
    if os.path.isfile(found) or os.path.isfile(
            _expanded_path(found)):
        return _canonical_short_case(found)
    return None


@dataclass(frozen=True)
class BoundedResult:
    """Final output of a bounded child, judged honestly.

    ``returncode`` is None only when the child could not be
    proven dead after a kill. ``overflow`` means a stream
    produced more than the kept cap (kept text is the head, or
    tail where requested); totals count everything produced
    before any kill. ``pipe_open`` means the child exited but
    a helper still holds a pipe past the EOF grace, so output
    after the child's exit may be missing.
    """
    returncode: Optional[int]
    stdout: str = ""
    stderr: str = ""
    timed_out: bool = False
    killed: bool = False
    overflow: bool = False
    overflow_killed: bool = False
    kill_failed: bool = False
    tree_unproven: bool = False
    pipe_open: bool = False
    stdout_total: int = 0
    stderr_total: int = 0
    elapsed_s: float = 0.0


class _NewlineNormalizer:
    """Universal-newline translation over streamed chunks.

    The readers below read the raw pipe buffer (read1) so a
    small completed answer surfaces before EOF; that bypasses
    the text layer's newline translation, so a Windows child
    printing ``final answer`` delivered ``final answer\\r\\n``
    where every caller judged ``\\n`` (run49: completed-answer
    and tail-marker asserts failed on CRLF alone).  Translate
    CRLF and lone CR to LF exactly as universal-newline text
    mode would, holding a trailing CR until the next chunk
    decides whether it was half of a split CRLF.
    """

    def __init__(self) -> None:
        self._pending_cr = False

    def feed(self, text: str, *, final: bool = False) -> str:
        if self._pending_cr:
            text = "\r" + text
            self._pending_cr = False
        if text.endswith("\r") and not final:
            self._pending_cr = True
            text = text[:-1]
        return text.replace("\r\n", "\n").replace("\r", "\n")


def _shebang_interpreter(program: str) -> Optional[List[str]]:
    """Interpreter argv for a script file, or None.

    Windows CreateProcess runs only PE images: an extensionless
    shebang script or a ``.py`` helper (how vendor CLIs and
    agent-desktop stand-ins ship) spawn-failed with WinError
    193 instead of running, so a spewing helper read as
    SPAWN_FAILED rather than OUTPUT_TOO_LARGE and a version
    probe never ran at all (run49).  A python shebang (or .py)
    runs under the daemon's own interpreter -- the one already
    trusted to run JARVIS -- never a PATH lookup a planted
    ``python.exe`` could win.  Other shebang interpreters
    resolve from absolute PATH entries only, like bare names.
    """
    lower = program.lower()
    if lower.endswith((".py", ".pyw")):
        import sys
        return [sys.executable, program]
    try:
        with open(program, "rb") as handle:
            head = handle.read(256)
    except OSError:
        return None
    if not head.startswith(b"#!"):
        return None
    line = head[2:].splitlines()[0].decode(
        "utf-8", errors="replace").strip() if head[2:] else ""
    parts = line.split()
    if not parts:
        return None
    interp = parts[0].replace("\\", "/").rsplit("/", 1)[-1]
    # `#!/usr/bin/env python3` / `env -S python3 -u` spellings.
    args = parts[1:]
    if interp.lower().startswith("env"):
        # env assignments (FOO=bar) would set the child's
        # environment from the script header -- a planted
        # PYTHONPATH/NODE_OPTIONS there is code loading,
        # so refuse rather than strip-and-run (prod11-d).
        if any("=" in a and not a.startswith("-")
               for a in args):
            return None
        # env long options (prod22-d): --unset=/--path=/
        # --chdir= and kin change the child's env, PATH
        # or cwd from the script header exactly like the
        # -u/-P/-C short forms; only the split-string
        # spelling the header already states rides.
        if any(a.startswith("--")
               and a not in ("--",)
               and not a.startswith(
                   ("--split-string",))
               for a in args):
            return None
        args = [a for a in args if not a.startswith("-")]
        if not args:
            return None
        interp = args[0].replace("\\", "/").rsplit("/", 1)[-1]
        args = args[1:]
    base = interp.lower()
    for suffix in (".exe", ".bat", ".cmd", ".com"):
        if base.endswith(suffix):
            base = base[:-len(suffix)]
            break
    if base.startswith("python"):
        # Shebang interpreter arguments are part of the
        # (possibly planted) script, not the caller's
        # argv: "-c <code>"/"-m <module>" there runs
        # arbitrary code beside the script the caller
        # chose (prod11-d).  Only inert interpreter
        # flags ride along.
        if not all(re.fullmatch(r"-[uBEsIO]+", a)
                   for a in args):
            return None
        import sys
        return [sys.executable, *args, program]
    # Other interpreters likewise: a single inert flag
    # (sh -e) may ride, -c/-e/-r/-x code-string flags
    # and long options may not.
    _code_flags = ("ci" if base in (
        "sh", "bash", "zsh", "dash", "ksh", "fish")
        else "cCeErRxXiI")
    if not all(re.fullmatch(r"-[a-zA-Z]", a)
               and a[1] not in _code_flags for a in args):
        return None
    resolved = resolve_executable(interp)
    if resolved is None:
        return None
    return [resolved, *args, program]


def _spawn_argv(program: str, rest: Sequence[str], *,
                windows: Optional[bool] = None,
                env: Optional[Dict[str, str]] = None
                ) -> List[str]:
    """The argv CreateProcess/execve can actually spawn.

    ``.bat``/``.cmd`` helpers (npm/claude shims -- the resolver
    returns PATHEXT spellings) cannot be CreateProcess'd
    directly; they run through cmd.exe.  Batch argument
    quoting cannot be made safe for arguments carrying a
    quote, ``%`` (variable expansion), or a newline
    (BatBadBut class), so those refuse honestly as a spawn
    failure instead of becoming command injection.  Script
    files route through their interpreter (above).  Anything
    else spawns as named.
    """
    if windows is None:
        windows = os.name == "nt"
    rest = [str(a) for a in rest]
    lower = program.lower()
    if windows:
        # Batch spelling bypasses (prod22-d): Windows
        # strips trailing dots/spaces from every
        # component and opens the NTFS stream a colon
        # names, so "x.bat." / "x.bat " / "x.bat:stream"
        # run the batch file while the suffix check
        # below saw no batch extension and spawned it
        # unquoted; a UNC/device batch path likewise
        # runs a network-share script.  Refuse the
        # spelling, never strip-and-run it.
        # Trailing separators and invisible/format
        # characters (prod23-d) are the same spelling
        # bypass one step further: "x.bat/" / "x.bat\\"
        # / "x.bat\u200b" name no batch suffix to the
        # check below, while a handler that strips
        # them runs the batch file unquoted.
        _canon = "".join(
            ch for ch in lower
            if ch not in "\u200b\u200c\u200d\ufeff"
            "\u00ad\u061c\u180e"
            and not "\u202a" <= ch <= "\u202e"
            and not "\u2066" <= ch <= "\u2069")
        _stem = _canon.replace("\\", "/").rstrip(
            "/").rsplit("/", 1)[-1]
        _batchish = _stem.rstrip(". ").split(
            ":", 1)[0].endswith((".bat", ".cmd"))
        if _batchish and (
                program != program.rstrip(". ")
                or ":" in _stem
                or _canon != lower
                or lower != lower.rstrip("/\\")
                or program.startswith(
                    ("\\\\", "//", "\\/", "/\\"))):
            raise OSError(
                "batch helper spelling cannot be "
                "quoted safely for cmd.exe; refusing "
                "to spawn")
    if windows and lower.endswith((".bat", ".cmd")):
        for arg in [program, *rest]:
            if any(ch in arg for ch in ('"', "%", "\r", "\n")) \
                    or any(ord(ch) < 32 and ch != "\t"
                           for ch in arg) \
                    or arg.endswith("\\"):
                raise OSError(
                    "batch helper argument cannot be quoted "
                    "safely for cmd.exe; refusing to spawn")
        comspec = ""
        for key, value in dict(env or os.environ).items():
            if isinstance(key, str) and key.upper() == "COMSPEC" \
                    and isinstance(value, str):
                comspec = value.strip(" ").strip('"') \
                    .strip(" ")
                break
        if not (_is_absolute_path(comspec)
                and not comspec.startswith(
                    ("\\\\", "//", "\\/", "/\\"))
                and comspec.replace(
                "\\", "/").rsplit("/", 1)[-1].lower()
                == "cmd.exe"):
            system_root = ""
            for key, value in dict(env or os.environ).items():
                if isinstance(key, str) and key.upper() in (
                        "SYSTEMROOT", "WINDIR") \
                        and isinstance(value, str) and value:
                    system_root = value.strip(" ")
                    break
            candidate = os.path.join(
                system_root, "System32", "cmd.exe") \
                if system_root and _is_absolute_path(
                    system_root) and not system_root.startswith(
                    ("\\\\", "//", "\\/", "/\\")) else ""
            # No isfile gate: a missing cmd.exe is Popen's
            # honest spawn failure, and the spelling is the
            # validated part (scrubbed_env already dropped a
            # COMSPEC that does not name cmd.exe).
            comspec = candidate
        if not comspec:
            raise OSError(
                "cmd.exe not found for batch helper spawn")
        quoted = " ".join(
            f'"{arg}"' for arg in [program, *rest])
        # /v:off (prod24-d): a registry-enabled
        # delayed expansion would expand !VAR! in
        # a quoted argument exactly like %VAR%,
        # which refuses above; disabling it keeps
        # a literal ! argument usable and inert.
        return [comspec, "/d", "/v:off", "/s",
                "/c", quoted]
    if windows or not os.access(program, os.X_OK):
        scripted = _shebang_interpreter(program)
        if scripted is not None:
            return [*scripted, *rest]
    return [program, *rest]


def _clean_cap(value, default: int) -> int:
    if isinstance(value, bool) or not isinstance(
            value, (int, float)) or not math.isfinite(float(value)):
        return default
    return max(0, min(64_000_000, int(value)))


def run_bounded(argv: Sequence[str], *,
                input_text: Optional[str] = None,
                timeout_s: float = 30.0,
                max_stdout_chars: int = 1_000_000,
                max_stderr_chars: int = 262_144,
                stderr_tail: bool = False,
                overflow_kill_chars: Optional[int] = None,
                env: Optional[Dict[str, str]] = None,
                extra_env_keep: Iterable[str] = (),
                cwd: Optional[str] = None,
                kill_fn: Optional[Callable[[], bool]] = None,
                eof_grace_s: float = 0.3) -> BoundedResult:
    """Run ``argv`` bounded; raise OSError only on spawn failure.

    Timeout/kill/overflow are result fields, not exceptions,
    so callers map them onto their own final verdicts.
    """
    if isinstance(argv, (str, bytes)) or not argv:
        raise ValueError("argv must be a non-empty sequence")
    argv = [str(a) for a in argv]
    if any("\x00" in a for a in argv):
        raise ValueError("argv contains NUL")
    timeout = float(timeout_s) if isinstance(
        timeout_s, (int, float)) and not isinstance(
        timeout_s, bool) and math.isfinite(float(timeout_s)) \
        and float(timeout_s) > 0 else 30.0
    timeout = min(timeout, 3600.0)
    out_cap = _clean_cap(max_stdout_chars, 1_000_000)
    err_cap = _clean_cap(max_stderr_chars, 262_144)
    kill_at = None
    if overflow_kill_chars is not None:
        kill_at = _clean_cap(overflow_kill_chars, 0) or None
    grace = float(eof_grace_s) if isinstance(
        eof_grace_s, (int, float)) and not isinstance(
        eof_grace_s, bool) and math.isfinite(float(eof_grace_s)) \
        else 0.3
    grace = max(0.0, min(5.0, grace))

    program = resolve_executable(argv[0], env=env)
    if program is None:
        raise FileNotFoundError(
            f"executable not found on absolute PATH: {argv[0]}")
    child_env = dict(env) if env is not None else scrubbed_env(
        extra_keep=extra_env_keep)
    kwargs: Dict[str, object] = dict(
        cwd=cwd, env=child_env,
        stdin=subprocess.PIPE if input_text is not None
        else subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding="utf-8", errors="replace",
        shell=False)
    if os.name == "nt":
        kwargs["creationflags"] = getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    else:
        kwargs["start_new_session"] = True
    started = time.monotonic()
    proc = subprocess.Popen(
        _spawn_argv(program, argv[1:], env=child_env), **kwargs)
    # Session leader pid == pgid on POSIX; captured now so a
    # tree kill still reaches helpers after the leader dies.
    pgid = proc.pid if os.name != "nt" else None

    # deque: tail mode pops from the left per chunk, and a
    # child trickling small writes made list.pop(0) quadratic
    # in kept chunks (prod4-d).
    buffers = {"out": collections.deque(),
               "err": collections.deque()}
    kept = {"out": 0, "err": 0}
    totals = {"out": 0, "err": 0}
    caps = {"out": out_cap, "err": err_cap}
    tails = {"out": False, "err": bool(stderr_tail)}
    lock = threading.Lock()

    def _store(key, chunk):
        if not chunk:
            return
        with lock:
            totals[key] += len(chunk)
            cap = caps[key]
            if cap == 0:
                return
            if tails[key]:
                buffers[key].append(chunk)
                kept[key] += len(chunk)
                while kept[key] > cap and buffers[key]:
                    excess = kept[key] - cap
                    first = buffers[key][0]
                    if len(first) <= excess:
                        buffers[key].popleft()
                        kept[key] -= len(first)
                    else:
                        buffers[key][0] = first[excess:]
                        kept[key] -= excess
            elif kept[key] < cap:
                take = chunk[:cap - kept[key]]
                buffers[key].append(take)
                kept[key] += len(take)

    normalizers: Dict[str, _NewlineNormalizer] = {}

    def reader(stream, key):
        # read1, not read(n): a text pipe read(n) waits to
        # fill n bytes or EOF, so a small completed answer
        # behind a pipe-holding helper never surfaced.
        import codecs
        decoder = codecs.getincrementaldecoder("utf-8")(
            errors="replace")
        # Raw-buffer reads bypass universal-newline
        # translation; restore it here so CRLF-speaking
        # Windows children judge identically to POSIX ones.
        normalizer = _NewlineNormalizer()
        normalizers[key] = normalizer
        raw = getattr(stream, "buffer", stream)
        try:
            while True:
                data = raw.read1(65536) \
                    if hasattr(raw, "read1") else raw.read(65536)
                if not data:
                    _store(key, normalizer.feed(
                        decoder.decode(b"", final=True),
                        final=True))
                    break
                _store(key, normalizer.feed(
                    decoder.decode(data)
                    if isinstance(data, (bytes, bytearray))
                    else data))
        except Exception as exc:  # pipe torn down on kill
            log.debug("bounded subprocess %s reader ended: %s",
                      key, type(exc).__name__)

    threads = []
    for stream, key in ((proc.stdout, "out"), (proc.stderr, "err")):
        if stream is not None:
            t = threading.Thread(target=reader, args=(stream, key),
                                 daemon=True)
            t.start()
            threads.append(t)
    writer = None
    if input_text is not None and proc.stdin is not None:
        def _write():
            try:
                proc.stdin.write(input_text)
                proc.stdin.close()
            except Exception as exc:  # early exit / EPIPE
                log.debug("bounded subprocess stdin writer ended: %s",
                          type(exc).__name__)
        writer = threading.Thread(target=_write, daemon=True)
        writer.start()

    deadline = started + timeout
    timed_out = killed = overflow_killed = False
    while True:
        try:
            proc.wait(timeout=min(
                0.02, max(0.0, deadline - time.monotonic())))
            break
        except subprocess.TimeoutExpired:
            pass
        if kill_fn is not None:
            try:
                tripped = bool(kill_fn())
            except Exception as exc:  # unreadable = tripped
                log.debug("bounded subprocess kill probe failed: %s",
                          type(exc).__name__)
                tripped = True
            if tripped:
                killed = True
                break
        if kill_at is not None:
            with lock:
                over = totals["out"] > kill_at \
                    or totals["err"] > kill_at
            if over:
                overflow_killed = True
                break
        if time.monotonic() >= deadline:
            timed_out = True
            break

    kill_failed = False
    tree_unproven = False
    if timed_out or killed or overflow_killed:
        from friday.process_kill import hard_kill_tree
        outcome = hard_kill_tree(proc, pgid=pgid)
        # Death proof is the leader's exit; a helper holding
        # the pipes must not stretch the kill wait.
        wait_deadline = time.monotonic() + 5.0
        while proc.poll() is None \
                and time.monotonic() < wait_deadline:
            try:
                proc.wait(timeout=max(
                    0.0, wait_deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                outcome = hard_kill_tree(proc, pgid=pgid)
                break
        # kill_failed means the leader itself is not proven
        # dead; a failed tree step with a dead leader is
        # tree_unproven (helpers may survive), a distinct
        # honesty signal callers may surface.
        kill_failed = proc.poll() is None
        tree_unproven = not outcome.tree

    # EOF grace: normal children close pipes on exit and the
    # joins return at once; a helper holding a pipe gets the
    # grace, then the completed output is judged as-is.
    join_deadline = time.monotonic() + grace
    pipe_open = False
    for t in threads:
        t.join(timeout=max(0.0, join_deadline - time.monotonic()))
        pipe_open = pipe_open or t.is_alive()
    if writer is not None:
        writer.join(timeout=max(
            0.0, join_deadline - time.monotonic()))
    if pipe_open:
        # A held trailing CR was half a newline the completed
        # child already wrote; flush it rather than judging
        # the answer newline-less because a helper holds the
        # pipe (the reader is still blocked in read1).
        for key, normalizer in list(normalizers.items()):
            _store(key, normalizer.feed("", final=True))

    with lock:
        stdout = "".join(buffers["out"])
        stderr = "".join(buffers["err"])
        out_total, err_total = totals["out"], totals["err"]
    returncode = proc.returncode
    if isinstance(returncode, bool) or not isinstance(
            returncode, int):
        returncode = None
    return BoundedResult(
        returncode=returncode, stdout=stdout, stderr=stderr,
        timed_out=timed_out, killed=killed,
        overflow=out_total > out_cap or err_total > err_cap,
        overflow_killed=overflow_killed,
        kill_failed=kill_failed, tree_unproven=tree_unproven,
        pipe_open=pipe_open,
        stdout_total=out_total, stderr_total=err_total,
        elapsed_s=time.monotonic() - started)
