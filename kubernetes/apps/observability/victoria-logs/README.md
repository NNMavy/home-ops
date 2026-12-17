# VictoriaLogs

VictoriaLogs keeps log rows for 14 days (`server.retentionPeriod` in `app/helmrelease.yaml`). It rejects a row when its event time (`_time`) is too old. The counter `vl_rows_dropped_total{reason="too_small_timestamp"}` counts these rows. The alert `LogRowsTooOld` (`kube-prometheus-stack/app/prometheusrules/logs.yaml`) fires when the counter increases.

## Large log records

`server.extraArgs.insert.maxLineSizeBytes` sets the VictoriaLogs input line limit to 1,048,576 bytes (1 MiB). The default is 262,144 bytes. For `/insert/jsonline` in VictoriaLogs `v1.56.0`, the limit includes the final newline. Thus, the encoded JSON can use at most 1,048,575 bytes.

Measure the full JSON line after Vector adds fields and `log.record.original`. Measure it before gzip compression. Do not truncate `message` or remove original fields to fit the limit.

Vector `0.64.0` has a 32 KiB limit for each physical CRI line, before it joins partial lines. The pod configuration has no separate size limit for the joined record. The `_partial` field can be true even for a complete record. An oversized physical CRI line can be lost before it reaches VictoriaLogs.

VictoriaLogs has a separate 2 MiB limit on the estimated size of a stored row. A rejection at that limit can log a warning without an increase in either loss counter. Do not raise the input limit toward the storage limit. Larger input lines also use more memory when the server processes multiple requests at the same time.

### Check for loss and confirm recovery

1. Run this query in Grafana Explore with the `prometheus` data source. `LogRowsTooLarge` fires when the result is positive. `vl_rows_dropped_total` does not count these skips. An HTTP 200 response does not prove that the server stored the line.

   ```promql
   sum(increase(vl_too_long_lines_skipped_total[15m])) > 0
   ```

2. Set the time range to the alert interval in the `victoria-logs` data source. Run this query to count warnings without display of record content.

   ```logsql
   kubernetes.container_name:vlsingle "maxLineSizeBytes" | stats by (_time:15m) count() warnings
   ```

3. Check for `--insert.maxLineSizeBytes=1048576` in the `vlsingle` container arguments. Identify the input route and, if possible, the source from the warnings. Do not share warning excerpts that contain log payloads.
4. Check the VictoriaLogs metrics target and the pod-logs DaemonSet before you treat an empty alert result as recovery. Confirm that there are no new skips or matching warnings. The alert clears when the last increase leaves the 15-minute window. Verify that new rows from the affected source reach storage. Check a representative large row if one is available.
5. The alert can clear without recovery of the lost rows. Check whether the original records are still available at the source. If a replay is necessary, preserve the original timestamps and check the retention cutoff. Avoid a replay of records that VictoriaLogs already stored.

## How the cutoff works

This section is verified against the source of VictoriaLogs `v1.56.0`, the version that runs in the `vlsingle` container. The file is `lib/logstorage/storage.go`, function `MustAddRows`. Flag `-maxBackfillAge` is not set, so it has its default value `0`, and `MustOpenStorage` then sets it to the retention.

| Check | Rule (UTC) | Warning text |
| --- | --- | --- |
| Retention day | `ts / 1 day < (now - retention) / 1 day`, with whole-day integer division on the Unix time. A row is rejected when its UTC day is before the UTC day of `now - 14d`. | `... must be bigger than <00:00 UTC of that day> according to the configured -retentionPeriod=14d` |
| Backfill age | `ts < now - maxBackfillAge`. With the default, this is `ts < now - 14d`. | `... according to the configured -maxBackfillAge=...` |

Both checks increase the same counter. The two checks together give a cutoff of exactly `now - 14d`, a rolling time. The first check shows in the warning as a date at 00:00 UTC, for example `2026-12-01T00:00:00Z` on 15 December. The date in the warning is the first accepted day, not the exact cutoff. A row from earlier on that day (before `now - 14d`) is rejected by the second check.

A fast path skips both checks when all rows of a batch fall in the UTC day of the hot partition (`canAddAllRows`). A batch with an old row does not qualify for it when the hot partition is a recent day. The code then checks each row.

Rule: do not filter source data and do not change the retention to hide these rows (see `kubernetes/components/log-schema/README.md`).

## Expected rejections: old history that a source sends again

