"""Prod22 lane D holdouts: adversarial security/packaging.

Synthetic fixtures only (split literals, no real secret),
no PC, no voice, no sends.  Defects pinned here:

- CLI/env credential grammar next families: secrets/
  dev-env/task runner wrappers (doppler/infisical/
  micromamba/pixi/rye/pdm/guix/spack/vagrant/just/task/
  mage/invoke/doit/yarn/pnpm/bun publish/hatch -e run),
  sandbox/container exec wrappers (firejail/singularity/
  apptainer/lxc/incus/multipass/kubectl/oc/podman exec,
  buildah, fakechroot/schroot/charliecloud/enroot/lxd/
  lima/consul/nomad alloc exec), build frames the gate
  had drifted from (kaniko --build-arg, buildkit
  --opt build-arg:, bazel --action_env=, buck2
  --modifier, spark --conf, flink -D, terragrunt/cdktf
  -var, helm --set, kustomize --from-literal, salt-call,
  kafka-topics --config, dbt --vars JSON, bq
  --parameter type:value, flux --cert/--key), secret-
  store/account positionals (pass insert path/value,
  rbw/lpass add, secret-tool store, kwallet-query
  positional, vault kv put/write, airflow variables,
  prefect secret, appwrite --value, pocketbase admin,
  ghost config, smbpasswd, emqx/activemq admins,
  zookeeper-shell, hadoop credential, neo4j-admin,
  consul/nomad acl token, bw/op/1password create,
  mosquitto_ctrl/vernemq), key-material flags (age -r,
  minisign -s, cosign/cfssl/codesign, step ca, sops
  --set, duplicity/tarsnap/gcloud key file), header
  frames (curl -H / wget --header under an innocuous
  name) and code-string frames (artisan tinker, rails
  runner, django shell, puppet apply, chef-client,
  mongosh --eval, redis-cli eval, duckdb/sqlite3/
  mysql variable sets, snowflake/snowsql, jenkins-cli
  groovy).
- Stdin consumers next families: speech (gtts-cli/
  edge-tts/mimic3/coqui-tts/bark), dialog/picker/bar
  sinks (xdialog/gdialog/cdialog/gum/skim/sk/peco/
  percol/selecta/fzy/pick/walker/anyrun/waybar/
  polybar/lemonbar/dzen2/conky/tv/television/wlogout/
  nwg-bar/eww/ags), interpreters (bash/sh/zsh/fish/nu/
  elvish/xonsh/python/node/deno/bun/ruby/perl/php/
  Rscript/julia/groovy/kotlin/scala/clojure/sbcl/
  racket/guile/tclsh/powershell/pwsh/cmd/cscript/
  wscript), mail/messaging (mailx/msmtp/neomutt/aerc/
  alpine/pine/slack-cli/discord-cli/telegram-cli/
  signal-cli/whatsapp-cli/matrix-commander/weechat/
  irssi/hexchat/pidgin/profanity/mcabber), print/doc/
  pager/editor/clipboard sinks (cupsfilter/enscript/
  a2ps/typst/latex/pdflatex/xelatex/troff/nroff/man/
  info/less/more/most/bat/cat/vi/vim/nvim/nano/micro/
  helix/kak/code/subl/atom/gedit/kate/mousepad/
  clipboard/clip/lemonade/qdbus/dbus-send/busctl),
  log pipelines (journalctl/syslog/splunk/otelcol/
  prometheus/alertmanager/loki/tempo/mimir/alloy and
  kin), network/queue sinks (netcat/wscat/mqtt/
  mosquitto_pub/pulsar-client/rabbitmqadmin/sqs/
  gcloud pubsub/az servicebus/xh @-) and credential
  stdin (docker/podman secret create -, cryptsetup
  --key-file -, pdbedit -t, hbase shell, kubeseal
  --from-file=/dev/stdin).
- Assignment/flag identity/health/financial stems
  (marriage/divorce/sexuality/orientation/heritage/
  creed/worship/political/ideology/activist/protest/
  migration/refugee/asylum/ancestor/descendant/orphan/
  dependents/birthcertificate/drivinglicence, physician/
  virus/bacteria/pain/wound/injury/fracture/
  menstruation/menopause/abortion/mental/bipolar/
  schizophrenia/autism/adhd/dementia/alzheimer/
  parkinson/respiration/calories/diet/nutrition/
  allergies/eczema/psoriasis/tumor/tumour/leukemia/
  lymphoma/melanoma/carcinoma/pneumonia/bronchitis/
  sinusitis/osteoporosis/insomnia/nicotine/cannabis/
  opioid/quarantine/isolation/ventilator/oxygen/
  radiation/mri/ctscan/eeg/labreport/pathology/
  radiology/bleeding/hospitalization/icu, revenue/
  profit/turnover/budget/expense/expenditure/stock/
  bond/withdrawal/interest/tenure/expiry/receipt/
  chargeback/dispute/fraud/coverage/retirement/
  capital/valuation/funding/grant/subsidy/property/
  apartment/zipcode); metadata tails stay clean.
- Redaction latency: repeated new CLI/stdin/stem
  shapes and distinct-key/label pastes stay inside
  the unchanged 2.0s budget.
- Subprocess env: prod22 bare+suffix stems, temp/work/
  source/toolchain dir locators and CI/service bare
  and prefix families (circleci/travis/appveyor/
  buildkite/drone/bitrise/codecov/sonar/bamboo/
  teamcity/concourse/spinnaker/argo/flux/tekton,
  circle/runner/agent/build/job/executor/workspace
  prefixes) survived extra_keep; toolchain homes, GUI
  locators and request ids stay.  A batch spelling
  with trailing dot/space, an ADS colon or a UNC
  prefix no longer bypasses cmd.exe quoting; env
  long-option shebangs refuse, inert flags ride.
  run_bounded timeout/output caps hold.
- SSRF: metadata.google and home.arpa/.arpa literals
  refuse; prod22 identity/health/financial plus
  messaging/social headers (compact spellings
  included) strip cross-origin while ordinary-word
  neighbours stay.
- Shell launch: COM0/LPT0 and superscript device
  components, ${VAR}/!VAR! delayed-expansion and
  ~user/~+/~- home spellings, URL userinfo, wildcard
  components and parent-traversal components launched
  a different object than the one spelled; an ancestor
  junction/symlink to an executable/secret store
  refuses while a linked folder to an ordinary
  document, COM10/CONSOLE neighbours and known
  targets stay allowed.
- Installer: prod22 stems/suffixes/dirs and store
  suffix families (.1pux/.keyfile/.krb5cc/.tfplan/
  .git-credentials/.password-store/.lesshst/.viminfo/
  .wget-hsts/.curlrc/.cookies/.vault-token/
  .consul-token/.nomad-token/.s3cfg/.boto/.my.cnf/
  .stackdump/.wer/.crash/.abbu/.wab/.ndf/.ldf/.cap)
  shipped; reserved-device/trailing-dot-space/ADS
  shipped components shipped; embedded truncated-zip/
  lzfse-v2/lzvn/binary-cpio/VDI/Parallels/Bochs/JKS/
  age/Avro/pcap/pcapng/Unreal/Godot/Figma/OSTree/
  cramfs/romfs/UDF magics shipped under media; a
  plain zlib stream nested in zlib/gzip shipped; a
  secret in any wasm section, a bad wasm version word
  or an out-of-range section id shipped; archive
  entries with traversal/absolute/drive/UNC/ADS/
  trailing names shipped.  Clean entropy media, clean
  wasm and clean compressed payloads still ship.
"""
import gzip
import io
import os
import sys
import time
import zlib
import zipfile
from pathlib import Path

