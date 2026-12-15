# Log schema

This document defines the field names of each log row in VictoriaLogs. It is
part of issue #1387. The component `kubernetes/components/log-schema` holds one
shared VRL file, `normalize.vrl`. The pod DaemonSet, `log-ingest` and
`hyperdrive-journal` all use it.

## Rules

1. A pipeline can rename and move fields. It must never change or remove a
   value. It must never filter or drop an event to correct a field.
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
| `starforge.source` | Transport: `talos`, `talos-kernel`, `syslog`, `unifi-cef`, `journald`, `docker`, `kmsg` ... | caller sets `source`; shared VRL moves it |
| `service.name` | Service, unit, container or app name. | caller sets `service`; shared VRL moves it |
| `starforge.format` | Format of `message` (`json`, `cef`, `klog` ...). Optional. | caller or a format parser (#1388-#1397) |
| `event.name` | Event class (old `entry`). | format parser, or caller |
| `message` | Log text. It is the `_msg` field. It can be absent (for example an envoy row). | source |
| `timestamp` | Event time. It is the `_time` field. | source or caller |
| `starforge.receipt_time` | Time when Vector received the entry. | shared VRL (`now()`), unless the caller set it |
| `severity_text` | First present value of `level`, `severity`, `PRIORITY`, `lvl`, `log.level`, as received. | shared VRL |
| `severity_number` | OTel number 1-24. `0` if the value is not recognized or absent. | shared VRL |
| `starforge.parse_status` | `ok`, `unsupported` or `malformed`. No row is dropped. | shared VRL; a format parser can overwrite it |
| `log.record.original` | Full received entry as one JSON string. | caller (raw line), or shared VRL (`encode_json(.)`) |

`severity_number:>=17` selects errors in all sources.

### Parse status

| Value | When |
|---|---|
| `malformed` | The caller set `parse_error`, or `starforge.format` is `json` and `message` is not a JSON object. |
| `unsupported` | `starforge.format` is set to a format that has no parser. |
| `ok` | All other rows. |

## HTTP, network and application fields

These names are fixed by decision 3. A format parser (#1388-#1397) sets them.
The shared VRL does not set them.

| Field | Use |
|---|---|
| `http.request.method` | HTTP method. |
| `http.response.status_code` | HTTP status code. |
| `url.path` | URL path. |
| `url.domain` | Request host, for example the envoy `:authority`. |
| `client.address` | Client IP of an HTTP request. |
| `server.address` | Server host of an application. For example the authentik HTTP `host`. |
| `source.address` | Source IP of a network event (firewall, SSH). |
| `destination.port` | Destination port of a network event. |
| `network.transport` | Protocol, for example `tcp`, `udp`. |
| `user_agent.original` | User agent. |
| `log.iostream` | `stdout` or `stderr` of a container. |
| `starforge.duration` | Duration of a request or an event. |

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
| any | other value, for example number 35 or `loud` | | 0 |
| any | no severity field | | 0 (`severity_text` is not set) |

The first present source field wins, in this order: `level`, `severity`,
`PRIORITY`, `lvl`, `log.level`. The source field stays in the row.
`PRIORITY` is read as a number from 0 to 7. A pino number must be exact.

The klog parser (#1388-#1397) must set `level` to the letter. The shared VRL
then maps it.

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