A source that restarts can send its old entries again. VictoriaLogs rejects the entries that are older than the cutoff. This is not a live data loss, because the entries were already out of retention.

| Source | Event that causes the burst | What the rows show |
| --- | --- | --- |
| `pod-logs` DaemonSet | A pod restart reads the old container logs again. | `starforge.source` is `kubernetes`. The event dates are old. |
| Talos nodes (`talos`, `talos-kernel`) | A reconnect or a restart sends the old service and kernel log again. | `starforge.source` is `talos` or `talos-kernel`. The event dates are old. |
| Docker host Vector agents (deflector, leia, holocron) | The first start of the agent imports the journal. | The event dates are old. |
| Vector add-on on HAOS | An add-on update or restart imports the journal. | The event dates are old. |

The audit of 14 to 15 December 2026 showed this behavior:

| Time (UTC, 15 December) | Rows rejected | Cause |
| --- | --- | --- |
| 09:00 to 11:00 | 445,000 (about) | The journal imports of deflector (about 09:25) and HAOS (about 10:26), from issue #1397. Sampled event dates are 6, 11 and 30 November. |
| 14:00 to 15:00 | 228,540 | The `pod-logs` pods restarted in the same window. The sampled rows come from the three Kubernetes nodes with event date 28 November. |
| 16:00 to 17:00 | 250 (about) | Sampled rows are Talos service and kernel entries of k8s-1 and k8s-2 with event date 28 November. The restart that caused them is not identified. |
| All other hours | 0 | Normal operation. |

The counter has no reset in 24 hours, so a counter reset does not cause the rise. Each burst stops after a few minutes. The warnings do not give the row count: the row count is the counter increase. At the time of the audit, VictoriaLogs also logged a warning for only some of the rejected rows.

## Check for a new data loss

New data loss means rows that VictoriaLogs rejects for a reason that is not an old restart burst. Run each query in Grafana Explore.

1. Other rejection reasons are never expected. Use the data source `prometheus`:

   ```promql
   sum by (reason) (increase(vl_rows_dropped_total{reason!="too_small_timestamp"}[1h])) > 0
   ```

   An empty result is normal.

2. Find each 15-minute window with old-row rejections. Use the data source `prometheus`. Show it as a time series for the last 24 hours:

   ```promql
   sum(increase(vl_rows_dropped_total{reason="too_small_timestamp"}[15m])) > 0
   ```

   Each window must match a restart or an import of a source (query 4 and the table above). A rejection that continues in many windows without a restart is not a burst. It can be a clock or timestamp error. Use query 3.

3. Find the source of the rows. Use the data source `victoria-logs`. Set a time range that includes the burst. Do not copy the embedded journal payload into an issue.

   ```logsql
   kubernetes.container_name:vlsingle "too small timestamp" | extract_regexp "too small timestamp=(?P<event_date>\\d{4}-\\d\\d-\\d\\d)T" | extract_regexp "\"host.name\":\"(?P<host>[^\"]+)\"" | extract_regexp "\"starforge.source\":\"(?P<source>[^\"]+)\"" | stats by (_time:1h, host, source, event_date) count() warnings | sort by (_time)
   ```

   - Event dates far in the past in one hour and a restart of the source: expected history.
   - The same host and source in many hours with no restart: the source clock or timestamp is wrong. Compare `starforge.receipt_time` with the event time in one row, and check the time on the host.

4. Check that the source restarted. Use the data source `prometheus`:

   ```promql
   increase(kube_pod_container_status_restarts_total{namespace="observability"}[30m]) > 0
   ```

## Capacity and Talos audit volume

The Talos `auditd` service is the largest log source. It started to send rows on 15 December 2026 at about 16:13 UTC. In the baseline window 18:32 to 18:48 UTC it sent 680,531 of 691,672 Talos service rows (98%). The storage can fill before the 14-day retention is reached.

This section is a measurement and a runbook. The repository has no change that stops the volume. Do not drop audit rows, weaken the audit policy, change the retention or change the claim size to hide this volume. Each of these actions needs a decision from the owner.

### Measured values (15 December 2026, 17:00 to 23:00 UTC)

Use six complete hours after the audit feed started. Include 17:00 and exclude 23:00. Each hour below starts at the time in the first column.