import pytest

os.environ["FRIDAY_DRY_RUN"] = "1"

V = "Xq7!" + "zebra9Kite"
SECRET = ("password: " + "Xq7!").encode() + b"zebra9Kite"


def _masked(text):
    from friday.secrets_text import contains_secret, redact
    return contains_secret(text) and V not in redact(text)


def _clean(text):
    from friday.secrets_text import contains_secret, redact
    return not contains_secret(text) and redact(text) == text


@pytest.mark.parametrize("form", [
    "doppler run -- FEATURE={v} printenv",
    "infisical run -- FEATURE={v} printenv",
    "micromamba run FEATURE={v} printenv",
    "pixi run FEATURE={v} printenv",
    "rye run FEATURE={v} printenv",
    "pdm run FEATURE={v} printenv",
    "guix shell FEATURE={v} printenv",
    "spack env activate FEATURE={v}",
    "vagrant up FEATURE={v}",
    "just FEATURE={v} recipe",
    "task FEATURE={v} build",
    "mage FEATURE={v} build",
    "invoke FEATURE={v} build",
    "doit FEATURE={v}",
    "yarn npm publish --access public FEATURE={v}",
    "pnpm publish FEATURE={v}",
    "bun publish FEATURE={v}",
    "hatch -e x run FEATURE={v} printenv",
    "firejail --env=FEATURE={v} printenv",
    "singularity exec --env FEATURE={v} img printenv",
    "apptainer exec --env FEATURE={v} img printenv",
    "lxc exec ctr -- FEATURE={v} printenv",
    "incus exec ctr -- FEATURE={v} printenv",
    "multipass exec vm -- FEATURE={v} printenv",
    "kubectl exec pod -- FEATURE={v} printenv",
    "oc exec pod -- FEATURE={v} printenv",
    "podman exec -e FEATURE={v} ctr printenv",
    "buildah run -e FEATURE={v} ctr printenv",
    "fakechroot FEATURE={v} printenv",
    "schroot -c x FEATURE={v} printenv",
    "charliecloud run FEATURE={v} printenv",
    "enroot start FEATURE={v} printenv",
    "lxd exec ctr FEATURE={v}",
    "lima shell vm FEATURE={v} printenv",
    "consul exec FEATURE={v} printenv",
    "nomad alloc exec x FEATURE={v} printenv",
    "bubblewrap --setenv FEATURE {v} printenv",
    "bwrap --setenv FEATURE {v} printenv",
    "kaniko --build-arg FEATURE={v}",
    "buildkit build --opt build-arg:FEATURE={v}",
    "bazel build --action_env=FEATURE={v} //x",
    "buck2 build --modifier FEATURE={v} //x",
    "spark-submit --conf spark.feature={v} app.py",
    "flink run -Dfeature={v} job.jar",
    "terragrunt apply -var feature={v}",
    "cdktf deploy -var feature={v}",
    "helm install x chart --set feature={v}",
    "helm template x chart --set feature={v}",
    "kustomize edit set configmap x "
    "--from-literal=feature={v}",
    "salt-call state.apply feature={v}",
    "kafka-topics --create --topic x "
    "--config feature={v}",
    "dbt run --vars '{{\"feature\": \"{v}\"}}'",
    "bq query --parameter=feature:STRING:{v} "
    "'select @feature'",
    "flux create secret tls x --cert={v} --key={v}",
    "nix-shell --argstr feature {v}",
    "psql -v feature={v} -c 'select 1'",
    "sonar-scanner -Dsonar.login={v}",
    "pass insert feature/{v}",
    "pass insert feature {v}",
    "rbw add feature {v}",
    "lpass add feature {v}",
    "secret-tool store --label=x feature {v}",
    "kwallet-query -w feature kdewallet {v}",
    "vault kv put secret/x feature={v}",
    "vault write secret/x feature={v}",
    "airflow variables set FEATURE {v}",
    "prefect secret create FEATURE {v}",
    "appwrite functions createVariable "
    "--key FEATURE --value {v}",
    "pocketbase admin create bob@x {v}",
    "ghost config set feature {v}",
    "smbpasswd -a bob {v}",
    "emqx ctl admins add bob {v}",
    "activemq user add bob {v}",
    "zookeeper-shell host create /feature {v}",
    "hadoop credential create feature -value {v}",
    "neo4j-admin user set-password bob {v}",
    "consul acl token create -description {v}",
    "nomad acl token create -name {v}",
    "bw create item {v}",
    "op vault create feature {v}",
    "1password item create --title x {v}",
    "mosquitto_ctrl dynsec createClient bob -p {v}",
    "vernemq vmq-passwd -c pw bob {v}",
    "memcached -Y {v}",
    "age -r {v} -o f.age f",
    "minisign -s {v} -m f",
    "cosign sign --key {v} img",
    "cfssl gencert -key {v} csr.json",
    "codesign --keychain {v} app",
    "step ca certificate bob crt {v}",
    "sops --set '[\"feature\"] \"{v}\"' f.yaml",
    "curl -H 'X-Feature: {v}' https://h",
    "wget --header='X-Feature: {v}' https://h",
    "axel -N {v} https://h/f",
    "duplicity --encrypt-key {v} /data file:///backup",
    "tarsnap --keyfile {v} -cf arch /data",
    "gcloud auth activate-service-account "
    "--key-file={v}",
    "esxcli system account set -i bob -p {v}",
    "virsh secret-set-value --secret x --base64 {v}",
    "hydra -l bob -p {v} ssh://host",
    "crackmapexec smb host -u bob -p {v}",
    "winrm -r host -u bob -p {v} cmd",
    "impacket-psexec bob:{v}@host",
    "john --wordlist={v} hash",
    "hashcat -a 0 hash {v}",
    "runas /user:bob /savecred {v}",
    "net localgroup admins bob /add {v}",
    "php artisan tinker --execute=\"{v}\"",
    "rails runner \"{v}\"",
    "django-admin shell -c \"{v}\"",
    "puppet apply -e \"{v}\"",
    "chef-client -j {v}",
    "mongosh --eval \"feature='{v}'\"",
    "redis-cli eval \"return '{v}'\" 0",
    "duckdb -c \"set variable feature='{v}'\"",
    "sqlite3 db \".parameter set @feature {v}\"",
    "sqlite3 -cmd '.auth {v}' db",
    "mysql --init-command=\"set @feature='{v}'\"",
    "snowflake sql -q \"{v}\"",
    "snowsql -p {v}",
    "jenkins-cli groovy = {v}",
    "docker secret create feature - <<< {v}",
    "podman secret create feature - <<< {v}",
    "cryptsetup luksAddKey /dev/sda "
    "--key-file - <<< {v}",
    "pdbedit -a bob -t <<< {v}",
    "hbase shell <<< \"{v}\"",
])
def test_cli_next_families_masked(form):
    assert _masked(form.format(v=V)), form


