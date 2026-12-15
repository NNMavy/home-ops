# VictoriaLogs

VictoriaLogs keeps log rows for 14 days (`server.retentionPeriod` in `app/helmrelease.yaml`). It rejects a row when its event time (`_time`) is too old. The counter `vl_rows_dropped_total{reason="too_small_timestamp"}` counts these rows. The alert `LogRowsTooOld` (`kube-prometheus-stack/app/prometheusrules/logs.yaml`) fires when the counter increases.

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