| Hour (UTC) | k8s-0 | k8s-1 | k8s-2 | All nodes |
| --- | ---: | ---: | ---: | ---: |
| 17:00 | 80,632 | 1,057,150 | 1,144,435 | 2,282,217 |
| 18:00 | 126,011 | 1,303,065 | 1,169,328 | 2,598,404 |
| 19:00 | 163,745 | 1,140,866 | 760,147 | 2,064,758 |
| 20:00 | 171,303 | 1,942,890 | 595,598 | 2,709,791 |
| 21:00 | 33,819 | 2,466,202 | 469,796 | 2,969,817 |
| 22:00 | 5,530 | 2,362,158 | 318,778 | 2,686,466 |

LogsQL query 1 gives 15,311,453 `auditd` rows across all three nodes. Add the three node counts for each hour before you calculate the range and the mean.
The total rate was 2,064,758 to 2,969,817 rows/hour. The mean was 2,551,909 rows/hour.

The single PVC `server-volume-victoria-logs-server-0` holds data from **all sources**, not only `auditd`.
The node that reports PVC use is not the only source of logs. Do not divide PVC growth by the audit row count.

| PVC measurement | Bytes |
| --- | ---: |
| Capacity at both endpoints | 20,952,821,760 |
| Used at 17:00 UTC | 1,274,994,688 |
| Used at 23:00 UTC | 2,188,357,632 |
| Net growth in six hours | 913,362,944 |

### Thresholds

Multiply the six-hour change by four to get the daily rate: 3,653,451,776 bytes/day (152.23 MB/hour or 3.653 GB/day).
Use decimal MB and GB. Calculate with bytes before you round the results.

| Capacity threshold | Used bytes | Days from 23:00 UTC on 15 December |
| --- | ---: | ---: |
| 80% | 16,762,257,408 | 3.99 |
| 100% | 20,952,821,760 | 5.14 |

For each threshold, subtract the used bytes at 23:00 from the threshold in bytes. Divide the difference by the daily rate.
At this rate, 14 days of net growth require 51.15 GB before any safety margin. The claim cannot hold that much data.
These projections assume constant net growth. They do not predict the actual retention period. A full volume can stop writes from all sources.

### Claim size (17 December 2026)

The owner decided to increase the claim from 20Gi to 75Gi (`server.persistentVolume.size` in `app/helmrelease.yaml`). The thresholds above are for the 20Gi claim.
On 17 December at 09:17 UTC the claim used approximately 5.85 GB. The net growth in the 24 hours before was approximately 2.3 GB/day.
A 75Gi claim has approximately 78.6 GB of filesystem capacity, if the ext4 overhead ratio stays the same as for 20Gi. Fourteen days of net growth use 51.15 GB (65%) at 3.653 GB/day, or approximately 32 GB (41%) at 2.3 GB/day.

Kubernetes does not permit a change of `volumeClaimTemplates` in a StatefulSet. A change of the size in the HelmRelease is not sufficient. Do these steps for each size change:

1. Set the new size on the claim. The `miroir-slow` StorageClass permits expansion.

   ```sh
   kubectl -n observability patch pvc server-volume-victoria-logs-server-0 --type merge -p '{"spec":{"resources":{"requests":{"storage":"75Gi"}}}}'
   ```

2. Delete the StatefulSet object and keep the pod. Helm then creates the StatefulSet again with the new template.

   ```sh
   kubectl -n observability delete statefulset victoria-logs-server --cascade=orphan
   ```

3. Merge the change of the HelmRelease. Check that the HelmRelease is `Ready` and that `kubelet_volume_stats_capacity_bytes` shows the new capacity.

### What the rows are

| Check | Result |
| --- | --- |
| Multipart events | A normal audit event is 7 to 13 rows (`SYSCALL`, `PATH`, `CWD`, `PROCTITLE`, `EOE` and others) with one serial. Serials are continuous and do not overlap between 4-minute buckets. |
| Boot replay | No. The first `auditd` row is at 16:13:12 UTC on 15 December. The service has no older rows. |
| Repeated delivery | One sample is unproven. In k8s-1, 3,120 `AVC` messages occur two times between 18:40 and 18:44 UTC. The cause is not found. |
| Largest `AVC` source | `comm` is `victoria-logs-p` on k8s-1, `kopia` on k8s-2 and k8s-1. The records show `denied { write }` with `permissive=1`. |
| Feedback | VictoriaLogs writes to its volume. SELinux logs an `AVC` for each write. The pipeline stores this `AVC` in VictoriaLogs. This is likely but it is not proven, because no time interval has the loop off. |