@pytest.mark.parametrize("text", [
    "vite build --mode production",
    "echo hello | cat",
    "echo hello | less",
    "echo hello | python3 -",
    "tool --marriage-type demo",
    "marriage_type=demo",
    "tool --tumor-type demo",
    "tumor_type=demo",
    "tool --budget-type demo",
    "budget_type=demo",
    "tool --health-check demo",
    "health_check=demo",
])
def test_cli_next_benign_clean(text):
    assert _clean(text), text


@pytest.mark.parametrize("form", [
    "echo {v} | gtts-cli -",
    "echo {v} | edge-tts --text -",
    "echo {v} | mimic3",
    "echo {v} | coqui-tts",
    "echo {v} | bark",
    "echo {v} | xdialog --msgbox - 10 40",
    "echo {v} | gdialog --msgbox - 10 40",
    "echo {v} | cdialog --msgbox - 10 40",
    "echo {v} | dialog --textbox /dev/stdin 10 40",
    "echo {v} | whiptail --textbox /dev/stdin 10 40",
    "echo {v} | gum input",
    "echo {v} | skim",
    "echo {v} | sk",
    "echo {v} | peco",
    "echo {v} | percol",
    "echo {v} | selecta",
    "echo {v} | fzy",
    "echo {v} | pick",
    "echo {v} | walker",
    "echo {v} | anyrun",
    "echo {v} | waybar",
    "echo {v} | polybar x",
    "echo {v} | lemonbar",
    "echo {v} | dzen2",
    "echo {v} | conky -t -",
    "echo {v} | tv",
    "echo {v} | television",
    "echo {v} | wlogout",
    "echo {v} | nwg-bar",
    "echo {v} | eww open x",
    "echo {v} | ags run",
    "echo {v} | bash -s",
    "echo {v} | sh -s",
    "echo {v} | zsh -s",
    "echo {v} | fish -c -",
    "echo {v} | nu -c -",
    "echo {v} | elvish -c -",
    "echo {v} | xonsh -c -",
    "echo {v} | python3 -",
    "echo {v} | python -",
    "echo {v} | node -",
    "echo {v} | deno eval -",
    "echo {v} | bun run -",
    "echo {v} | ruby -",
    "echo {v} | perl -",
    "echo {v} | php -",
    "echo {v} | Rscript -",
    "echo {v} | julia -",
    "echo {v} | groovy -",
    "echo {v} | kotlin -script -",
    "echo {v} | scala -",
    "echo {v} | clojure -",
    "echo {v} | sbcl --script -",
    "echo {v} | racket -",
    "echo {v} | guile -",
    "echo {v} | tclsh -",
    "echo {v} | powershell -Command -",
    "echo {v} | pwsh -c -",
    "echo {v} | cmd /c -",
    "echo {v} | cscript //nologo -",
    "echo {v} | wscript -",
    "echo {v} | xq -f -",
    "echo {v} | redis-cli --pipe",
    "echo {v} | memcached-tool host",
    "echo {v} | netcat host 1234",
    "echo {v} | xh POST https://h @-",
    "echo {v} | wscat -c ws://host",
    "echo {v} | mqtt pub -t feature",
    "echo {v} | mosquitto_pub -t feature -s",
    "echo {v} | pulsar-client produce f -m -",
    "echo {v} | rabbitmqadmin publish routing_key=f",
    "echo {v} | sqs send-message --queue-url u "
    "--message-body -",
    "echo {v} | gcloud pubsub topics publish t "
    "--message=-",
    "echo {v} | az servicebus queue send -",
    "echo {v} | mailx -s x bob@x",
    "echo {v} | msmtp bob@x",
    "echo {v} | neomutt -s x bob@x",
    "echo {v} | aerc",
    "echo {v} | alpine",
    "echo {v} | pine",
    "echo {v} | slack-cli post -",
    "echo {v} | discord-cli send -",
    "echo {v} | telegram-cli -W",
    "echo {v} | signal-cli send bob",
    "echo {v} | whatsapp-cli send bob",
    "echo {v} | matrix-commander --message -",
    "echo {v} | gomuks",
    "echo {v} | weechat -r -",
    "echo {v} | irssi -c host",
    "echo {v} | hexchat -",
    "echo {v} | pidgin -",
    "echo {v} | finch -",
    "echo {v} | profanity -",
    "echo {v} | mcabber -",
    "echo {v} | cupsfilter -",
    "echo {v} | enscript -",
    "echo {v} | a2ps -",
    "echo {v} | typst compile - out.pdf",
    "echo {v} | latex -",
    "echo {v} | pdflatex -",
    "echo {v} | xelatex -",
    "echo {v} | troff -",
    "echo {v} | nroff -",
    "echo {v} | man -l -",
    "echo {v} | info -",
    "echo {v} | less",
    "echo {v} | more",
    "echo {v} | most",
    "echo {v} | bat",
    "echo {v} | cat",
    "echo {v} | rar a -si a.rar",
    "echo {v} | snzip -c > f.sz",
    "echo {v} | lzop -c > f.lzo",
    "echo {v} | patch -",
    "echo {v} | ed -",
    "echo {v} | ex -",
    "echo {v} | vi -",
    "echo {v} | vim -",
    "echo {v} | nvim -",
    "echo {v} | nano -",
    "echo {v} | micro -",
    "echo {v} | helix -",
    "echo {v} | kak -",
    "echo {v} | code -",
    "echo {v} | subl -",
    "echo {v} | atom -",
    "echo {v} | gedit -",
    "echo {v} | kate -",
    "echo {v} | mousepad -",
    "echo {v} | pluma -",
    "echo {v} | xed -",
    "echo {v} | clipboard",
    "echo {v} | clip",
    "echo {v} | lemonade copy",
    "echo {v} | qdbus org.kde.klipper /klipper "
    "setClipboardContents -",
    "echo {v} | dbus-send --session "
    "--dest=org.x / x.Y string:-",
    "echo {v} | busctl call org.x / x Y s -",
    "echo {v} | journalctl --file=-",
    "echo {v} | syslog-ng -",
    "echo {v} | rsyslogd -",
    "echo {v} | syslogd -",
    "echo {v} | splunk add oneshot -",
    "echo {v} | datadog-agent check -",
    "echo {v} | newrelic-admin run-program -",
    "echo {v} | otelcol --config -",
    "echo {v} | jaeger-agent -",
    "echo {v} | zipkin -",
    "echo {v} | grafana-cli plugins install -",
    "echo {v} | prometheus --config.file=-",
    "echo {v} | alertmanager --config.file=-",
    "echo {v} | thanos receive -",
    "echo {v} | cortex -config.file=-",
    "echo {v} | loki -config.file=-",
    "echo {v} | tempo -config.file=-",
    "echo {v} | mimir -config.file=-",
    "echo {v} | pyroscope -",
    "echo {v} | alloy run -",
    "printf %s {v} | python3 -",
    "cat <<< {v} | less",
])
def test_stdin_next_consumers_masked(form):
    assert _masked(form.format(v=V)), form


