# deflector

Ubuntu host provisioned by `playbook.yaml`. This README is the runbook for the NTP server.
Background and decisions: starforge/home-ops#1263.

## NTP server (chrony)

chrony runs on the host (not in a container) and serves time on `172.16.20.9:123/udp`.
Config: `templates/chrony.conf.j2` → `/etc/chrony/chrony.conf` (Ansible tag `chrony`).
The template replaces Ubuntu's packaged config completely, so Ubuntu's `sources.d` NTS pools
and the `chrony-dhcp` sourcedir are not used.

### Sources

| Source | Role | Normal state in `chronyc sources` |
|---|---|---|
| `192.168.100.1` | Starlink dish, GPS stratum 1, `prefer`. Only reachable while the dish is up (static route via the Starlink WAN on the gateway). | `^*` (selected) |
| `ntspool.time.nl` (up to 4, NTS) | Authenticated fallback. NTS-KE on `4460/tcp`, NTP on `123/udp`. | `^-` / `^+` (state `P` in `selectdata`) |

Deflector serves at **stratum 2** while it is synced to either source.

`authselectmode ignore` is required. With chrony's default `mix`, the NTS sources get
`require`+`trust` and the unauthenticated dish is never selected (`^?`, `selectdata` state `T`),
even though it is reachable. With `ignore`, the four NTS sources can still outvote a wrong dish.

### Orphan mode

`local stratum 10 orphan`: when every source is lost, deflector keeps serving its own clock at
**stratum 10** instead of going silent. Leap status stays "normal" and the kernel clock still
looks synced, so only the stratum shows it (alert `ChronyOrphanMode`, `chrony_tracking_stratum >= 10`).
It recovers by itself once a source is reachable again.

### Who can query it

chrony allows `172.16.0.0/12`. The UniFi zone firewall decides who actually reaches UDP 123:
Servers, Internal (`int-srv Allow NTP deflector`), IoT (`iot-srv Allow NTP deflector`), Clients and
Vpn are allowed. Hotspot/Guest is blocked.

### Monitoring

- Exporter: `chrony-exporter` in `docker/deflector/03-exporters` (doco-cd), `http://deflector.codewalker.dev:9123/metrics`.
- Scrape: `ScrapeConfig observability/chrony-exporter`. Alerts: `PrometheusRule observability/chrony-rules`.

| Alert | Severity | Meaning |
|---|---|---|
| `ChronyPrimarySourceNotSelected` | warning | dish not `sync` for 15m (failed over to the NTS pool) |
| `ChronyOrphanMode` | critical | stratum >= 10 for 5m (no source at all) |
| `ChronyNotSynchronised` | critical | leap status "not synchronised" for 15m |
| `ChronyNTSAuthenticationFailing` / `ChronyNTSSourcesUnavailable` | warning | NTS NAK / KE retries / no cookies, or no NTS source usable |
| `ChronyClockOffsetHigh` | warning | \|offset\| > 50 ms for 5m |
| `ChronyExporterDown` | warning | exporter or chronyd socket unreachable for 10m |

### Checks

On deflector:

```sh
chronyc -n sources -v     # expect ^* 192.168.100.1
chronyc tracking          # expect Stratum 2, Leap status Normal
chronyc -N authdata       # NTS rows: Mode NTS, KeyID 1, Cook 8, NAK 0
chronyc selectdata        # state letter explains why a source isn't selected
ss -ulpn 'sport = :123'   # chronyd on 0.0.0.0:123
```

From a client (or the cluster), stratum is byte 1 of the reply:

```sh
ntpdate -q 172.16.20.9            # or: sntp 172.16.20.9
curl -s http://deflector.codewalker.dev:9123/metrics | grep -E '^chrony_(up|tracking_stratum|sources_state_info)'
```

Deploy or re-check the config (should report no changes when nothing drifted):

```sh
ansible-playbook -i deflector.codewalker.dev, ansible/deflector/playbook.yaml --tags chrony --check --diff
ansible-playbook -i deflector.codewalker.dev, ansible/deflector/playbook.yaml --tags chrony
```

### Failover test

Block the sources in UniFi (or with `iptables` on deflector) and watch `chronyc sources`/the alerts:

1. Block `192.168.100.1` → NTS pool selected, deflector stays at stratum 2, `ChronyPrimarySourceNotSelected` after 15m.
2. Also block `ntspool.time.nl` (123/udp and 4460/tcp) → stratum 10, `ChronyOrphanMode` after 5m.
3. Unblock both → back to `^* 192.168.100.1`, alerts resolve.

### Rollback

1. Revert the chrony PRs (#1289, #1293) so Ansible stops managing chrony, and optionally #1290 (exporter, scrape config and rules; doco-cd removes the container on merge).
2. On deflector, switch back to timesyncd. chrony and systemd-timesyncd conflict, so installing one removes the other:

   ```sh
   sudo apt install systemd-timesyncd   # removes chrony
   sudo systemctl enable --now systemd-timesyncd
   timedatectl timesync-status
   ```

3. Clients that use deflector (DHCP option 42 → `172.16.20.9`) need another NTP server in UniFi, or option 42 turned off.