At 18:00 UTC in k8s-1, `victoria-logs-p` made 117,657 `AVC` rows in one hour. `kopia` on k8s-2 made 161,140. These two sources are most of the `AVC` rows. The `AVC` rows are about 14% to 16% of the `auditd` rows of a node. The `AVC` loop does not explain the whole volume. In k8s-1 at 18:00 UTC, `AVC` is 178,645 of about 1.3 million rows. `SYSCALL`, `PROCTITLE`, `CWD` and `EOE` are each about 159,000. `PATH` is 515,252. These are multipart rows of about 159,000 syscall events in one hour. The process that causes these syscall events is not identified.

The label of the volume is outside this repository. It is in the Talos SELinux setup and in the label of the DRBD volume. Do not suppress the `AVC` rows in the pipeline. The audit trail must keep them.

### Queries

Run the LogsQL queries in Grafana Explore with the `victoria-logs` data source. Always use `stats by (_time:<bucket>, ...)`. A query with no `_time` bucket returns no rows in this data source. Do not put quotes around the field names in the filter. Do not export the message text. Use only the counts.

1. Rows for each node and hour:

   ```logsql
   starforge.source:=talos service.name:=auditd | stats by (_time:1h, host.name) count() c
   ```

2. Rows for each record type:

   ```logsql
   starforge.source:=talos service.name:=auditd | extract_regexp "type=(?P<rt>[A-Z_]+) msg=audit" | stats by (_time:1h, host.name, rt) count() c
   ```

3. Serial check. A repeat shows when `c` is more than `s` times the usual number of rows for each event. A gap or an overlap between buckets shows when `smin` and `smax` do not follow each other.

   ```logsql
   starforge.source:=talos service.name:=auditd | extract_regexp "msg=audit\\((?P<ts>[0-9.]+):(?P<serial>[0-9]+)\\)" | stats by (_time:4m, host.name) count() c, count_uniq(serial) s, min(serial) smin, max(serial) smax
   ```

4. The process that causes the `AVC` rows:

   ```logsql
   starforge.source:=talos service.name:=auditd "type=AVC" | extract_regexp "comm=\"(?P<comm>[^\"]*)\"" | stats by (_time:1h, host.name, comm) count() c
   ```

   A few rows have a `comm` value that contains other fields. Ignore these rows. They are caused by a field that the regular expression does not match.

Run the PromQL queries with the `prometheus` data source:

```promql
vl_data_size_bytes
kubelet_volume_stats_used_bytes{persistentvolumeclaim="server-volume-victoria-logs-server-0"}
kubelet_volume_stats_capacity_bytes{persistentvolumeclaim="server-volume-victoria-logs-server-0"}
sum(rate(vl_rows_ingested_total[1h]))
```

To reproduce the table, use `[2026-12-15T17:00:00Z,2026-12-15T23:00:00Z)` as the `_time:` interval for LogsQL query 1.
Evaluate both PVC queries at the start and end of that interval. Check that the capacity did not change.
For a new estimate, use the same complete hours for both data sources. Use at least six hours. Check the current free space before any capacity decision.

### Recommendations

These items need a decision from the owner. This README does not change them.

1. Fix the SELinux label of the DRBD volume of the claim, or the Talos SELinux setup. This can stop the `AVC` loop at the source. Measure the rate again after the change with query 1.
2. Done on 17 December 2026: the claim is 75Gi for the 14-day retention (see "Claim size"). Measure the rate again if the sources change.
3. Set a limit on the disk use of VictoriaLogs (`retentionMaxDiskSpaceUsageBytes`, in the `server` values). The limit makes the server delete old data before the disk is full. Verify the flag name and the behavior in the documentation of the deployed version first. The current release does not set it.
4. Add an alert for the volume at 80% (`kubelet_volume_stats_used_bytes` divided by `kubelet_volume_stats_capacity_bytes` more than 0.8). At the measured rate, the interval from 80% to full is 1.15 days.

### Residual risks

- Compression, compaction, expiry and the mix of sources can change net growth. Repeat the measurement before a capacity decision.
- The cause of the 3,120 repeated `AVC` messages is unknown.
- The data does not prove a feedback loop. No comparison interval excludes the suspected loop.
- The volume can fill before 14 days. A full volume can stop writes from all sources.