STEMS = [
    "MARRIAGE", "DIVORCE", "SEXUALITY", "ORIENTATION",
    "HERITAGE", "CREED", "WORSHIP", "POLITICAL",
    "IDEOLOGY", "ACTIVIST", "PROTEST", "MIGRATION",
    "REFUGEE", "ASYLUM", "ANCESTOR", "DESCENDANT",
    "ORPHAN", "DEPENDENTS", "BIRTHCERTIFICATE",
    "DRIVINGLICENCE", "DRIVINGLICENSE", "PHYSICIAN",
    "VIRUS", "BACTERIA", "PAIN", "WOUND", "INJURY",
    "FRACTURE", "MENSTRUATION", "MENOPAUSE",
    "ABORTION", "MENTAL", "BIPOLAR", "SCHIZOPHRENIA",
    "AUTISM", "ADHD", "DEMENTIA", "ALZHEIMER",
    "PARKINSON", "RESPIRATION", "CALORIES", "DIET",
    "NUTRITION", "ALLERGIES", "ECZEMA", "PSORIASIS",
    "TUMOR", "TUMOUR", "LEUKEMIA", "LYMPHOMA",
    "MELANOMA", "CARCINOMA", "PNEUMONIA",
    "BRONCHITIS", "SINUSITIS", "OSTEOPOROSIS",
    "INSOMNIA", "NICOTINE", "CANNABIS", "OPIOID",
    "QUARANTINE", "ISOLATION", "VENTILATOR",
    "OXYGEN", "RADIATION", "MRI", "CTSCAN", "EEG",
    "LABREPORT", "PATHOLOGY", "RADIOLOGY",
    "BLEEDING", "HOSPITALIZATION", "ICU", "REVENUE",
    "PROFIT", "TURNOVER", "BUDGET", "EXPENSE",
    "EXPENDITURE", "STOCK", "BOND", "WITHDRAWAL",
    "INTEREST", "TENURE", "EXPIRY", "RECEIPT",
    "CHARGEBACK", "DISPUTE", "FRAUD", "COVERAGE",
    "RETIREMENT", "CAPITAL", "VALUATION", "FUNDING",
    "GRANT", "SUBSIDY", "PROPERTY", "APARTMENT",
    "ZIPCODE", "FOO_MARRIAGE", "FOO_TUMOR",
    "FOO_BUDGET",
]


