# Log schema

This document defines the field names of each log row in VictoriaLogs. It is
part of issue #1387. The component `kubernetes/components/log-schema` holds one
shared VRL file, `normalize.vrl`. The pod DaemonSet, `log-ingest` and
`hyperdrive-journal` all use it.

## Rules

1. A pipeline can rename and move fields. It must never change or remove a
   value. It must never filter or drop an event to correct a field.
   Exception: a pipeline can set `timestamp` to the event time of the record.
   The time of the read stays in `log.record.original`.
2. Before any other step, the full received entry is copied as one JSON string
   into `log.record.original`. For socket and syslog input this is the raw
   line. For pods it is the raw container log line plus the received fields.
3. Use OpenTelemetry (OTel) names where a stable name exists. Use the
   `starforge.*` prefix for the other names.
4. The top-level `host`, `source` and `service` fields are replaced by
   `host.name`, `starforge.source` and `service.name`. There are no duplicates.
5. Do not add a new field to `_stream_fields`. Keep variable values (IDs,
   addresses) out of stream fields.

A dotted name, for example `host.name`, is one flat key in the JSON row.

## Common fields

"Set by" names the path that sets the field. `shared VRL` is `normalize.vrl`.
`caller` is the pipeline that runs before the shared VRL.

| Field | Meaning | Set by |
|---|---|---|
| `host.name` | Host that made the log. For pods: the node (`kubernetes.pod_node_name`). | caller sets `host`; shared VRL moves it |
| `k8s.node.name` | Node name. Pod events only. | shared VRL, from `kubernetes.pod_node_name` |
| `starforge.source` | Transport: `talos`, `talos-kernel`, `syslog`, `unifi`, `unifi-cef`, `journald`, `docker`, `file`, `kmsg` ... | caller sets `source`; shared VRL moves it |
| `service.name` | Service, unit, container or app name. | caller sets `service`; shared VRL moves it |
| `starforge.format` | Format of `message` (`json`, `cef`, `unifi-firewall`, `adguard-querylog`, `klog`, `python-text` ...). Optional. | caller or a format parser (#1388-#1397) |
| `event.name` | Event class (old `entry`). | format parser, or caller |
| `message` | Log text. It is the `_msg` field. Each known source sets it (#1548). A JSON pod line with no text key and no known access log format has no `message`. | source, or a pipeline step that reads the text from a known field |
| `timestamp` | Event time. It is the `_time` field. | source or caller |
| `starforge.receipt_time` | Time when Vector received the entry. | shared VRL (`now()`), unless the caller set it |
| `starforge.time_source` | Origin of the row time. `receipt`: the row time is the time when Vector received the entry. `event`: a format parser set the row time from the line. Syslog rows only. | caller (`log-ingest`), or format parser |
| `syslog_timestamp` | Time in the syslog header (the envelope time). Syslog rows that `parse_syslog` accepts. | caller (`log-ingest`) |
| `severity_text` | First present value of `level`, `severity`, `PRIORITY`, `lvl`, `log.level`, as received. `PRIORITY` is not read for a Docker container row from the journal. | shared VRL |
| `severity_number` | OTel number 1-24. `0` if the value is not recognized or absent. | shared VRL |
| `starforge.parse_status` | `ok`, `unsupported` or `malformed`. No row is dropped. | shared VRL; a format parser can overwrite it |
| `log.record.original` | Full received entry as one JSON string. | caller (raw line), or shared VRL (`encode_json(.)`) |

`severity_number:>=17` selects errors in all sources.

### Parse status

| Value | When |
|---|---|
| `malformed` | The caller set `parse_error`, or `starforge.format` is `json` and `message` is not a JSON object. |
| `malformed` | A format parser ran and could not parse the row (CEF header not complete, firewall line with no address). |
| `unsupported` | `starforge.format` is set to a format that has no parser. |
| `unsupported` | The format has a parser, but the source is not trusted for it (a CEF or firewall line from a sender that is not the UniFi gateway). |
| `unsupported` | A parser read a level from the line header (Forgejo letter, Vector word, klog letter) and the level has no known value, for example `[Z]`. `severity_number` is `0`, and `severity_text` and `log.level` keep the value. |
| `ok` | All other rows. A line with no header level (plain text) is a legitimate event: it is `ok` with `severity_number` `0`. |

A level from an application field (`level`, `severity`) with an unknown value
does not change the status. The row keeps the status of its parser, and
`severity_number` is `0`. Use `has_severity="false"` in
`log_field_coverage_events_total` to find these rows. The status measures the
parser. The coverage labels measure which fields the row has. A row can be
`ok` and have `has_severity="false"`.

## HTTP, network and application fields

These names are fixed by decision 3. A format parser (#1388-#1397) sets them.
The shared VRL does not set them.

| Field | Use |
|---|---|
| `http.request.method` | HTTP method. |
| `http.response.status_code` | HTTP status code. |
| `url.path` | URL path. |
| `url.query` | Query string of the URL, without the `?`. |
| `http.response.body.size` | Size of the response body in bytes. |
| `network.protocol.version` | HTTP version of the request, for example `2.0`. |
| `url.domain` | Request host, for example the envoy `:authority`. |
| `client.address` | Client IP of an HTTP request or of a DNS query. |
| `server.address` | Server host of an application. For example the authentik HTTP `host`. |
| `source.address` | Source IP of a network event (firewall, SSH). |
| `destination.address` | Destination IP of a network event. |
| `source.port` | Source port of a network event. |
| `destination.port` | Destination port of a network event. |
| `network.transport` | Protocol, for example `tcp`, `udp`. |
| `user_agent.original` | User agent. |
| `log.iostream` | `stdout` or `stderr` of a container. For a Docker container row from the journal it comes from `PRIORITY` (3 `stderr`, 6 `stdout`). |
| `starforge.duration` | Duration of a request or an event, in seconds. |
| `action` | Firewall or DNS filter decision: `allowed` or `blocked`. It does not come from the severity. |
| `dns.question.name` | Name in a DNS query. |
| `starforge.dns.*` | Other fields of a DNS query. See "AdGuard Home query log". |
| `starforge.firewall.rule` | Firewall rule tag, for example `CUSTOM2_WAN-A-10000`. |
| `starforge.firewall.rule_description` | Rule description (`DESCR=`). |
| `starforge.in_interface`, `starforge.out_interface` | Interfaces of a firewall event (`IN=`, `OUT=`). |
| `starforge.ip_length` | IP packet length (first `LEN=`). |

## Docker container lines (#1392)

The Vector agent on each Docker host sets `starforge.format` to `docker` on
the rows of the `docker_logs` source. The shared VRL reads `message` and sets
fields by the shape of the line. `message` and `log.record.original` stay
unchanged.

| Line | Source | Fields |
|---|---|---|
| JSON with `DownstreamStatus` | Traefik access log | `http.response.status_code`, `http.request.method`, `url.path`, `url.domain`, `client.address`, `starforge.duration` (seconds), `log.level` |
| JSON with `statusCode` | Zot | HTTP fields, `client.address` (port removed), `user_agent.original`, `log.level` |
| Other JSON object | Doco-CD | `log.level` |
| `time=... level=... source=file.go:1 msg=...` | Node Exporter, Go slog | `log.level`, `log.origin.file.name`, `log.origin.file.line` |
| `YYYY/MM/DD hh:mm:ss file.go:1:func() [I] text` | Forgejo | `log.level` (letter), `log.origin.file.name`, `log.origin.file.line` |
| `<RFC 3339>  INFO target: text` | Vector | `log.level` |
| Other text | | No new field. Status `ok`. |

`severity_text` and `severity_number` come from `log.level` (section c). A
line that starts with `{` and is not a JSON object, or a line that has the
logfmt prefix and does not parse, gets `starforge.parse_status` = `malformed`.


### Docker `service.name` (#1396)

The agent sets `service` from the Compose labels
`com.docker.compose.project` and `com.docker.compose.service`:
`<project>/<service>`, or the service name alone if both are equal. A
replaced container (`doco-cd-app-3`, then `doco-cd-app-4`) keeps one
`service.name`: `doco-cd/app`. A container outside Compose, or with only one
of the two labels, gets its container name. `container_name`, `container_id`
and the labels stay in the row. The tests are in `docker/vector-tests.yaml`.

## Conflict rule

An application field that has an infrastructure name moves to its OTel name.

| Case | Result |
|---|---|
| Pod event with an existing `host` (for example authentik HTTP `host` = `authentik.codewalker.dev`) | `host` moves to `server.address`. |
| Envoy `:authority` | The shared VRL moves it to `url.domain`. |
| Pod event | `host.name` and `k8s.node.name` come from `kubernetes.pod_node_name`. |
| Pod JSON line with a pipeline or schema key (for example `service.name`, `file`) | The key moves to `app.<key>`. See "Pod logs (Vector DaemonSet)". |
| Non-pod event with `host` | `host` moves to `host.name`. |

If the target field exists already, the shared VRL does not overwrite it. It
keeps the source field. The value in `log.record.original` is always complete.

## Severity mapping

The shared VRL sets `severity_number`. `severity_text` keeps the source value.

| Format | Source field | Value | `severity_number` |
|---|---|---|---|
| journald, syslog | `PRIORITY` (0-7) | 0 emerg | 24 |
| | | 1 alert | 23 |
| | | 2 crit | 22 |
| | | 3 err | 17 |
| | | 4 warning | 13 |
| | | 5 notice | 10 |
| | | 6 info | 9 |
| | | 7 debug | 5 |
| pino, bunyan | `level` (number or digit string) | 10 trace | 1 |
| | | 20 debug | 5 |
| | | 30 info | 9 |
| | | 40 warn | 13 |
| | | 50 error | 17 |
| | | 60 fatal | 21 |
| text | `level`, `severity`, `lvl`, `log.level` (not case sensitive) | trace | 1 |
| | | debug | 5 |
| | | info, information, informational | 9 |
| | | notice | 10 |
| | | warn, warning | 13 |
| | | err, error | 17 |
| | | fatal | 21 |
| | | crit, critical | 22 |
| | | alert | 23 |
| | | emerg, emergency, panic | 24 |
| klog | letter `D` `I` `W` `E` `F` | D | 5 |
| | | I | 9 |
| | | W | 13 |
| | | E | 17 |
| | | F | 21 |
| CEF | `cef_severity` (0-10), only if the row has no other severity field | 0-3 | 9 |
| | | 4-6 | 13 |
| | | 7-8 | 17 |
| | | 9-10 | 21 |
| any | other value, for example number 35 or `loud` | | 0 |
| any | no severity field | | 0 (`severity_text` is not set) |

The first present source field wins, in this order: `level`, `severity`,
`PRIORITY`, `lvl`, `log.level`. The source field stays in the row.
`PRIORITY` is read as a number from 0 to 7. A pino number must be exact.

A journald row from a Vector agent (leia, deflector, the HAOS add-on) has
`PRIORITY` and no `level`. The `agents` transform of log-ingest sets `level`
from `PRIORITY` (0 `emerg` ... 7 `debug`), the same names as the hyperdrive
journal. It does this only if the row has no application severity field. A
missing or invalid `PRIORITY` sets no `level`. `PRIORITY` stays in the row.

A journald message can start with a trusted application header. The only
header today is the Frigate one: `<date time>  [<date time>] <logger>  <LEVEL> :`,
where `LEVEL` is `DEBUG`, `INFO`, `WARNING`, `ERROR` or `CRITICAL`. For such a
message the `agents` transform sets no `level`, and section c uses the header
level before `PRIORITY`. The order for a journald row is:

1. `level` or `severity` (an explicit structured value).
2. The header level, if the row has no `lvl` and no `log.level`.
   `severity_text` is the header word. `ERROR` gives 17, `INFO` gives 9.
3. `PRIORITY` (0-7).
4. `lvl`, `log.level`.

Text with a level word at any other place (for example `clip ERROR not found`)
is not a header. That row uses `PRIORITY`. `message`, `PRIORITY`, the original
copy and the receipt time do not change. The header regex is in two files:
`log-ingest` `vector.yaml` (`agents`) and `normalize.vrl` (section c). Keep
both the same.

### Docker container rows from the journal

The Docker `journald` log driver writes one journal entry for each container
line. The entry has `CONTAINER_NAME`. The driver sets `PRIORITY` from the
stream: 3 for stderr and 6 for stdout. Thus `PRIORITY` of such a row is the
stream. It is not a severity. hyperdrive and the HAOS add-on send such rows.

For a row with the source `journald` and `CONTAINER_NAME`:

- `log.iostream` is `stderr` for `PRIORITY` 3 and `stdout` for `PRIORITY` 6.
  `PRIORITY` stays in the row.
- The callers (`journal_all` of hyperdrive-journal, `agents` of log-ingest) set
  no `level` from `PRIORITY`.
- The severity comes from the line. Section b2 reads the shapes of the Docker
  container lines (JSON `level`, logfmt `level=`, Forgejo, Vector) and the
  headers below. A level word at any other place in the text is not read.
- A line with no level has `severity_number` 0 and no `severity_text`. This is
  also true for a line on stderr.

| Header | Source | Level |
|---|---|---|
| `YYYY-MM-DD hh:mm:ss[.fraction][zone] LEVEL ` | Home Assistant, Supervisor, ESPHome, Matter server | the word |
| `[hh:mm:ss] LEVEL: ` | bashio (start scripts of the HAOS apps) | the word |
| `[logger] LEVEL YYYY/MM/DD ` | evcc | the word |
| `YYYY/MM/DD hh:mm:ss [level] pid#tid: ` | nginx error log | the word |
| `[L] ` | OpenThread border router | `C` 22, `W` 13, `N` 10, `I` 9, `D` 5 |
| `LEVEL:logger:` | Python `logging.basicConfig` default (Whisper app) | the word |

ANSI color sequences are removed from a temporary copy before the header is
read. `message` keeps the original bytes.

A traffic row of hyperdrive-journal (`ufw`, `firewall-bouncer`, `ssh`) is not a
container row. `classify` sets `level` to the name of `PRIORITY` for it. A
`caddy-site` row is a container row: its level is the `level` of the JSON line.

The klog block of the shared VRL (#1394) sets `log.level` to the letter. Section
c then maps it. The pod pipeline sets `starforge.format` = `klog` for a line
with a klog header.

### Pod format precedence

The pod pipeline gives each line one format. It checks in this order:

1. JSON object. The application fields (`level`, `severity`, `lvl`) win.
2. klog header. The letter gives `log.level`.
3. logfmt line that starts with `key=` and has a standalone `level=` key. The
   value gives `log.level`. A level word in a quoted `msg` is not read.
4. ANSI text. The line starts with an ANSI color sequence (kguardian broker).
   The shared VRL removes the sequences from a temporary copy and reads the
   level word that follows the time at the start of the copy. The time is
   RFC 3339 or `YYYY-MM-DD HH:MM:SS` with no zone (kguardian controller). The
   parser does not assign a zone and does not change the event time. `message` and
   `log.record.original` keep the original bytes with the sequences.
5. Python text. The line starts with `LEVEL:logger:`, the default format of
   Python `logging.basicConfig` (webtop, wyoming-openai). `LEVEL` is `DEBUG`,
   `INFO`, `WARNING`, `ERROR` or `CRITICAL` in upper case. `logger` starts with
   a letter or `_` and has no space. The format is `python-text`. The word
   gives `log.level`. A line such as `ERROR: text` has no logger, so it gets no
   format and no severity. The header regex is in two files: `pod-logs`
   `vector.yaml` (`pod`) and `normalize.vrl` (sections b2 and b6). Keep them
   the same.

A parser sets `log.level` only if the row has none. Section c then reads the
first present field of `level`, `severity`, `PRIORITY`, `lvl`, `log.level`.
A level word in the message text is never read. A line with no header level
has `severity_number` 0 and no `severity_text`. A level that the map does not
know (for example `LOUD` or number 35) also gives `severity_number` 0, and
`severity_text` keeps the value. Such a row is not dropped.

1Password Connect (`connect-api`, `connect-sync`) writes a number in `level`:
1 error, 2 warning, 3 info. These numbers differ from pino and syslog. The
shared VRL reads them only if `kubernetes.container_image` starts with
`ghcr.io/1password/connect-`. The number stays in `level` and `severity_text`.
Other numbers give `severity_number` 0.

## klog fields

The klog header is `Lmmdd hh:mm:ss.uuuuuu threadid file:line] text`. The
format parser sets these fields. `message` and `timestamp` stay as received.
The klog time has no year and no time zone, so it is not the event time.

| Field | Value |
|---|---|
| `log.level` | Letter `I`, `W`, `E` or `F`. |
| `log.origin.file.name`, `log.origin.file.line` | Source file and line of the header. |
| `klog.thread_id` | Thread ID of the header. |
| `klog.message` | Text without the header. For a structured line: the text in the quotes. |
| `klog.kv.<key>` | One field for each `key=value` pair after the quoted text. |

## Old name to new name

"Card" means the card that moves the field. Cards of #1387 rename the three
identity fields. The format parsers of #1388-#1397 rename the others.

| Old name | New name | Moved by |
|---|---|---|
| `host` | `host.name` (pods: `server.address`, and `host.name` = node) | shared VRL |
| `source` | `starforge.source` | shared VRL |
| `service` | `service.name` | shared VRL |
| `level` | `severity_text` and `severity_number`. `level` stays. | shared VRL |
| `severity`, `PRIORITY`, `lvl`, `log.level` | same as `level` | shared VRL |
| `entry` | `event.name` | format parser |
| `src_ip` | `source.address` (network events) or `client.address` (HTTP requests) | format parser |
| `http_status` | `http.response.status_code` | format parser |
| `http_method` | `http.request.method` | format parser |
| `http_host` | `server.address` | format parser |
| `http_uri` | `url.path` | format parser |
| `dst_port` | `destination.port` | format parser |
| `proto` | `network.transport` | format parser |
| `parse_error` | stays. It gives `starforge.parse_status` = `malformed`. | shared VRL |
| `message` | stays (`_msg`) | none |
| `timestamp` | stays (`_time`) | none |
| `log.original` (old plan) | `log.record.original` | shared VRL |

Fields that are not in this table keep their name until a parser card names
them.

## Pod logs (Vector DaemonSet)

The app `observability/pod-logs` runs Vector `kubernetes_logs` on each node.
It replaces vlagent. Vector names the metadata fields. The config maps them
to the names that the dashboards use. All `kubernetes.*` names stay.

| Vector field | Row field |
|---|---|
| `message` (raw line) | `message`, or the fields of the line if it is a JSON object |
| `stream` | `log.iostream` |
| `kubernetes.pod_namespace` | `kubernetes.pod_namespace` (stream field) |
| `kubernetes.pod_name` | `kubernetes.pod_name` (stream field) |
| `kubernetes.container_name` | `kubernetes.container_name` (stream field), and `service.name` if the line has none |
| `kubernetes.pod_node_name` | `kubernetes.pod_node_name`, `host.name` and `k8s.node.name` |
| `kubernetes.pod_labels.*` | `kubernetes.pod_labels.*` |
| `kubernetes.pod_ip`, `kubernetes.container_image`, `kubernetes.container_id` | same name |
| `file`, `source_type`, `timestamp` | same name |

A JSON key of the application moves to `app.<key>`, with the value unchanged,
in these cases:

- The event has the key already (`kubernetes`, `file`, `stream`, `timestamp`,
  `source_type`, `log.record.original`). The Vector value keeps its name.
- The key starts with a schema name: `log.record.`, `host.`, `service.`,
  `severity_`, `starforge.`, `k8s.` or `kubernetes`. Thus an application
  cannot set `service.name`, `severity_number` or the receipt time, and a
  dotted key such as `kubernetes.pod_name` cannot collide with the metadata.

The key `message` is the exception: it is the log text of the line.
`log.record.original` holds the raw line and the fields that Vector received.

### Access log lines with no text key (#1548)

A JSON line with none of the text keys `message`, `msg`, `log`, `event` and
`log_message` gives VictoriaLogs no `_msg`. The row then shows the text
`missing _msg field`. For two known access logs, the `pod` transform sets
`message` to a short text from the request fields. All request fields stay.

| Container | `message` |
|---|---|
| `envoy` (Envoy Gateway proxy, a row with `method` and `response_code`) | `<method> <:authority><x-envoy-origin-path> <response_code>` |
| image `ghcr.io/mendhak/http-https-echo` | `<method> <hostname><path>` |

The text has only the values that are in the row. An absent or null value is
not in the text, and no placeholder takes its position. A row with no value
gets no `message`.

A Rust `tracing` JSON line (for example `towonel-agent`) has the text in
`fields.message` and none of the text keys. For such a line, the `pod`
transform sets `message` to a copy of `fields.message`. An empty
`fields.message` gives no `message`.

A pod line or journald entry with an empty text (`message` = `""`) also shows
`missing _msg field`. That is correct, because the source wrote no text.

### CloudNativePG record rows (#1548)

The CloudNativePG instance manager writes each PostgreSQL and PgBouncer line
as one JSON object with `msg` = `record`. The text and the level are in the
object `record`. The outer `level` is the level of the manager, and it is
`info`. The shared VRL (section b7) reads the record:

| `logger` | `message` | Severity |
|---|---|---|
| `postgres` | `record.message` | `record.error_severity` |
| `pgbouncer-manager` | `record.msg` | `record.level` |

`message` is set only if the row has no `message` or an empty `message`. The
severity comes from the record only if the outer `level` is `info`. The map is
`DEBUG`-`DEBUG5` 5, `NOISE` 1, `LOG` and `INFO` 9, `NOTICE` 10, `WARNING` 13,
`ERROR` 17, `FATAL` 21, `PANIC` 24. A record level that is not in the map
gives no record severity, and section c uses the outer `level`. `msg`,
`level` and `record` stay as received.

## UniFi gateway (#1388)

The UniFi gateway sends three kinds of lines to `log-ingest`. The sender IP
gives the trust. The payload gives the format. These are two separate checks.

| Line | `starforge.source` | `starforge.format` | Parser |
|---|---|---|---|
| CEF event (`CEF:0\|Ubiquiti\|UniFi Network\|...`) | `unifi-cef` | `cef` | shared VRL |
| Firewall line (`[<chain>-<letter>-<n>] ... SRC= DST=`) | `unifi` | `unifi-firewall` | shared VRL |
| Other gateway syslog line | `unifi` | not set | none |

1. `log-ingest` sets `starforge.format` from the payload, for each sender.
   The marker (the CEF header or the rule tag) must be at the start of the
   line, directly after the syslog header. A marker later in the text does
   not set a format, because that text can come from a network client.
2. `log-ingest` sets `host` = `unifi` and a UniFi source only for a sender in
   `unifi_senders`.
3. The shared VRL parses a format only for a UniFi source. A CEF or firewall
   line from a different sender keeps `starforge.source` = `syslog` and its
   own host. It gets `starforge.parse_status` = `unsupported` and no parsed
   fields.

CEF row: the header gives `cef_vendor`, `cef_product`, `cef_device_version`,
`cef_signature`, `cef_name` and `cef_severity`. Each extension key gives
`cef_ext_<key>`. `service.name` is the CEF product. `cef_severity` stays as
received. It gives `severity_text` and `severity_number` only if the row has
no syslog priority.

Firewall row: each field comes from the first match of its key. A key that is
absent gives no field.

| Key in the line | Field |
|---|---|
| `[CUSTOM2_WAN-A-10000]` | `starforge.firewall.rule`. The letter gives `action`: `A` = `allowed`, `D` or `R` = `blocked`. A different letter gives no `action`. |
| `DESCR="..."` | `starforge.firewall.rule_description` |
| `IN=`, `OUT=` | `starforge.in_interface`, `starforge.out_interface` |
| `SRC=`, `DST=` | `source.address`, `destination.address` |
| `SPT=`, `DPT=` | `source.port`, `destination.port` (integer) |
| `PROTO=` | `network.transport` (lower case) |
| first `LEN=` | `starforge.ip_length` (integer) |

The severity of a firewall row is the syslog priority. The gateway sends
`notice` for an allowed and for a blocked packet. Use `action` for the
decision.

## UniFi switch line with no time (#1389)

The UniFi Flex Mini switches send syslog lines with no time:
`<pri>name mac,MODEL-version: TAG: text`. `parse_syslog` rejects such a line.
`log-ingest` then reads two parts, each separately. Each part adds fields
only. `message` and `log.record.original` stay the full line.

| Part of the line | Field |
|---|---|
| `<pri>` (0-191) | `syslog_priority` (integer), `level` (the severity name) and `syslog_facility` |
| `name` | `syslog_hostname` |
| `mac` (12 hexadecimal digits) | `starforge.device.mac`, with the letter case as received |
| `MODEL` | `starforge.device.model` |
| `version` | `starforge.device.firmware` |
| `TAG` | `service.name` |
| `text` | `syslog_msg` |

The priority is read from each line that `parse_syslog` rejects, also when
the line has no device header. A priority above 191 gives no field. The
device header counts only at the start of the line.

The name in the line is not proof of the device identity. `host.name` comes
from the sender IP: the `ips` map in `log-ingest` gives the name of a known
switch. A sender that is not in the map keeps its IP as `host.name`. Add a
new switch to the map.

### UniFi device header with a time (#1548)

UniFi access points and some switches send the same device header in a line
with a time: `<pri>Mmm dd hh:mm:ss name mac,MODEL-version: TAG: text`.
`parse_syslog` accepts such a line and reads `mac,MODEL-version` as the app
name. If the app name has this form, `log-ingest` sets
`starforge.device.mac`, `starforge.device.model` and
`starforge.device.firmware`. `service.name` is the process name at the start
of `syslog_msg` (for example `mcad`). With no process name it is `unknown`.
`syslog_msg` stays as received.

The model can have a hyphen (`USW-Flex`, `UAP-AC-LR`, `USW-24-PoE`), also in
the parser for a line with no time.

Some switches (USW-Flex, firmware 8.0.8) send the name in quote characters,
for example `"utilsw01"`. `log-ingest` removes one pair of surrounding quote
characters before the name goes to `host.name`. `syslog_hostname` keeps the
value as received.

### Row time

The row time of a syslog row is the receipt time, and
`starforge.time_source` is `receipt`. The one exception is the TrueNAS nginx
access log.

## Talos rows (#1548)

Talos sends the kernel log on two paths. Each kernel line is thus stored two
times. This is a known and accepted state (#1548).

| Path | `starforge.source` | Severity |
|---|---|---|
| `machine.logging.destinations`, port 6050, `talos-service=kernel` | `talos` | the level in the header `kern: <level>: [<time>]:` of the text, with `err` as `error` and `warning` as `warn`, the same names as the `talos-kernel` copy. A line with no such header keeps `talos-level`, which is `info`. |
| `KmsgLogConfig`, port 6051 | `talos-kernel` | `talos-level` |

To count kernel lines, use one source only, for example
`service.name:=kernel starforge.source:=talos-kernel`.

A Talos `syslogd` row has the text in `content` and an empty `msg`. Then
`message` is `content`. `msg` and `content` stay.

## TrueNAS nginx access log (#1390)

The syslog-ng of TrueNAS (holocron) reads `/var/log/nginx/access.log` and
sends each line as one RFC 5424 message. The file has the nginx `combined`
format. syslog-ng makes the first token of the line, the client IP, the
syslog app name:

`<13>1 <envelope time> holocron <client IP> - - [meta sequenceId="n"] - - [<request time>] "GET / HTTP/2.0" 302 138 "<referer>" "<user agent>"`

Thus the app name is not a service. `log-ingest` finds such a line with three
conditions: the sender is in `access_senders` (172.16.20.2), the app name is
an IP address, and the text starts with `ident user [time] "`. It then sets:

| Field | Value |
|---|---|
| `service.name` | `nginx` |
| `client.address` | The app name, unchanged |
| `starforge.format` | `nginx-access` |

The shared VRL parses the format `nginx-access`:

| Part of the line | Field |
|---|---|
| `"METHOD target HTTP/version"` | `http.request.method`, `url.path`, `url.query`, `network.protocol.version` |
| status | `http.response.status_code` (integer) |
| size | `http.response.body.size` (integer). No field for `-`. |
| user agent | `user_agent.original`. No field for `-`. |
| `[time]` | `timestamp` (the row time) |

`message`, `log.record.original` and `syslog_msg` stay as received. A request
that is not valid HTTP gives no method and no path. A line of a different
sender, or a line with a different text, gets no format and keeps its app
name as `service.name`.

A row has three times:

| Time | Field | Origin |
|---|---|---|
| Application time | `timestamp` (`_time`) | `[27/Aug/2026:11:21:04 +0200]` in the line, with its time zone |
| Envelope time | `syslog_timestamp` | The syslog header |
| Receipt time | `starforge.receipt_time` | The clock of the receiver |

If the application time is valid, `starforge.time_source` is `event`. If it
is not valid, the row keeps the receipt time as row time,
`starforge.time_source` stays `receipt` and `starforge.parse_status` is
`malformed`. The row is not dropped.

Retention: VictoriaLogs rejects a row with a row time older than the
retention period (14 days). When TrueNAS sends its access log file again from
the start, the old lines are rejected. The alert `LogRowsTooOld` then fires.
This is the same rule as for the AdGuard Home query log.

## AdGuard Home query log

AdGuard Home on deflector does not write the DNS queries to its container
log. It appends one JSON object for each query to the file
`data/querylog.json` in its work volume. The Vector agent on deflector reads
that file with a `file` source and sets these fields:

| Field | Value |
|---|---|
| `host.name` | `deflector` |
| `starforge.source` | `file` |
| `service.name` | `adguard` |
| `starforge.format` | `adguard-querylog` |

`message` is the full record, as AdGuard wrote it. The shared VRL adds the
fields below. A key that is absent gives no field. The key names are those of
AdGuard Home v1.0.2 (`internal/querylog/entry.go`).

| Key in the record | Field |
|---|---|
| `T` | `timestamp` (the time of the query) |
| `QH` | `dns.question.name` |
| `QT`, `QC` | `starforge.dns.question.type`, `starforge.dns.question.class` |
| `IP` | `client.address` |
| `CID` | `starforge.dns.client_id` |
| `CP` | `starforge.dns.client_protocol`. Empty for plain DNS. Other values: `doh`, `dot`, `doq`, `dnscrypt`. |
| `ECS` | `starforge.dns.ecs` |
| `Upstream` | `starforge.dns.upstream`. Absent for a blocked query. |
| `Cached` | `starforge.dns.cached`. AdGuard writes the key only when it is `true`. |
| `AD` | `starforge.dns.authenticated_data`. AdGuard writes the key only when it is `true`. |
| `Elapsed` (nanoseconds) | `starforge.duration` (seconds) |
| `Result.IsFiltered` | `action`: `true` = `blocked`, all other records = `allowed` |
| `Result.Reason` | `starforge.dns.filter_reason` (number). AdGuard does not write `0`. |
| `Result.ServiceName` | `starforge.dns.blocked_service` |
| `Result.Rules[0].Text` | `starforge.dns.filter_rule` |
| `Result.Rules[0].FilterListID` | `starforge.dns.filter_list_id` |
| `Answer` (DNS response, base64) | `starforge.dns.response_code`: `NOERROR`, `FORMERR`, `SERVFAIL`, `NXDOMAIN`, `NOTIMP`, `REFUSED`, or the number |

`starforge.dns.filter_reason` values: 1 allow list, 2 error, 3 block list,
4 safe browsing, 5 parental, 6 invalid, 7 safe search, 8 blocked service,
9 rewrite, 10 rewrite from the hosts file, 11 rewrite rule.

The row has no severity (`severity_number` = 0). The answer records are not
decoded. They stay in `message` (`Answer`).

A record with no valid `T` or no `QH`, and a line that is not a JSON object,
gets `starforge.parse_status` = `malformed`. The row stays, with the time of
the read.

Notes about the file:

- AdGuard writes the records in batches of `querylog.size_memory` queries.
  The value on deflector is 100, so a row arrives about 30 seconds after its
  `timestamp`. The setting is in `AdGuardHome.yaml` in the volume
  `01-adguard_adguard_conf`, not in this repository.
- The agent starts at the end of the file when it has no saved read position.
  After a restart it continues from the saved position.
- AdGuard renames the file to `querylog.json.1` when the oldest record is
  older than `querylog.interval`. The agent reads the new file from its start.

## Parser and coverage metrics (#1395)

`log-ingest`, `hyperdrive-journal` and `pod-logs` export two counters on port
9598. They count each row once, after `normalize`. The label values come from a short
fixed list. No label has a message, an IP address or a request ID. A
transform makes the temporary fields `m_*` for the labels. No sink reads
them, so the stored rows do not have them.

| Metric | Labels |
|---|---|
| `log_parse_events_total` | `source`, `format` (`none` if the row has no format), `status` (`ok`, `unsupported`, `malformed`) |
| `log_field_coverage_events_total` | `source`, `has_host`, `has_service`, `has_event_time`, `has_severity` (each `true` or `false`) |

Rules for the values:

- `has_host` and `has_service` are `false` if the field is absent or `unknown`.
- `has_event_time` is `true` if `starforge.time_source` is `event`, and `false`
  if it is `receipt`. Talos rows set `event` or `receipt`. Syslog rows set
  `receipt`. A row with no `starforge.time_source` (agent and journal rows)
  gets `unknown`. The sender sets their time and gives no provenance.
- `has_severity` is `false` if `severity_number` is `0`.
- A syslog line with no format is `ok` if `parse_syslog` or the UniFi switch
  header read it. Other syslog text is `unsupported`. No row is dropped.
- `pod-logs` uses the labels above. Each of the three pods (one on each node)
  counts its own rows. Pod rows have no `starforge.time_source`, so
  `has_event_time` is `unknown`. Sum over the pods to get the cluster total.
- `hyperdrive-journal` adds the label `route` to both counters. `traffic` is
  the output of `normalize_traffic` (Caddy site rows and the envoy-external
  summary rows). `journal` is the output of `normalize_journal`. A row takes
  one of the two routes, so it is counted once. An envoy-external row is one
  summary of many requests. It keeps `source="victorialogs"` and counts as one
  row. The request count is in `hyperdrive_inbound_total`.
- `log-ingest` has no `route` label. The queries below work on all three jobs.
  Add `route` to a `sum by` only for `hyperdrive-journal`.

A series that has not been counted is absent. An absent series is not a
measured zero. Use `or vector(0)` only with a check that the target is up.

Queries (Prometheus):

```promql
sum by (source,format,status) (increase(log_parse_events_total[1h]))
```

```promql
sum by (source) (increase(log_field_coverage_events_total{has_severity="false"}[1h]))
  / sum by (source) (increase(log_field_coverage_events_total[1h]))
```

Rows per job and route. Compare this with the stored rows for the same
interval:

```promql
sum by (job,route) (increase(log_parse_events_total[1h]))
```

A job without a `route` label (`pod-logs`, `log-ingest`) gives an empty
`route`. The exporter keeps an idle series for one hour in `pod-logs`
(`flush_period_secs: 3600`). A series that is older than that is absent, not
zero.

Parser failures and delivery loss are separate counters. Compare them for the
same interval:

| Cause | Query |
|---|---|
| Parser outcome | `log_parse_events_total{status!="ok"}` |
| Vector discards | `vector_component_discarded_events_total{job=~"log-ingest|hyperdrive-journal"}` |
| Sink delivery | `vector_component_sent_events_total{component_id=~"victoria_logs.*"}` |
| Retention rejection | `vl_rows_dropped_total{reason="too_small_timestamp"}` |

## Use in an app

1. Add `../../../../components/log-schema` to `components:` in the app
   kustomization. The path depends on the app depth.
2. Mount the ConfigMap `log-schema-vrl` and load the file in the transform:

   ```yaml
   normalize:
     type: remap
     inputs: [<last transform>]
     file: /etc/log-schema/normalize.vrl
     drop_on_error: false
     drop_on_abort: false
   ```

3. A caller that has a raw line sets `log.record.original` before the shared
   VRL runs.

## Tests

Run these commands in this directory with a Vector binary of the same version
as the image:

```sh
vector validate --no-environment test-pipeline.yaml
vector test test-pipeline.yaml vector-tests.yaml
```

`vector test` loads one config. `test-pipeline.yaml` loads `normalize.vrl`
with `file:`, as each app does. One test file then covers all apps.

## Line size

The VictoriaLogs `-insert.maxLineSizeBytes` default is 262144 bytes (256 KiB).
The live value on `victoria-logs-server` is 262144 (flag not set). A row
that is larger than this limit is rejected by VictoriaLogs. `log.record.original`
makes each row about twice as large. A message of more than about 128 KiB
can therefore pass the limit. The shared VRL does not cut a value.