@pytest.mark.parametrize("key", STEMS)
def test_assignment_next_masked(key):
    assert _masked(key + "=" + V), key


@pytest.mark.parametrize("key", STEMS)
def test_flag_next_masked(key):
    flag = "--" + key.lower().replace("_", "-")
    assert _masked("tool " + flag + " " + V), flag


def test_redact_repeat_next_shapes_fast():
    from friday.secrets_text import redact
    redact("password: " + V)  # warm caches/compile
    for unit, count in (
            ("echo synthetic123 | python3 - ", 3000),
            ("echo synthetic123 | less ", 3000),
            ("echo synthetic123 | cat ", 3000),
            ("doppler run -- FEATURE=synthetic123 "
             "printenv ", 2000),
            ("kaniko --build-arg FEATURE=synthetic123 ",
             3000),
            ("pass insert feature/synthetic123 ", 2000),
            ("tool --marriage synthetic123 ", 4000),
            ("tool --tumor synthetic123 ", 4000),
            ("echo hello | cat ", 3000)):
        text = unit * count
        start = time.perf_counter()
        redact(text)
        assert time.perf_counter() - start < 2.0, unit
    for text in (
            " ".join(f"MARRIAGE{i}=value{i}"
                     for i in range(6000)),
            " ".join(f"FEATURE{i}=value{i}"
                     for i in range(8000)),
            " ".join(f"tool --marriage{i} value{i}"
                     for i in range(4000)),
            " ".join(f"password{i}: value{i}"
                     for i in range(4000))):
        start = time.perf_counter()
        redact(text)
        assert time.perf_counter() - start < 2.0


def test_env_next_families_blocked_toolchain_kept():
    from friday.bounded_subprocess import (
        GUI_ENV_KEEP, scrubbed_env)
    blocked = [
        "MARRIAGE", "DIVORCE", "SEXUALITY",
        "ORIENTATION", "HERITAGE", "CREED", "WORSHIP",
        "POLITICAL", "IDEOLOGY", "ACTIVIST",
        "PROTEST", "MIGRATION", "REFUGEE", "ASYLUM",
        "ANCESTOR", "DESCENDANT", "ORPHAN",
        "DEPENDENTS", "PHYSICIAN", "VIRUS",
        "BACTERIA", "PAIN", "WOUND", "INJURY",
        "FRACTURE", "MENSTRUATION", "MENOPAUSE",
        "ABORTION", "MENTAL", "BIPOLAR",
        "SCHIZOPHRENIA", "AUTISM", "ADHD", "DEMENTIA",
        "ALZHEIMER", "PARKINSON", "RESPIRATION",
        "CALORIES", "DIET", "NUTRITION", "ALLERGIES",
        "ECZEMA", "PSORIASIS", "TUMOR", "LEUKEMIA",
        "PNEUMONIA", "OSTEOPOROSIS", "INSOMNIA",
        "NICOTINE", "CANNABIS", "OPIOID",
        "QUARANTINE", "VENTILATOR", "OXYGEN",
        "RADIATION", "MRI", "PATHOLOGY", "RADIOLOGY",
        "REVENUE", "PROFIT", "TURNOVER", "BUDGET",
        "EXPENSE", "STOCK", "BOND", "WITHDRAWAL",
        "INTEREST", "TENURE", "EXPIRY", "RECEIPT",
        "CHARGEBACK", "DISPUTE", "FRAUD", "COVERAGE",
        "RETIREMENT", "CAPITAL", "VALUATION",
        "FUNDING", "GRANT", "SUBSIDY", "PROPERTY",
        "APARTMENT", "ZIPCODE", "FOO_MARRIAGE",
        "FOO_TUMOR", "FOO_BUDGET",
        "FOO_TEMP_DIR", "FOO_WORK_DIR", "FOO_SRC_DIR",
        "FOO_LIB_DIR", "FOO_BIN_DIR",
        "FOO_INCLUDE_DIR", "FOO_SHARE_DIR",
        "FOO_DOC_DIR", "FOO_MAN_DIR", "FOO_INFO_DIR",
        "FOO_LOCALE_DIR", "FOO_FONT_DIR",
        "FOO_ICON_DIR", "FOO_THEME_DIR",
        "FOO_PLUGIN_DIR", "FOO_EXTENSION_DIR",
        "FOO_MODULE_DIR", "FOO_PACKAGE_DIR",
        "FOO_VENDOR_DIR", "FOO_DEPS_DIR",
        "FOO_TARGET_DIR", "FOO_DIST_DIR",
        "FOO_RELEASE_DIR", "FOO_DEBUG_DIR",
        "CIRCLECI", "CIRCLE_BUILD_NUM", "TRAVIS",
        "APPVEYOR", "BUILDKITE", "DRONE", "BITRISE",
        "CODECOV", "SONAR", "BAMBOO", "TEAMCITY",
        "CONCOURSE", "SPINNAKER", "ARGO", "FLUX",
        "TEKTON", "BUILD_NUMBER", "BUILD_URL",
        "JOB_NAME", "EXECUTOR_NUMBER", "AGENT_NAME",
        "RUNNER_NAME", "RUNNER_OS", "WORKSPACE_ID",
    ]
    keep = [
        "REQUEST_ID", "BUILD_ID", "CARGO_HOME",
        "JAVA_HOME",
        "VIRTUAL_ENV", "DISPLAY", "LANG", "TERM",
        "COLORTERM", "NO_COLOR", "CI", "TZ", "SHELL",
        "USER", "LOGNAME", "XAUTHORITY",
        "WAYLAND_DISPLAY",
    ]
    source = {name: "/tmp/x" for name in blocked + keep}
    source["PATH"] = "/usr/bin"
    env = scrubbed_env(
        source=source,
        extra_keep=blocked + keep + list(GUI_ENV_KEEP))
    for name in blocked:
        assert name not in env, name
    for name in keep:
        assert env.get(name) == "/tmp/x", name


def test_batch_spelling_and_shebang_long_options(
        tmp_path):
    from friday.bounded_subprocess import (
        _shebang_interpreter, _spawn_argv)
    # Trailing dot/space, ADS and UNC batch spellings
    # must not bypass cmd.exe quoting.
    for program in (
            "x.bat.", "x.bat ", "x.cmd.", "x.cmd ",
            "x.bat:stream", r"C:\tools\x.bat:stream",
            r"\\server\share\x.bat",
            "//server/share/x.cmd",
            r"\/server/share/x.bat"):
        with pytest.raises(OSError):
            _spawn_argv(
                program, ["a&b"], windows=True,
                env={"COMSPEC":
                     r"C:\Windows\System32\cmd.exe"})
    argv = _spawn_argv(
        "x.bat", ["a&b"], windows=True,
        env={"COMSPEC": r"C:\Windows\System32\cmd.exe"})
    assert argv[0].endswith("cmd.exe")
    assert argv[1:5] == ["/d", "/v:off", "/s", "/c"]
    # env long options refuse; inert flags ride.
    for line, ok in (
            ("#!/usr/bin/env --unset=FOO python3",
             False),
            ("#!/usr/bin/env --path=/tmp python3",
             False),
            ("#!/usr/bin/env --chdir=/tmp python3",
             False),
            ("#!/usr/bin/env --ignore-environment "
             "python3", False),
            ("#!/usr/bin/env -S python3 -u", True),
            ("#!/usr/bin/python3 -u", True),
            ("#!/bin/sh -e", True)):
        script = tmp_path / "tool"
        script.write_text(line + "\n", encoding="utf-8")
        got = _shebang_interpreter(str(script))
        assert (got is not None) is ok, line


def test_run_bounded_caps_hold():
    from friday.bounded_subprocess import run_bounded
    # sys.executable -c children only: /bin/echo and
    # /bin/sh do not exist on Windows, and the daemon's
    # own interpreter is the one trusted child on
    # either host.
    py = sys.executable
    result = run_bounded(
        [py, "-c", "print('hi')"], timeout_s=10)
    assert result.returncode == 0
    assert result.stdout == "hi\n"
    result = run_bounded(
        [py, "-c", "import time; time.sleep(2)"],
        timeout_s=0.2)
    assert result.timed_out
    result = run_bounded(
        [py, "-c",
         "import sys; sys.stdout.write('y' * 100000)"],
        timeout_s=10, max_stdout_chars=1000)
    assert len(result.stdout) == 1000
    assert result.overflow
    # Non-finite / oversized caps clamp, never widen.
    result = run_bounded(
        [py, "-c", "print('hi')"],
        timeout_s=float("inf"),
        max_stdout_chars=10 ** 18)
    assert result.returncode == 0
    with pytest.raises((ValueError, FileNotFoundError)):
        run_bounded([])
    with pytest.raises((ValueError, FileNotFoundError)):
        run_bounded(["nonexistent-xyz-jarvis-holdout"])


def test_redirect_strips_next_headers():
    from friday.safety.web_fetch import _redirect_next
    gone = [
        "X-Marriage", "X-Divorce", "X-Sexuality",
        "X-Orientation", "X-Heritage", "X-Creed",
        "X-Worship", "X-Political", "X-Ideology",
        "X-Activist", "X-Protest", "X-Migration",
        "X-Refugee", "X-Asylum", "X-Ancestor",
        "X-Descendant", "X-Orphan", "X-Dependents",
        "X-Physician", "X-Virus", "X-Bacteria",
        "X-Pain", "X-Wound", "X-Injury", "X-Fracture",
        "X-Menstruation", "X-Menopause", "X-Abortion",
        "X-Mental", "X-Bipolar", "X-Schizophrenia",
        "X-Autism", "X-Adhd", "X-Dementia",
        "X-Alzheimer", "X-Parkinson", "X-Respiration",
        "X-Calories", "X-Diet", "X-Nutrition",
        "X-Allergies", "X-Eczema", "X-Psoriasis",
        "X-Tumor", "X-Tumour", "X-Leukemia",
        "X-Lymphoma", "X-Melanoma", "X-Carcinoma",
        "X-Pneumonia", "X-Bronchitis", "X-Sinusitis",
        "X-Osteoporosis", "X-Insomnia", "X-Nicotine",
        "X-Cannabis", "X-Opioid", "X-Quarantine",
        "X-Isolation", "X-Ventilator", "X-Oxygen",
        "X-Radiation", "X-Mri", "X-Ctscan", "X-Eeg",
        "X-Labreport", "X-Pathology", "X-Radiology",
        "X-Bleeding", "X-Hospitalization", "X-Icu",
        "X-Revenue", "X-Profit", "X-Turnover",
        "X-Budget", "X-Expense", "X-Expenditure",
        "X-Stock", "X-Bond", "X-Withdrawal",
        "X-Interest", "X-Tenure", "X-Expiry",
        "X-Receipt", "X-Chargeback", "X-Dispute",
        "X-Fraud", "X-Coverage", "X-Retirement",
        "X-Capital", "X-Valuation", "X-Funding",
        "X-Grant", "X-Subsidy", "X-Property",
        "X-Apartment", "X-Zipcode", "X-Skype",
        "X-Viber", "X-Wechat", "X-Kakao",
        "X-Snapchat", "X-Tiktok", "X-Instagram",
        "X-Facebook", "X-Twitter", "X-Linkedin",
        "X-Reddit", "X-Pinterest", "X-Twitch",
        "X-Youtube",
        "XMarriage", "XTumor", "XBudget", "XSkype",
        "XInstagram", "XYoutube",
    ]
    keep = [
        "X-Request-Id", "X-Marriagely", "X-Tumorly",
        "X-Budgetly", "X-Skyped", "X-Painted",
        "X-Dietly", "Accept", "User-Agent",
    ]
    headers = {name: "v" for name in gone + keep}
    _url, _method, _body, kept = _redirect_next(
        "https://example.com/a", "GET", None, headers,
        302, "https://other.example/b")
    for name in gone:
        assert name not in kept, name
    for name in keep:
        assert name in kept, name


def test_ssrf_metadata_and_arpa_hosts():
    from friday.safety.web_fetch import (
        literal_ssrf_refusal)
    for url in (
            "http://metadata.google/",
            "http://metadata.google./",
            "http://home.arpa/",
            "http://home.arpa./",
            "http://foo.arpa/",
            "http://router.home.arpa/",
            "http://1.0.0.127.in-addr.arpa/"):
        assert literal_ssrf_refusal(url), url
    assert literal_ssrf_refusal(
        "https://8.8.8.8/") is None
    assert literal_ssrf_refusal(
        "https://example.com/") is None


@pytest.mark.parametrize("target", [
    r"C:\Users\bob\COM0.txt",
    r"C:\Users\bob\LPT0.txt",
    "C:\\Users\\bob\\COM\u00b2.txt",
    "C:\\Users\\bob\\LPT\u00b3.txt",
    r"${USERPROFILE}\notes.txt",
    r"${TEMP}/notes.txt",
    r"!USERPROFILE!\notes.txt",
    r"~bob\notes.txt",
    r"~+\notes.txt",
    r"~-\notes.txt",
    "https://user:pass@example.com/",
    "https://user@example.com/notes",
    r"C:\Users\bob\notes*txt",
    r"C:\Users\bob\notes?txt",
    r"C:\Users\bob\..\bob\notes.txt",
    r"C:\Users\bob\notes.txt\..\..\evil.txt",
    r"..\notes.txt",
])
def test_launch_next_shapes_refused(target):
    from friday.windows.shell import (
        validate_launch_target)
    with pytest.raises(Exception):
        validate_launch_target(target)


@pytest.mark.parametrize("target", [
    r"C:\Users\bob\notes.txt",
    r"C:\Users\bob\COM10.txt",
    r"C:\Users\bob\CONSOLE.txt",
    r"C:\Users\bob\contact.txt",
    r"C:\Users\bob\auxiliary.txt",
    r"C:\Users\bob\null.txt",
    "https://example.com/notes",
])
def test_launch_next_neighbours_allowed(target):
    from friday.windows.shell import (
        validate_launch_target)
    assert validate_launch_target(target) == target


def test_launch_linked_ancestor_judged(
        tmp_path, monkeypatch):
    from friday.windows.shell import (
        validate_launch_target)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "notes.txt").write_text(
        "x", encoding="utf-8")
    secret_dir = tmp_path / "vault"
    secret_dir.mkdir()
    (secret_dir / "notes.txt").write_text(
        "y", encoding="utf-8")
    os.symlink(outside, tmp_path / "linkdir")
    os.symlink(secret_dir, tmp_path / "secretlink")
    monkeypatch.chdir(tmp_path)
    # Linked folder to an ordinary document stays.
    target = "linkdir/notes.txt"
    assert validate_launch_target(target) == target
    # Linked folder to a secret store refuses.
    with pytest.raises(Exception):
        validate_launch_target("secretlink/notes.txt")


def _installer():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "build_installer_prod22",
        Path(__file__).resolve().parents[2]
        / "scripts" / "build_installer.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_installer_next_forbidden_names():
    bi = _installer()
    stems = [key.lower() for key in STEMS
             if not key.startswith("FOO_")]
    for stem in stems:
        assert bi._forbidden_shipped(
            (stem + ".txt",)), stem
        assert bi._forbidden_shipped(
            ("a." + stem,)), stem
        assert bi._forbidden_shipped(
            ("." + stem, "foo")), stem
    for suffix in (".1pux", ".keyfile", ".krb5cc",
                   ".tfplan", ".git-credentials",
                   ".password-store", ".lesshst",
                   ".viminfo", ".wget-hsts", ".curlrc",
                   ".cookies", ".vault-token",
                   ".consul-token", ".nomad-token",
                   ".s3cfg", ".boto", ".my.cnf",
                   ".stackdump", ".wer", ".crash",
                   ".abbu", ".wab", ".ndf", ".ldf",
                   ".cap"):
        assert bi._forbidden_shipped(
            ("a" + suffix,)), suffix
    # Reserved/trailing/ADS components, any position.
    for parts in (("CON.txt",), ("NUL",),
                  ("COM0.txt",), ("LPT0.txt",),
                  ("notes.txt.",), ("notes.txt ",),
                  ("notes.txt:stream",),
                  ("dir.", "notes.txt"),
                  ("dir ", "notes.txt"),
                  ("CON", "notes.txt")):
        assert bi._forbidden_shipped(parts), parts
    for name in ("notes.txt", "marriage-guide.txt",
                 "tumor-guide.txt", "data.csv",
                 "media/foo", "readme.md",
                 "console.txt", "contact.txt"):
        assert not bi._forbidden_shipped(
            tuple(name.split("/"))), name


def test_installer_embedded_magics_and_nested(
        tmp_path):
    bi = _installer()
    magics = [
        b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08",
        b"bvx2", b"bvxn", b"\x71\xc7", b"\xc7\x71",
        b"<<< Oracle VM VirtualBox Disk Image >>>",
        b"WithoutFreeSpace", b"Redolog",
        b"\xfe\xed\xfe\xed", b"age-encryption.org",
        b"Obj\x01", b"\xd4\xc3\xb2\xa1",
        b"\xa1\xb2\xc3\xd4", b"\x0a\x0d\x0d\x0a",
        b"\xc1\x83\x2a\x9e", b"GDPC", b"fig-kiwi",
        b"OSTREE", b"\x45\x3d\xcd\x28", b"-rom1fs-",
        b"NSR02", b"NSR03",
    ]
    for magic in magics:
        path = tmp_path / "a.jpg"
        path.write_bytes(
            b"\xff\xd8" + magic + b"\x00" * 200
            + b"\xff\xd9")
        assert bi._content_has_secret(path) is True, \
            magic
    # Plain zlib nested in zlib/gzip, and the same
    # inside a zip entry.
    for name, data in (
            ("a.dat", zlib.compress(
                zlib.compress(SECRET))),
            ("a.jpg", b"\xff\xd8" + gzip.compress(
                zlib.compress(SECRET)) + b"\xff\xd9"),
            ("a.dat", zlib.compress(
                gzip.compress(SECRET)))):
        path = tmp_path / name
        path.write_bytes(data)
        assert bi._content_has_secret(path) is True, \
            name
        assert bi._entry_has_secret(
            name, data, 0) is True, name
    # Clean entropy media and clean compressed
    # payloads still ship.
    path = tmp_path / "a.jpg"
    path.write_bytes(
        b"\xff\xd8" + bytes(
            (i * 167 + 13) % 256 for i in range(65536))
        + b"\xff\xd9")
    assert bi._content_has_secret(path) is False
    path.write_bytes(
        b"\xff\xd8" + gzip.compress(b"hello world")
        + b"\xff\xd9")
    assert bi._content_has_secret(path) is False
    path = tmp_path / "a.dat"
    path.write_bytes(zlib.compress(b"hello world"))
    assert bi._content_has_secret(path) is False


def test_installer_wasm_sections_and_version(tmp_path):
    bi = _installer()
    wasm = b"\x00asm\x01\x00\x00\x00"
    cases = [
        ("clean.wasm", wasm, False),
        ("pad.wasm", wasm + b"\x00" * 64, False),
        ("badver.wasm",
         b"\x00asm\xff\xff\xff\xff", True),
        ("zerver.wasm",
         b"\x00asm\x00\x00\x00\x00", True),
        ("badsec.wasm",
         wasm + bytes([14, 0]), True),
        ("badsec2.wasm",
         wasm + bytes([99, 0]), True),
    ]
    # A secret in any section payload, not just
    # custom/data.
    for section in range(0, 14):
        cases.append((
            f"sec{section}.wasm",
            wasm + bytes([section, len(SECRET)])
            + SECRET, True))
    for name, data, want in cases:
        path = tmp_path / name
        path.write_bytes(data)
        assert bi._content_has_secret(path) is want, \
            name
        assert bi._entry_has_secret(
            name, data, 0) is want, name


def test_installer_archive_entry_names(tmp_path):
    bi = _installer()
    for entry in ("../x.txt", "/x.txt", "C:\\x.txt",
                  "C:/x.txt",
                  "\\\\server\\share\\x.txt",
                  "x/../../y.txt", "x.txt:stream",
                  "CON.txt", "x.txt.", "x.txt ",
                  ".env", "a/.env"):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr(entry, "hello")
        path = tmp_path / "bundle.zip"
        path.write_bytes(buf.getvalue())
        assert bi._content_has_secret(path) is True, \
            entry
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("notes.txt", "hello")
        zf.writestr("dir/readme.md", "hello")
    path = tmp_path / "bundle.zip"
    path.write_bytes(buf.getvalue())
    assert bi._content_has_secret(path) is False


def test_which_plant_and_path_entries_refused(
        tmp_path, monkeypatch):
    from friday.bounded_subprocess import (
        acceptable_which_hit, resolve_executable)
    cwd = tmp_path / "cwd"
    tools = tmp_path / "tools"
    outside = tmp_path / "outside"
    for directory in (cwd, tools, outside):
        directory.mkdir(parents=True, exist_ok=True)
    clean = tools / "clean"
    clean.write_text("x", encoding="utf-8")
    clean.chmod(0o755)
    planted = outside / "planted"
    planted.write_text("y", encoding="utf-8")
    planted.chmod(0o755)
    os.symlink(outside, tools / "linkdir")
    monkeypatch.chdir(cwd)
    assert resolve_executable(
        "clean", env={"PATH": str(tools)}) == str(clean)
    # A PATH entry that is the cwd through a link
    # resolves nothing, clean tool beside it still does.
    os.symlink(cwd, tools / "cwdlink")
    local = cwd / "localtool"
    local.write_text("z", encoding="utf-8")
    local.chmod(0o755)
    assert resolve_executable(
        "localtool",
        env={"PATH": str(tools / "cwdlink")}) is None
    assert acceptable_which_hit(
        str(clean), "clean") == str(clean)
    for found in (
            "clean", str(cwd / "clean"),
            str(tools / "linkdir" / "clean"),
            str(tools / "clean:stream"),
            str(tools / "CLEAN~1"),
            "//server/share/clean",
            str(tools / "other")):
        assert acceptable_which_hit(
            found, "clean") is None, found
